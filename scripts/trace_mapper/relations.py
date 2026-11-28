"""
Find the links between tables (the database has no foreign keys) and verify each
one against the real data.

Two sources:
  1. Create-form dropdowns seen by the crawler: <select name="city_id"> whose option
     values are ids -> find the table whose `id` column contains all those values
     and whose text column contains the option labels.
  2. Every *_id column in every table -> guess the parent table from the name, then
     check that the column's values really exist in that table's id column.

  python relations.py [trace.json]  -> out/relations.json + out/relations.md
"""
import glob, json, os, re, sys
import pymysql

HERE = os.path.dirname(os.path.abspath(__file__))
path = sys.argv[1] if len(sys.argv) > 1 else sorted(glob.glob(os.path.join(HERE, "out", "trace_*.json")))[-1]
d = json.load(open(path, encoding="utf-8"))
DB = d["database"]
conn = pymysql.connect(host=os.environ.get("TRACE_DB_HOST", "127.0.0.1"), user=os.environ.get("TRACE_DB_USER", "root"),
                       password=os.environ.get("TRACE_DB_PASS", ""), database=DB, autocommit=True)
cur = conn.cursor()

cur.execute("SELECT table_name, column_name, data_type FROM information_schema.columns WHERE table_schema=%s ORDER BY table_name, ordinal_position", (DB,))
COLS = {}
for t, c, typ in cur.fetchall():
    COLS.setdefault(t, {})[c] = typ
TABLES = set(COLS)
TEXT_TYPES = {"varchar", "char", "text", "tinytext", "mediumtext"}


def q(sql, args=()):
    cur.execute(sql, args)
    return cur.fetchall()


def candidates_for(col):
    """Possible parent tables for a column like city_id / emp_type_id / created_by."""
    base = re.sub(r"_?id$", "", col, flags=re.I).lower()
    if not base:
        return []
    names = [base, base + "s", base + "es", base + "_master", base + "_mst", base + "_header", "master_" + base, base.rstrip("s")]
    out = [n for n in names if n in TABLES]
    if not out:  # loose: table that ends or starts with the base word (emp_type -> employee_type is not caught; ok)
        out = sorted((t for t in TABLES if t.endswith("_" + base) or t.startswith(base + "_")), key=len)[:3]
    return out


def label_column(table, sample_texts=None):
    """The column people see in dropdowns: matches option texts if given, else name/title-like."""
    texts = [c for c, typ in COLS.get(table, {}).items() if typ in TEXT_TYPES]
    if sample_texts:
        best, hits = None, 0
        for c in texts:
            ph = ",".join(["%s"] * len(sample_texts))
            n = q(f"SELECT COUNT(DISTINCT `{c}`) FROM `{table}` WHERE `{c}` IN ({ph})", sample_texts)[0][0]
            if n > hits:
                best, hits = c, n
        if best:
            return best
    for pref in ("name", f"{table}_name", "title", "label", "description"):
        if pref in texts:
            return pref
    named = [c for c in texts if "name" in c]
    return named[0] if named else (texts[0] if texts else None)


def verify(child, col, parent):
    """Share of distinct non-empty child values that exist in parent.id."""
    if "id" not in COLS.get(parent, {}):
        return 0.0, 0
    total = q(f"SELECT COUNT(DISTINCT `{col}`) FROM `{child}` WHERE `{col}` IS NOT NULL AND `{col}` NOT IN ('', '0')")[0][0]
    if total == 0:
        return None, 0
    hit = q(f"SELECT COUNT(DISTINCT c.`{col}`) FROM `{child}` c JOIN `{parent}` p ON p.id = c.`{col}` WHERE c.`{col}` NOT IN ('', '0')")[0][0]
    return hit / total, total


links = {}  # (child, col) -> link

# ---- 1. create-form dropdowns
pages = {p["url"]: p for p in d["pages"]}
for p in d["pages"]:
    if p.get("kind") != "form":
        continue
    parent_page = pages.get(p.get("parent_url") or "", {})
    form_table = None
    # the form saves into the list page's main table
    cat = os.path.join(HERE, "out", "catalog_draft.json")
    if os.path.exists(cat):
        for c in json.load(open(cat, encoding="utf-8"))["pages"]:
            if c["url"] == p.get("parent_url"):
                form_table = c["primary_table"]
    for s in p.get("selects", []):
        opts = [o for o in s["options"] if (o.get("value") or "").strip() not in ("", "0")]
        ids = [o["value"] for o in opts if re.fullmatch(r"\d+", o["value"] or "")]
        texts = [o["text"] for o in opts if o["text"]][:30]
        field = s["name"].rstrip("[]")
        if not ids:
            if opts:  # fixed list of choices typed into the HTML (an enum)
                links[(form_table, field)] = {"child": form_table, "column": field, "kind": "fixed choices",
                                              "choices": {o["value"]: o["text"] for o in opts[:20]}, "source": p["url"], "confidence": "high"}
            continue
        cands = list(dict.fromkeys(candidates_for(field) + list(p.get("tables", {}))))
        best = None
        for t in cands:
            if t not in TABLES or "id" not in COLS[t]:
                continue
            ph = ",".join(["%s"] * len(ids))
            n = q(f"SELECT COUNT(*) FROM `{t}` WHERE id IN ({ph})", ids)[0][0]
            if n == len(ids):
                lc = label_column(t, texts[:10])
                txt_hits = q(f"SELECT COUNT(*) FROM `{t}` WHERE `{lc}` IN ({','.join(['%s']*len(texts[:10]))})", texts[:10])[0][0] if lc and texts else 0
                name_match = t in candidates_for(field)
                if not txt_hits and not name_match:
                    continue  # small ids like 1,2 exist in almost any table; demand the labels match too
                score = (txt_hits, name_match)
                if best is None or score > best[0]:
                    best = (score, t, lc)
        if not best:
            links[(form_table, field)] = {"child": form_table, "column": field, "kind": "fixed choices",
                                          "choices": {o["value"]: o["text"] for o in opts[:20]}, "source": p["url"], "confidence": "high"}
            continue
        if best:
            links[(form_table, field)] = {"child": form_table, "column": field, "parent": best[1], "parent_key": "id",
                                          "display_column": best[2], "kind": "dropdown (verified)", "source": p["url"],
                                          "confidence": "high" if best[0][0] else "medium"}

# ---- 2. every *_id column in the database
for t, cols in COLS.items():
    for c in cols:
        if c == "id" or not re.search(r"_id$", c, re.I) or (t, c) in links:
            continue
        for parent in candidates_for(c):
            if parent == t:
                continue
            ratio, n = verify(t, c, parent)
            if ratio is None:
                links[(t, c)] = {"child": t, "column": c, "parent": parent, "parent_key": "id", "display_column": label_column(parent),
                                 "kind": "name only (column empty, cannot verify)", "confidence": "low"}
                break
            if ratio >= 0.9:
                links[(t, c)] = {"child": t, "column": c, "parent": parent, "parent_key": "id", "display_column": label_column(parent),
                                 "kind": f"data verified ({ratio:.0%} of {n} values match)", "confidence": "high" if ratio == 1 else "medium"}
                break

# ---- 3. joins the pages actually ran (strongest evidence)
for p in d["pages"]:
    for st in p["statements"]:
        for j in st["joins"]:
            m = re.fullmatch(r"(\w+)\.(\w+) = (\w+)\.(\w+)", j)
            if not m:
                continue
            a_t, a_c, b_t, b_c = m.groups()
            child, col, parent = (a_t, a_c, b_t) if b_c == "id" else ((b_t, b_c, a_t) if a_c == "id" else (None, None, None))
            if child and child in TABLES and parent in TABLES:
                key = (child, col)
                prev = links.get(key)
                if not prev or "used by the app" not in prev["kind"]:
                    links[key] = {"child": child, "column": col, "parent": parent, "parent_key": "id",
                                  "display_column": (prev or {}).get("display_column") or label_column(parent),
                                  "kind": "used by the app (join seen at runtime)", "source": p["url"], "confidence": "high"}

# ---- 4. *_id columns still unexplained
unresolved = sorted(f"{t}.{c}" for t, cols in COLS.items() for c in cols
                    if c != "id" and re.search(r"_id$", c, re.I) and (t, c) not in links)

out = sorted(links.values(), key=lambda x: (str(x["child"]), x["column"]))
json.dump({"links": out, "unresolved": unresolved}, open(os.path.join(HERE, "out", "relations.json"), "w", encoding="utf-8"), indent=2)
by_conf = {}
for l in out:
    by_conf[l["confidence"]] = by_conf.get(l["confidence"], 0) + 1
print(f"links found: {len(out)}  {by_conf}  | *_id columns unresolved: {len(unresolved)}")
