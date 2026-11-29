"""
Runtime trace mapper (prototype).

Logs into a client web app, visits every menu link, and records which SQL
each page actually runs (via the MySQL/MariaDB general log). The result maps
the users' own words (menu labels, page titles, tabs, column headers) to real
tables, joins and filters, with no regex guessing over source code.

Env vars:
  TRACE_APP_URL    the URL the app believes it lives at (its hardcoded baseURL)
  TRACE_REAL_URL   where it is actually served (defaults to TRACE_APP_URL)
  TRACE_USER / TRACE_PASS             app login
  TRACE_DB_HOST / TRACE_DB_USER / TRACE_DB_PASS / TRACE_DB_NAME
  TRACE_MENU_PAGE  page whose HTML holds the full menu (default: page after login)
  TRACE_BLOCK      comma list of hosts to block (default: chat widget hosts)
  TRACE_LIMIT      visit at most N links (debugging)
"""
import asyncio, json, os, re, sys
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

import pymysql
import sqlglot
from sqlglot import exp
from playwright.async_api import async_playwright

APP = os.environ["TRACE_APP_URL"].rstrip("/") + "/"
REAL = os.environ.get("TRACE_REAL_URL", APP).rstrip("/") + "/"
OUT = os.environ.get("TRACE_OUT", os.path.join(os.path.dirname(os.path.abspath(__file__)), "out"))
DB_NAME = os.environ["TRACE_DB_NAME"]
SETTLE_SECONDS = float(os.environ.get("TRACE_SETTLE", "3"))

# Links we never visit: they may change data or end the session.
UNSAFE = re.compile(r"(delete|remove|destroy|logout|approve|reject|cancel|update|save|store|status_change|insert|drop|reset|truncate|backup|restore|migrate|fix_|import|keep_alive)", re.I)
NOISE_SQL = re.compile(r"^\s*(set|show|select\s+@@|select\s+database\(\)|select\s+get_lock|select\s+release_lock|commit|rollback|start\s+transaction)", re.I)
NOISE_TABLES = {"ci_sessions", "sessions", "general_log"}


# ---------------------------------------------------------------- SQL analysis
def analyse_sql(sql):
    """Tables, join conditions and equality filters of one statement (sqlglot)."""
    try:
        tree = sqlglot.parse_one(sql, read="mysql")
    except Exception:
        return None
    if tree is None:
        return None
    tables = sorted({t.name for t in tree.find_all(exp.Table) if t.name and t.name not in NOISE_TABLES})
    alias_to_table = {}
    for t in tree.find_all(exp.Table):
        if t.alias:
            alias_to_table[t.alias] = t.name
    def col(c):
        return f"{alias_to_table.get(c.table, c.table)}.{c.name}" if c.table else c.name
    joins = set()
    for j in tree.find_all(exp.Join):
        on = j.args.get("on")
        if on is not None:
            for eq in on.find_all(exp.EQ):
                if isinstance(eq.left, exp.Column) and isinstance(eq.right, exp.Column):
                    joins.add(" = ".join(sorted([col(eq.left), col(eq.right)])))
    filters = set()
    where = tree.args.get("where")
    if where is not None:
        # comparisons too: "status_id > 0" is how many screens pick their rows
        for cond in where.find_all(exp.EQ, exp.In, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Is):
            left = cond.this
            if isinstance(left, exp.Column) and not isinstance(cond.args.get("expression"), exp.Column):
                node = cond.parent if isinstance(cond.parent, exp.Not) else cond  # keep NOT IN / IS NOT
                filters.add(node.sql(dialect="mysql")[:120])
    return {"kind": tree.key.upper(), "tables": tables, "joins": sorted(joins), "filters": sorted(filters)[:10]}


# ---------------------------------------------------------------- menu parsing
class MenuParser(HTMLParser):
    """Collects <a href> with its text and the label of the enclosing menu group (<li> nesting)."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.li_stack, self.links, self.cur = [], [], None

    def handle_starttag(self, tag, attrs):
        if tag == "li":
            self.li_stack.append({"label": None})
        elif tag == "a":
            self.cur = {"href": dict(attrs).get("href") or "", "text": ""}

    def handle_data(self, data):
        if self.cur is not None:
            self.cur["text"] += data

    def handle_endtag(self, tag):
        if tag == "a" and self.cur is not None:
            text = re.sub(r"\s+", " ", self.cur["text"]).strip()
            if self.li_stack and self.li_stack[-1]["label"] is None:
                self.li_stack[-1]["label"] = text
            groups = [li["label"] for li in self.li_stack[:-1] if li["label"]]
            self.links.append({"label": text, "href": self.cur["href"], "group": " > ".join(groups)})
            self.cur = None
        elif tag == "li" and self.li_stack:
            self.li_stack.pop()


class PageParser(HTMLParser):
    """Title, first heading, table headers, tab labels and form labels from raw HTML."""
    HEAD = {"h1", "h2", "h3", "h4"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.info = {"title": "", "heading": "", "tabs": [], "columns": [], "form_fields": [], "inputs": [], "selects": []}
        self.cap, self.buf, self.skip = None, "", 0
        self.sel, self.opt = None, None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "select":
            self.sel = {"name": a.get("name") or a.get("id") or "", "options": []}
        elif tag == "option" and self.sel is not None:
            self.opt = {"value": a.get("value"), "text": ""}
        elif tag in ("input", "textarea") and a.get("name") and (a.get("type") or "text").lower() not in ("hidden", "submit", "button", "reset", "image"):
            if a["name"] not in self.info["inputs"]:
                self.info["inputs"].append(a["name"])
        if tag in ("script", "style", "nav", "aside", "header"):
            self.skip += 1
        if self.cap:
            return
        cls = a.get("class") or ""
        if tag == "title":
            self.cap = "title"
        elif self.skip == 0 and not self.info["heading"] and (tag in self.HEAD or re.search(r"\b(page-title|box-title|card-title)\b", cls)):
            self.cap = "heading"
        elif tag == "th":
            self.cap = "columns"
        elif tag in ("a", "button", "li") and (a.get("data-toggle") == "tab" or a.get("data-bs-toggle") == "tab" or a.get("role") == "tab"):
            self.cap = "tabs"
        elif tag == "label":
            self.cap = "form_fields"
        if self.cap:
            self.cap_tag, self.buf = tag, ""

    def handle_data(self, data):
        if self.opt is not None:
            self.opt["text"] += data
        if self.cap:
            self.buf += data

    def handle_endtag(self, tag):
        if tag == "option" and self.opt is not None and self.sel is not None:
            self.opt["text"] = re.sub(r"\s+", " ", self.opt["text"]).strip()
            if len(self.sel["options"]) < 200:
                self.sel["options"].append(self.opt)
            self.opt = None
        elif tag == "select" and self.sel is not None:
            self.info["selects"].append(self.sel)
            self.sel = None
        if tag in ("script", "style", "nav", "aside", "header") and self.skip:
            self.skip -= 1
        if self.cap and tag == self.cap_tag:
            text = re.sub(r"\s+", " ", self.buf).strip()
            if text:
                if isinstance(self.info[self.cap], list):
                    if text not in self.info[self.cap] and len(self.info[self.cap]) < 40:
                        self.info[self.cap].append(text)
                else:
                    self.info[self.cap] = text
            self.cap = None


def to_app(url):
    return APP + url[len(REAL):] if url.startswith(REAL) else url


# ---------------------------------------------------------------- crawler
async def main():
    os.makedirs(OUT, exist_ok=True)
    conn = pymysql.connect(host=os.environ.get("TRACE_DB_HOST", "127.0.0.1"), user=os.environ.get("TRACE_DB_USER", "root"),
                           password=os.environ.get("TRACE_DB_PASS", ""), autocommit=True)
    cur = conn.cursor()
    cur.execute("SELECT @@general_log, @@log_output, CONNECTION_ID()")
    orig_log, orig_output, my_thread = cur.fetchone()
    cur.execute("SET GLOBAL log_output='TABLE'")
    cur.execute("TRUNCATE TABLE mysql.general_log")
    cur.execute("SET GLOBAL general_log='ON'")
    print(f"[trace] general log ON (was {orig_log}/{orig_output})")

    def queries_between(t0, t1):
        cur.execute("""SELECT CONVERT(argument USING utf8mb4) FROM mysql.general_log
                       WHERE event_time BETWEEN %s AND %s AND command_type='Query' AND thread_id <> %s""", (t0, t1, my_thread))
        return [r[0] for r in cur.fetchall()]

    def now():
        cur.execute("SELECT NOW(6)")
        return cur.fetchone()[0]

    results = []
    DOCS = {}  # url -> HTML of documents served through the forwarder
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch()
            ctx = await browser.new_context()
            ctx.set_default_timeout(30000)
            ctx.on("page", lambda pg: pg.on("dialog", lambda d: asyncio.ensure_future(d.dismiss())))

            blocked = [h.strip() for h in os.environ.get("TRACE_BLOCK", "localhost:5173,amoeba.space,fonts.googleapis.com,fonts.gstatic.com").split(",") if h.strip()]
            await ctx.route(re.compile(r"^https?://(" + "|".join(map(re.escape, blocked)) + ")"), lambda r: asyncio.ensure_future(r.abort()))

            if REAL != APP:
                # The app hardcodes APP; fetch from REAL and hand the response back as if it came from APP.
                async def forward(route):
                    try:
                        resp = await route.fetch(url=REAL + route.request.url[len(APP):], max_redirects=0, timeout=60000)
                    except Exception:
                        return await route.abort()
                    h = dict(resp.headers)
                    if 300 <= resp.status < 400 and "location" in h:
                        loc = to_app(h.pop("location"))
                        h.pop("content-length", None)
                        h["content-type"] = "text/html"
                        return await route.fulfill(status=200, headers=h, body=f"<script>location.replace({json.dumps(loc)})</script>")
                    if route.request.resource_type == "document":
                        try:
                            DOCS[route.request.url] = await resp.text()
                        except Exception:
                            pass
                    await route.fulfill(response=resp, headers=h)
                await ctx.route(re.compile("^" + re.escape(APP)), forward)

            # Log in.
            page = await ctx.new_page()
            await page.goto(urljoin(APP, "login"))
            await page.fill("input[name=username]", os.environ["TRACE_USER"])
            await page.fill("input[name=password]", os.environ["TRACE_PASS"])
            await page.press("input[name=password]", "Enter")
            try:
                await page.wait_for_url(lambda u: "login" not in u, timeout=30000, wait_until="commit")
            except Exception:
                sys.exit("[trace] login failed - still on login page")
            landing = page.url
            print(f"[trace] logged in -> {landing}")
            await asyncio.wait_for(page.close(), 10)

            # Menu: read the raw HTML in Python, so heavy page scripts can't block us.
            menu_url = urljoin(APP, os.environ["TRACE_MENU_PAGE"]) if os.environ.get("TRACE_MENU_PAGE") else landing
            cookies = "; ".join(f"{c['name']}={c['value']}" for c in await ctx.cookies(APP))
            html = await (await ctx.request.get(REAL + menu_url[len(APP):], headers={"Cookie": cookies})).text()
            mp = MenuParser()
            mp.feed(html)
            seen, todo = set(), []
            for l in mp.links:
                u = urljoin(menu_url, l["href"]).split("#")[0]
                if not l["label"] or not u.startswith(APP) or u in seen or UNSAFE.search(u):
                    continue
                if re.search(r"\.(pdf|png|jpe?g|gif|xlsx?|csv|zip|js|css)$", u, re.I) or "javascript:" in l["href"]:
                    continue
                seen.add(u)
                todo.append(l | {"href": u})
            if os.environ.get("TRACE_LIMIT"):
                todo = todo[: int(os.environ["TRACE_LIMIT"])]
            print(f"[trace] {len(todo)} safe menu links to visit")

            for i, l in enumerate(todo, 1):
                t0 = now()
                page = await ctx.new_page()
                err, info, frozen, html = None, {}, False, ""
                try:
                    resp = await page.goto(l["href"], wait_until="domcontentloaded", timeout=30000)
                    html = DOCS.pop(page.url, None) or DOCS.pop(l["href"], "")
                    if not html and resp and REAL == APP:
                        html = await asyncio.wait_for(resp.text(), 10)
                except Exception as e:
                    err = (str(e) or type(e).__name__).splitlines()[0][:150]
                await asyncio.sleep(SETTLE_SECONDS)  # let AJAX / datatables calls run
                pp = PageParser()
                try:
                    pp.feed(html)
                except Exception:
                    pass
                info = pp.info
                if l.get("kind") != "form":
                    for href in re.findall(r"""href\s*=\s*["']([^"'#]+)["']""", html):
                        fu = urljoin(l["href"], href)
                        if fu.startswith(APP) and fu not in seen and re.search(r"(create|add|new)[^/]*$", fu, re.I) and not UNSAFE.search(fu):
                            seen.add(fu)
                            todo.append({"label": l["label"] + " (create form)", "href": fu, "group": l["group"], "kind": "form", "parent_url": l["href"][len(APP):]})
                try:  # is the tab still responsive? (pages whose scripts lock up are flagged, not fatal)
                    await asyncio.wait_for(page.evaluate("1"), 3)
                except Exception:
                    frozen = True
                final_url = page.url
                try:
                    await asyncio.wait_for(page.close(), 8)
                except Exception:
                    pass
                t1 = now()

                stmts, tables = [], {}
                for sql in queries_between(t0, t1):
                    if not sql or NOISE_SQL.match(sql):
                        continue
                    a = analyse_sql(sql)
                    if not a or not a["tables"]:
                        continue
                    stmts.append({"sql": sql[:8000]} | a)
                    for t in a["tables"]:
                        tables[t] = tables.get(t, 0) + 1
                results.append({
                    "menu_group": l["group"], "label": l["label"], "url": l["href"][len(APP):],
                    "final_url": final_url[len(APP):] if final_url.startswith(APP) else final_url,
                    "kind": l.get("kind", "page"), "parent_url": l.get("parent_url"),
                    "error": err, "frozen": frozen, **info,
                    "tables": dict(sorted(tables.items(), key=lambda x: -x[1])),
                    "statements": stmts,
                })
                grp = (l["group"] + " > ") if l["group"] else ""
                print(f"[{i}/{len(todo)}]{' FORM' if l.get('kind') == 'form' else ''} {grp}{l['label']}  ->  {', '.join(list(tables)[:4]) or '-'}{'  (frozen)' if frozen else ''}{'  ERR' if err else ''}")
            await browser.close()
    finally:
        cur.execute("SET GLOBAL general_log='OFF'")
        cur.execute(f"SET GLOBAL log_output='{orig_output}'")
        if orig_log:
            cur.execute("SET GLOBAL general_log='ON'")
        print("[trace] general log restored")

    # Tables queried on most pages come from the shared layout (menu, settings, notifications), not the page.
    from collections import Counter
    freq = Counter(t for r in results for t in r["tables"])
    n = max(len(results), 1)
    layout = sorted(t for t, c in freq.items() if n >= 5 and c / n >= 0.6)
    for r in results:
        r["page_tables"] = {t: c for t, c in r["tables"].items() if t not in layout}
    print(f"[trace] layout tables (on >=60% of pages, ignored): {layout}")

    cur.execute("SELECT table_name, table_rows FROM information_schema.tables WHERE table_schema=%s", (DB_NAME,))
    all_tables = {r[0]: r[1] for r in cur.fetchall()}
    path = os.path.join(OUT, f"trace_{datetime.now():%Y%m%d_%H%M%S}.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"app_url": APP, "database": DB_NAME, "layout_tables": layout, "all_tables": all_tables, "pages": results}, f, indent=2, default=str)
    print(f"[trace] wrote {path}")


if __name__ == "__main__":
    asyncio.run(main())
