"""
Turn a trace_*.json into a draft entity catalog.

Noise removal works on SQL *statements*, not tables: a statement whose normalised
text runs on most pages comes from the shared layout (menu, notifications,
header counters). A table the layout also uses is kept when the page itself
queries it differently, which matters for core tables like enquiry_header.

  python analyse.py [trace.json]   -> out/catalog_draft.json + out/catalog_draft.md
"""
import glob, json, os, re, sys
from collections import Counter, defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
path = sys.argv[1] if len(sys.argv) > 1 else sorted(glob.glob(os.path.join(HERE, "out", "trace_*.json")))[-1]
d = json.load(open(path, encoding="utf-8"))
pages = [p for p in d["pages"] if not re.search(r"/\d+$", p["url"])]  # drop per-record links (edit/15 ...)


DATE_LITERAL = re.compile(r"\d{4}-\d{2}-\d{2}")


def _filters(sql):
    """Re-derive WHERE conditions (incl. comparisons) from the stored SQL, so old traces benefit too."""
    try:
        import sqlglot
        from sqlglot import exp
        tree = sqlglot.parse_one(sql, read="mysql")
        if tree is None:
            return None
        where = tree.args.get("where")
        if where is None:
            return []
        out = []
        for c in where.find_all(exp.EQ, exp.In, exp.NEQ, exp.GT, exp.GTE, exp.LT, exp.LTE, exp.Is):
            if isinstance(c.this, exp.Column) and not isinstance(c.args.get("expression"), exp.Column):
                # keep a surrounding NOT: "status NOT IN (8,9)" must not become "status IN (8,9)" (the opposite)
                node = c.parent if isinstance(c.parent, exp.Not) else c
                txt = node.sql(dialect="mysql")[:120]
                if not DATE_LITERAL.search(txt):  # "invoice_date >= '2026-11-01'" is the page's default period, not its meaning
                    out.append(txt)
        return out
    except Exception:
        return None  # could not parse: callers fall back to the crawler's own list


def _f(st):
    got = _filters(st["sql"])
    return got if got is not None else [f for f in st["filters"] if not DATE_LITERAL.search(f)]


SINGLE_ROW_LOOKUP = re.compile(r"\bwhere\s+`?(?:\w+`?\.`?)?id`?\s*=\s*'?\d+'?\s*(?:limit\s+1\s*)?$", re.I)
_STOP = {"details", "detail", "list", "master", "mst", "header", "head", "management", "report", "the", "and", "of"}


def _words(text):
    out = set()
    for w in re.findall(r"[a-z0-9]+", (text or "").lower()):
        if w in _STOP or len(w) < 3:
            continue
        out.add(w[:-1] if w.endswith("s") and len(w) > 4 else w)
    return out


def _url_tokens(url):
    parts = [x for x in re.split(r"[/?]", url.lower()) if x and x != "index.php"]
    toks = set()
    for x in parts[1:]:
        for t in re.split(r"[_\-]", x):
            t = re.sub(r"(create|add|new|list|edit|save)$", "", t)
            if len(t) >= 3:
                toks.add(t.rstrip("s"))
    return (parts[0] if parts else ""), toks


def _list_page_for_form(form_url, catalog):
    """crm/lead_create -> crm/leads; master/employeecreate -> master/employee. None if no clear match."""
    ctl, toks = _url_tokens(form_url)
    best, best_n = None, 0
    for c in catalog:
        if c.get("kind") == "form" or not c.get("primary_table"):
            continue
        c_ctl, c_toks = _url_tokens(c["url"])
        n = len(toks & c_toks)
        if c_ctl == ctl and n > best_n:
            best, best_n = c, n
    return best


def norm(sql):
    s = re.sub(r"'(?:[^'\\]|\\.)*'", "?", sql)
    s = re.sub(r"\b\d+\b", "?", s)
    return re.sub(r"\s+", " ", s).strip().lower()


sig_pages = Counter()
for p in pages:
    for s in {norm(st["sql"]) for st in p["statements"]}:
        sig_pages[s] += 1
n = len(pages)
layout_sigs = {s for s, c in sig_pages.items() if c / n >= 0.3}

catalog, used = [], Counter()
for p in pages:
    own = [st for st in p["statements"] if norm(st["sql"]) not in layout_sigs]
    score, joins, filters = Counter(), set(), set()
    seen_sigs = set()
    for st in own:
        joins.update(st["joins"])
        filters.update(_f(st))
        sig = norm(st["sql"])
        if sig in seen_sigs:
            continue  # a query repeated per row (N+1) counts once, not once per row
        seen_sigs.add(sig)
        m = re.search(r"\bfrom\s+`?(\w+)`?", st["sql"], re.I)
        first = m.group(1) if m else None
        lookup = bool(SINGLE_ROW_LOOKUP.search(st["sql"])) and not re.search(r"\bjoin\b", st["sql"], re.I)
        for t in st["tables"]:
            score[t] += 0.5
        if first:
            # the first FROM table is the strongest signal, unless the query just fetches one row by id
            score[first] += 0.5 if lookup else 2
    # The page's MAIN LIST query (its biggest query that isn't a one-row lookup or a pager count) is what the
    # page shows: its FROM table gets the strongest weight (Invoice page = quotations at stage 9/10, joined to
    # invoices; not the invoice table just because the heading says "Invoice").
    listing = [st for st in own if not (SINGLE_ROW_LOOKUP.search(st["sql"]) and not re.search(r"\bjoin\b", st["sql"], re.I))
               and not re.match(r"\s*select\s+count\(", st["sql"], re.I)]
    if listing:
        main_sql = max(listing, key=lambda st: len(st["sql"]))["sql"]
        m = re.search(r"\bfrom\s+`?(\w+)`?", main_sql, re.I)
        if m:
            score[m.group(1)] += 2
    # the page's own heading/title/menu label naming a table ("Sales Product List" -> product): a tie-breaker
    page_words = _words(" ".join([p.get("heading") or "", p.get("title") or "", p.get("label") or ""]))
    for t in list(score):
        t_words = _words(t.replace("_", " "))
        if t_words and t_words <= page_words:
            score[t] += 1
    ranked = [t for t, _ in score.most_common()]
    for t in ranked:
        used[t] += 1
    if p.get("kind") == "form":  # a create form saves into its list page's table, not into its dropdown tables
        # Its list page = the screen whose ADDRESS matches it (crm/lead_create <-> crm/leads), not just the page the
        # "add" button was found on (a dashboard quick-add button would hand the form the dashboard's table).
        parent = _list_page_for_form(p["url"], catalog) or next((c for c in catalog if c["url"] == p.get("parent_url")), None)
        if parent and parent["primary_table"]:
            ranked = [parent["primary_table"]] + [t for t in ranked if t != parent["primary_table"]]
            score[parent["primary_table"]] = max(score[parent["primary_table"]], 3)
    # The screen's definition = the conditions of its MAIN list query on the primary table, not a union of
    # every query on the page (a page can also run a drafts query "status = 0" next to its list "status > 0").
    main_filters, other_filters = [], set()
    if ranked:
        def is_main(st):
            m = re.search(r"\bfrom\s+`?(\w+)`?", st["sql"], re.I)
            return m and m.group(1) == ranked[0]
        def weight(st):
            sql = st["sql"]
            counting = bool(re.match(r"\s*select\s+count\(\*\)\s+as\s+`?numrows", sql, re.I))  # pager counts
            select_list = sql.split(" FROM ", 1)[0].count(",") if " FROM " in sql.upper() else 0
            return (not counting, select_list, len(sql))
        mains = sorted((st for st in own if is_main(st)), key=weight, reverse=True)
        if mains:
            main_filters = _f(mains[0])
            for st in mains[1:]:
                other_filters.update(f for f in (_f(st)) if f not in main_filters)
    kind = "report" if p["url"].startswith(("report", "reports")) else ("master" if p["url"].startswith("master") else "transaction")
    catalog.append({
        "label": p["label"],
        "menu_path": (p["menu_group"] + " > " if p["menu_group"] else "") + p["label"],
        "page_heading": p.get("heading") or "",
        "url": p["url"],
        "kind": "form" if p.get("kind") == "form" else kind,
        "primary_table": ranked[0] if ranked else None,
        "related_tables": ranked[1:8],
        "joins": sorted(joins)[:15],
        "filters": main_filters[:15] if ranked else sorted(filters)[:15],
        "other_filters": sorted(other_filters)[:15],  # other queries on the page (tabs, drafts, counters)
        "tabs": p.get("tabs") or [],
        "columns": p.get("columns") or [],
        "confidence": "high" if ranked and score[ranked[0]] >= 3 else ("medium" if ranked else "none"),
    })

all_tables = d["all_tables"]
covered = set(used) & set(all_tables)
unvisited = sorted(t for t in all_tables if t not in covered)

out_json = os.path.join(HERE, "out", "catalog_draft.json")
json.dump({"source": os.path.basename(path), "pages": catalog, "unmapped_tables": unvisited,
           "layout_statement_count": len(layout_sigs)}, open(out_json, "w", encoding="utf-8"), indent=2)

lines = [f"# Draft entity catalog: {len(catalog)} pages, {len(covered)}/{len(all_tables)} tables reached\n",
         "| Menu path | URL | Primary table | Related | Confidence |", "|---|---|---|---|---|"]
for c in catalog:
    lines.append(f"| {c['menu_path']} | `{c['url']}` | `{c['primary_table']}` | {', '.join(c['related_tables'][:4])} | {c['confidence']} |")
lines += ["", f"## Tables no menu page touched ({len(unvisited)})", ", ".join(unvisited)]
open(os.path.join(HERE, "out", "catalog_draft.md"), "w", encoding="utf-8").write("\n".join(lines))
print(f"{len(catalog)} pages | {len(layout_sigs)} layout statements removed | tables reached {len(covered)}/{len(all_tables)}")
print(out_json)
