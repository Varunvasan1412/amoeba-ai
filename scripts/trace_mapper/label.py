"""
Step 1: the AI writes user-friendly names for the draft catalog.

For every page it writes a business name, a one-line description, and the words
users are likely to say (synonyms), plus what the user can do there. For every
table no page uses, it says what role the table plays.

The AI only labels what the crawler found. It never decides which table a page
uses: that comes from the trace, not from a guess.

  OPENAI_API_KEY=... python label.py   -> out/catalog_labeled.json + out/catalog_labeled.md
"""
import json, os, sys, time, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.environ.get("LABEL_MODEL", "gpt-5.6-luna")
KEY = os.environ["OPENAI_API_KEY"]
BUSINESS = os.environ.get("LABEL_BUSINESS", "a business (describe it with LABEL_BUSINESS for better names)")

cat = json.load(open(os.path.join(HERE, "out", "catalog_draft.json"), encoding="utf-8"))
rel = json.load(open(os.path.join(HERE, "out", "relations.json"), encoding="utf-8"))


def ask(system, user, retries=3):
    body = json.dumps({"model": MODEL, "response_format": {"type": "json_object"},
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}).encode()
    for attempt in range(retries):
        try:
            req = urllib.request.Request("https://api.openai.com/v1/chat/completions", data=body,
                                         headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=180) as r:
                return json.loads(json.load(r)["choices"][0]["message"]["content"])
        except Exception as e:
            if attempt == retries - 1:
                raise
            print(f"  retry after error: {e}")
            time.sleep(3 * (attempt + 1))


PAGE_SYSTEM = f"""You label screens of a business web application used by {BUSINESS}.
Staff talk about their work in everyday business words; they never know table names.
For each screen you get its menu path, page heading, URL, the database tables it reads, the filters it applies,
its table column headers and, for create forms, its input fields.

Return JSON: {{"pages": [{{"url": ..., "name": ..., "description": ..., "synonyms": [...], "actions": [...], "stage": ...}}]}}
- name: what staff call this screen, 1-4 words, clean (drop counters like "Job Card 2" -> "Job Card").
- description: one plain sentence a non-technical user understands.
- synonyms: 5-10 words or short phrases a staff member might type to mean this screen or its records,
  including common Indian-English business terms, abbreviations (e.g. "QT", "DC", "PO", "GRN") and plurals.
  Do not add words that equally fit a different screen in the list.
- actions: subset of ["navigate","list","create","edit","report","export"] that make sense here.
- stage: "filters" are the conditions of the screen's MAIN list; "other_queries_on_page" are other tabs or
  counters on the same page (e.g. drafts). If the filters show this screen is one step of a workflow on a shared
  table, describe the main list like "enquiry_status_id > 0 (all quotations; drafts are enquiry_status_id = 0)"
  or "enquiry_status_id = 3 (Cutting)"; mention other tabs briefly. Else null.
Only use the facts given. Return every url you were given, unchanged."""

TABLE_SYSTEM = f"""You classify database tables of a business application used by {BUSINESS}.
No screen of the app reads these tables directly. For each one you get its name, columns, row count and known links.
Return JSON: {{"tables": [{{"table": ..., "role": ..., "business_name": ..., "belongs_to": ..., "note": ...}}]}}
- role: one of "lookup" (a list of choices for dropdowns), "child" (line items / details of another record),
  "log" (history, audit, sessions), "mapping" (links two lists), "config", "unused" (0 rows and no screen), "other".
- business_name: what staff would call it, or null for log/config/unused.
- belongs_to: the parent table name if child/mapping, else null.
- note: at most 12 words, only if something needs a human to check.
Return every table you were given."""


def label_pages():
    pages = [p for p in cat["pages"] if p["primary_table"]]
    batches = [pages[i:i + 12] for i in range(0, len(pages), 12)]
    trace = json.load(open(os.path.join(HERE, "out", sorted(f for f in os.listdir(os.path.join(HERE, "out")) if f.startswith("trace_"))[-1]), encoding="utf-8"))
    inputs = {p["url"]: p.get("inputs", []) for p in trace["pages"]}

    def run(batch):
        facts = [{"url": p["url"], "menu_path": p["menu_path"], "heading": p["page_heading"], "primary_table": p["primary_table"],
                  "related_tables": p["related_tables"][:5], "filters": p["filters"][:6], "other_queries_on_page": p.get("other_filters", [])[:4], "columns": p["columns"][:15],
                  "tabs": p["tabs"][:8], "form_inputs": inputs.get(p["url"], [])[:20]} for p in batch]
        return ask(PAGE_SYSTEM, json.dumps(facts, ensure_ascii=False))["pages"]

    out = []
    with ThreadPoolExecutor(4) as ex:
        for i, res in enumerate(ex.map(run, batches), 1):
            out += res
            print(f"  pages batch {i}/{len(batches)} done")
    return out


def label_tables():
    import pymysql
    conn = pymysql.connect(host=os.environ.get("TRACE_DB_HOST", "127.0.0.1"), user=os.environ.get("TRACE_DB_USER", "root"), password=os.environ.get("TRACE_DB_PASS", ""),
                           database=os.environ["TRACE_DB_NAME"])
    cur = conn.cursor()
    links = {}
    for l in rel["links"]:
        if l.get("parent"):
            links.setdefault(l["child"], []).append(f"{l['column']}->{l['parent']}")
    facts = []
    for t in cat["unmapped_tables"]:
        cur.execute("SELECT column_name FROM information_schema.columns WHERE table_schema=DATABASE() AND table_name=%s ORDER BY ordinal_position", (t,))
        cols = [r[0] for r in cur.fetchall()]
        cur.execute(f"SELECT COUNT(*) FROM `{t}`")
        facts.append({"table": t, "rows": cur.fetchone()[0], "columns": cols[:25], "links": links.get(t, [])[:8]})
    batches = [facts[i:i + 20] for i in range(0, len(facts), 20)]
    out = []
    with ThreadPoolExecutor(4) as ex:
        for i, res in enumerate(ex.map(lambda b: ask(TABLE_SYSTEM, json.dumps(b))["tables"], batches), 1):
            out += res
            print(f"  tables batch {i}/{len(batches)} done")
    rows = {f["table"]: f["rows"] for f in facts}
    for o in out:
        o["rows"] = rows.get(o["table"])
        # Rule, not AI judgment: an empty table that no screen uses is unused, whatever its name says.
        if o["rows"] == 0 and o["role"] not in ("unused",):
            o["note"] = f"was '{o['role']}' by name; empty and no screen uses it"
            o["role"], o["business_name"], o["belongs_to"] = "unused", None, None
    return out


print(f"model: {MODEL}")
labeled_pages = label_pages()
labeled_tables = label_tables()

by_url = {p["url"]: p for p in labeled_pages}
entities = []
for p in cat["pages"]:
    lab = by_url.get(p["url"])
    if not lab:
        continue
    entities.append({**lab, "menu_path": p["menu_path"], "kind": p["kind"], "primary_table": p["primary_table"],
                     "related_tables": p["related_tables"], "filters": p["filters"], "confidence": p["confidence"]})
missing = [p["url"] for p in cat["pages"] if p["primary_table"] and p["url"] not in by_url]

json.dump({"model": MODEL, "screens": entities, "other_tables": labeled_tables, "missing_from_ai": missing},
          open(os.path.join(HERE, "out", "catalog_labeled.json"), "w", encoding="utf-8"), indent=2, ensure_ascii=False)

md = [f"# Labeled catalog ({MODEL})", "", f"{len(entities)} screens, {len(labeled_tables)} other tables classified", "",
      "## Screens", "", "| Name | Users might say | Opens | Data | Stage |", "|---|---|---|---|---|"]
for e in entities:
    md.append(f"| {e['name']} | {', '.join(e.get('synonyms', [])[:7])} | `{e['url']}` | `{e['primary_table']}` | {e.get('stage') or ''} |")
md += ["", "## Tables with no screen", "", "| Table | Role | Name | Belongs to | Rows | Note |", "|---|---|---|---|---|---|"]
for t in sorted(labeled_tables, key=lambda x: (x["role"], x["table"])):
    md.append(f"| `{t['table']}` | {t['role']} | {t.get('business_name') or ''} | {t.get('belongs_to') or ''} | {t.get('rows')} | {t.get('note') or ''} |")
open(os.path.join(HERE, "out", "catalog_labeled.md"), "w", encoding="utf-8").write("\n".join(md))
print(f"screens labeled: {len(entities)} | tables classified: {len(labeled_tables)} | missing: {len(missing)}")
