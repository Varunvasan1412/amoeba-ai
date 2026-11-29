"""Record creation driven by the entity catalog.

  "create employee Ravi, Erode, team leader, monthly salary"
    -> which record type   (catalog screens, LLM picks)        -> employee
    -> values as said      (LLM, given real columns + links)   -> {name: Ravi, city_id: "Erode", designation_id: "team leader", salary_type: "monthly"}
    -> names to ids        (lookups in the client DB, links)   -> {city_id: 12, designation_id: 3, salary_type: "1"}
    -> anything not found or ambiguous is asked back, never guessed.

All lookups on the client database are parameterised: user text never becomes SQL.
"""
import json
import logging
import re
from datetime import date
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional

from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import or_
from sqlmodel import select

from app.models.catalog import CatalogEntity, CatalogLink
from app.models.client_config import ClientConfig
from app.services import catalog_service

logger = logging.getLogger(__name__)

# Filled by the application, never by the user.
SYSTEM_COLUMNS = {"id", "created_at", "updated_at", "created_by", "updated_by", "deleted_at", "log_status"}
_IDENT = re.compile(r"^[A-Za-z0-9_]+$")


# ------------------------------------------------------------------ client DB access (parameterised)
class ClientDB:
    """Parameterised access to a client's database.

    Shared hosting (e.g. Hostinger) limits connections per hour per DB user, and the client's own app uses
    the same allowance. So connections are POOLED (reused) per database and event loop, and table columns
    are cached for a few minutes instead of re-read on every message."""
    _pools: Dict[Any, Any] = {}
    _columns: Dict[Any, Any] = {}
    COLUMNS_TTL = 600  # seconds

    def __init__(self, url: str):
        self.url = make_url(url)
        self.mysql = "mysql" in self.url.drivername
        self._key = str(self.url)

    async def _pool(self):
        import asyncio
        key = (self._key, id(asyncio.get_running_loop()))
        pool = ClientDB._pools.get(key)
        if pool is None:
            if self.mysql:
                import aiomysql
                pool = await aiomysql.create_pool(host=self.url.host, port=self.url.port or 3306, user=self.url.username,
                                                  password=self.url.password or "", db=self.url.database, charset="utf8mb4",
                                                  autocommit=True, minsize=0, maxsize=3, pool_recycle=280)
            else:
                import asyncpg
                pool = await asyncpg.create_pool(user=self.url.username, password=self.url.password, database=self.url.database,
                                                 host=self.url.host, port=self.url.port or 5432, min_size=0, max_size=3)
            ClientDB._pools[key] = pool
        return pool

    async def fetch(self, sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
        pool = await self._pool()
        if self.mysql:
            import aiomysql
            async with pool.acquire() as conn:
                async with conn.cursor(aiomysql.DictCursor) as cur:
                    # no args -> pass None, or the driver treats every "%" (e.g. LIKE '%abc%') as a placeholder
                    await cur.execute(sql, args if args else None)
                    return list(await cur.fetchall())
        n = iter(range(1, 1000))
        pg_sql = re.sub(r"%s", lambda _: f"${next(n)}", sql).replace("`", '"')
        async with pool.acquire() as conn:
            return [dict(r) for r in await conn.fetch(pg_sql, *args)]

    async def _all_columns(self) -> Dict[str, List[Dict[str, Any]]]:
        """Every table's columns in ONE query, cached for COLUMNS_TTL seconds."""
        import time
        hit = ClientDB._columns.get(self._key)
        if hit and time.time() - hit[0] < self.COLUMNS_TTL:
            return hit[1]
        schema = "DATABASE()" if self.mysql else "current_schema()"
        extra = "extra" if self.mysql else "'' AS extra"
        rows = await self.fetch(f"""SELECT table_name AS t, column_name AS name, data_type AS type, is_nullable AS nullable,
                                          column_default AS dflt, {extra}
                                   FROM information_schema.columns WHERE table_schema = {schema}
                                   ORDER BY table_name, ordinal_position""")
        out: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            r = {k.lower(): v for k, v in r.items()}
            out.setdefault(r.pop("t"), []).append(r)
        ClientDB._columns[self._key] = (time.time(), out)
        return out

    async def columns(self, table: str) -> List[Dict[str, Any]]:
        return list((await self._all_columns()).get(table, []))


async def client_db(session: AsyncSession, client_id: int) -> Optional[ClientDB]:
    cfg = await session.get(ClientConfig, client_id)
    return ClientDB(cfg.db_connection_url) if cfg and cfg.db_connection_url else None


# ------------------------------------------------------------------ 1. which record type
_TARGET_PROMPT = """A user of a business app wants to {doing} {what}. Which kind of record is it about?
Pick only from the candidate screens given; match on meaning (users use everyday words and abbreviations).
Return JSON: {{"screen_id": <id or null>}}"""

_DOING = {"create": ("add", "a new record"), "update": ("change", "an existing record"),
          "delete": ("delete", "an existing record"), "read": ("look at", "records")}


async def resolve_record_target(session: AsyncSession, client_id: int, text: str, action: str = "create",
                                llm=None) -> Optional[CatalogEntity]:
    """Which screen (and so which table) a create/update/delete/read request is about, from the catalog."""
    cands = [e for e in await catalog_service.shortlist(session, client_id, text, k=10)
             if e.primary_table and e.kind != "report"]
    if not cands:
        return None
    llm = llm or await _brain(session, client_id)
    doing, what = _DOING.get(action, _DOING["read"])
    menu = [{"screen_id": e.id, "name": e.name, "kind": e.kind, "also_called": (e.synonyms or [])[:8], "what": e.description} for e in cands]
    d = await _ask_json(llm, _TARGET_PROMPT.format(doing=doing, what=what), {"message": text, "candidates": menu})
    sid = str((d or {}).get("screen_id") or "")
    chosen = next((e for e in cands if str(e.id) == sid), None)
    if chosen is None:
        return None
    if action == "create" and chosen.kind != "form":  # creating: prefer the add-new form's entry (same table)
        chosen = next((e for e in cands if e.kind == "form" and e.primary_table == chosen.primary_table), chosen)
    elif action != "create" and chosen.kind == "form":  # otherwise the list screen
        chosen = next((e for e in cands if e.kind != "form" and e.primary_table == chosen.primary_table), chosen)
    return chosen


async def resolve_create_target(session: AsyncSession, client_id: int, text: str, llm=None) -> Optional[CatalogEntity]:
    return await resolve_record_target(session, client_id, text, "create", llm=llm)


# ------------------------------------------------------------------ 2. values as the user said them
_EXTRACT_PROMPT = """Extract the values for a new {record} record from the user's message.
You get the table's real columns. A column marked "pick from" holds one item of a list; its "examples" show
what that list contains, so use them to understand what the column means (a job title, a place, a category...).
Put a value there only if it is that kind of thing, and return the text as the user said it; it is looked up later.
For "choices", return the user's wording.
Dates as YYYY-MM-DD (today is {today}). Numbers as numbers.
Only include columns the user actually gave a value for. Never invent values. Put anything the user said that
fits no column into "unused".
The message may contain follow-up replies after the first request: a later value for the same column replaces the
earlier one, and the replaced words are dropped (put them in "unused"; never move them to a different column), and instructions like "skip department" mean leave that column out; they are not values and not "unused".
Return JSON: {{"values": {{"<column>": <value>, ...}}, "unused": ["..."]}}"""


async def extract_values(llm, record: str, cols: List[Dict[str, Any]], links: Dict[str, CatalogLink], text: str,
                         examples: Optional[Dict[str, List[str]]] = None) -> Dict[str, Any]:
    spec = []
    for c in cols:
        if c["name"].lower() in SYSTEM_COLUMNS or "auto_increment" in str(c.get("extra") or ""):
            continue
        item = {"column": c["name"], "type": c["type"]}
        l = links.get(c["name"])
        if l and l.parent_table:
            item["pick from"] = l.parent_table
            if examples and examples.get(c["name"]):
                item["examples"] = examples[c["name"]]
        elif l and l.choices:
            item["choices"] = list(l.choices.values())[:20]
        spec.append(item)
    d = await _ask_json(llm, _EXTRACT_PROMPT.format(record=record, today=date.today().isoformat()),
                        {"message": text, "columns": spec})
    if d is None:  # never turn a failed AI call into an empty record
        raise RuntimeError("value extraction failed")
    vals = (d or {}).get("values") or {}
    known = {c["name"] for c in cols}
    return {"values": {k: v for k, v in vals.items() if k in known and v not in (None, "")},
            "unused": [str(u) for u in ((d or {}).get("unused") or []) if u]}


# ------------------------------------------------------------------ 3. names -> ids
async def lookup(db: ClientDB, link: CatalogLink, said: Any) -> Dict[str, Any]:
    """Find the parent row the user meant. Returns {"id", "label"} or {"options": [...]} or {"missing": True}."""
    if link.choices:
        s = str(said).strip().lower()
        for k, v in link.choices.items():
            if s in (str(k).lower(), str(v).lower()):
                return {"id": k, "label": v}
        starts = [(k, v) for k, v in link.choices.items() if str(v).lower().startswith(s) or s in str(v).lower()]
        if len(starts) == 1:
            return {"id": starts[0][0], "label": starts[0][1]}
        return {"options": [v for _, v in (starts or link.choices.items())][:8]}

    t, key, disp = link.parent_table, link.parent_key or "id", link.display_column or "name"
    if not all(_IDENT.match(x or "") for x in (t, key, disp)):
        return {"missing": True}
    s = str(said).strip()
    if re.fullmatch(r"\d+", s):  # user gave the id itself
        rows = await db.fetch(f"SELECT `{key}` AS id, `{disp}` AS label FROM `{t}` WHERE `{key}` = %s LIMIT 1", (s,))
        if rows:
            return rows[0]
    def one_or_options(rows):
        uniq = list({str(r["id"]): r for r in rows}.values())  # duplicate rows with the same id count once
        if len(uniq) == 1:
            return uniq[0]
        if len(uniq) > 1:
            return {"options": [f"{r['label']} (#{r['id']})" if [x["label"] for x in uniq].count(r["label"]) > 1 else r["label"] for r in uniq]}
        return None

    for sql, arg in (
        (f"SELECT `{key}` AS id, `{disp}` AS label FROM `{t}` WHERE LOWER(`{disp}`) = LOWER(%s) LIMIT 10", s),
        (f"SELECT `{key}` AS id, `{disp}` AS label FROM `{t}` WHERE LOWER(`{disp}`) LIKE LOWER(%s) LIMIT 10", f"%{s}%"),
        # the stored name inside what the user typed: "manufacturing department" -> "Manufacturing"
        (f"SELECT `{key}` AS id, `{disp}` AS label FROM `{t}` WHERE CHAR_LENGTH(`{disp}`) >= 3 AND LOWER(%s) LIKE CONCAT('%%', LOWER(`{disp}`), '%%') LIMIT 10", s),
    ):
        hit = one_or_options(await db.fetch(sql, (arg,)))
        if hit:
            return hit
    rows = await db.fetch(f"SELECT `{key}` AS id, `{disp}` AS label FROM `{t}` LIMIT 3000")  # typos: "Eorde"
    scored = sorted(((SequenceMatcher(None, s.lower(), str(r["label"]).lower()).ratio(), r) for r in rows if r["label"]), key=lambda x: -x[0])
    if scored and scored[0][0] >= 0.85 and (len(scored) == 1 or scored[0][0] - scored[1][0] > 0.05):
        return scored[0][1]
    return {"missing": True, "options": [r["label"] for sc, r in scored[:5] if sc >= 0.6]}


async def prepare_create(session: AsyncSession, client_id: int, table: str, record_name: str, text: str, llm=None) -> Dict[str, Any]:
    """Values ready to insert, what to show the user, and what to ask back."""
    db = await client_db(session, client_id)
    if db is None:
        raise RuntimeError("client has no database connection")
    cols = await db.columns(table)
    if not cols:
        raise RuntimeError(f"table {table} not found in client database")
    links = {l.column: l for l in (await session.execute(select(CatalogLink).where(
        CatalogLink.client_id == client_id, CatalogLink.child_table == table, CatalogLink.status != "rejected"))).scalars()}
    llm = llm or await _brain(session, client_id)
    examples = {}
    for col, l in links.items():
        if l.parent_table and all(_IDENT.match(x or "") for x in (l.parent_table, l.display_column or "name")):
            try:
                rows = await db.fetch(f"SELECT DISTINCT `{l.display_column or 'name'}` AS v FROM `{l.parent_table}` LIMIT 6")
                examples[col] = [str(r["v"]) for r in rows if r["v"]]
            except Exception:
                pass
    ext = await extract_values(llm, record_name, cols, links, text, examples)
    said = ext["values"]

    fields, display, questions = {}, {}, []
    for col, val in said.items():
        label = _label(col)
        link = links.get(col)
        if not link or (not link.parent_table and not link.choices):
            fields[col] = val
            display[label] = val
            continue
        hit = await lookup(db, link, val)
        if "id" in hit:
            fields[col] = hit["id"]
            display[label] = hit["label"]
        elif hit.get("options"):
            questions.append(f"**{label}**: which one did you mean for \"{val}\"? " + ", ".join(map(str, hit["options"][:6])))
        else:
            questions.append(f"**{label}**: I couldn't find \"{val}\". Please check the spelling or add it first.")
    if not fields and not questions:
        questions.append("I couldn't find any details for the new record in your message. What should I fill in?")
    return {"fields": fields, "display": display, "questions": questions, "not_saved": ext["unused"]}


# ------------------------------------------------------------------ helpers
def _label(col: str) -> str:
    return re.sub(r"_id$", "", col).replace("_", " ").strip().title()


async def _brain(session: AsyncSession, client_id: int):
    return await catalog_service.client_llm(session, client_id)


async def _ask_json(llm, system: str, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    from langchain_core.messages import HumanMessage, SystemMessage
    try:
        res = await llm.ainvoke([SystemMessage(content=system), HumanMessage(content=json.dumps(payload, ensure_ascii=False, default=str))])
        txt = res.content if isinstance(res.content, str) else json.dumps(res.content)
        m = re.search(r"\{.*\}", txt, re.S)
        return json.loads(m.group(0)) if m else None
    except Exception as e:
        logger.warning(f"[CATALOG CRUD] LLM call failed: {e}")
        return None


# ------------------------------------------------------------------ update / delete: find the record
_FIND_PROMPT = """The user wants to {action} an existing {record} record. Write ONE read-only {dialect} SELECT that finds
the record(s) they mean. Use only the description of WHICH record (name, number, date, customer...), never the
change they want to make. Main table: {table}. Use only the tables and columns given; join linked tables to match
by name. Select the main table's primary key AS id, plus 2-4 columns that let a person recognise the record
(show names, not ids). Match text loosely (LIKE '%...%', case-insensitive). Order the most likely match first.
Return JSON: {{"sql": "..."}} or {{"sql": null}} if the message doesn't say which record."""


async def find_records(session: AsyncSession, client_id: int, table: str, record_name: str, text: str,
                       action: str = "update", llm=None) -> Optional[List[Dict[str, Any]]]:
    """Rows [{id, ...readable columns}] the user refers to, [] if none, None if the catalog path can't tell."""
    from app.services.catalog_report import check_sql, UnsafeSQL, _plain
    db = await client_db(session, client_id)
    if db is None:
        return None
    links = (await session.execute(select(CatalogLink).where(
        CatalogLink.client_id == client_id, CatalogLink.child_table == table,
        CatalogLink.status != "rejected", or_(CatalogLink.confidence != "low", CatalogLink.status == "approved")))).scalars().all()
    schema, ctx_links = {}, []
    for t in [table] + [l.parent_table for l in links if l.parent_table]:
        if t in schema or not _IDENT.match(t or ""):
            continue
        cols = await db.columns(t)
        if cols:
            schema[t] = [f"{c['name']} {c['type']}" for c in cols]
    for l in links:
        if l.parent_table in schema:
            ctx_links.append(f"{table}.{l.column} -> {l.parent_table}.{l.parent_key or 'id'} (name: {l.display_column or 'name'})")
        elif l.choices:
            ctx_links.append(f"{table}.{l.column} values: " + ", ".join(f"{k}={v}" for k, v in list(l.choices.items())[:12]))
    if table not in schema:
        return None
    dialect = "mysql" if db.mysql else "postgres"
    llm = llm or await _brain(session, client_id)
    prompt = _FIND_PROMPT.format(action=action, record=record_name, table=table, dialect="MySQL" if db.mysql else "PostgreSQL")
    plan = await _ask_json(llm, prompt, {"message": text, "tables": schema, "links": ctx_links})
    if plan is None:
        return None
    if not plan.get("sql"):
        if action != "update":
            return []  # never offer a list of records to DELETE when the user didn't say which one
        # "edit qt slip": no particular record named -> offer the newest records of that table to pick from
        cols = [c.split(" ")[0] for c in schema[table]]
        show = [c for c in cols if re.search(r"(name|number|code|no)$", c, re.I) and not c.endswith("_id")][:3]
        if "id" not in cols or not all(_IDENT.match(c) for c in show):
            return None
        sel = ", ".join(["`id`"] + [f"`{c}`" for c in show])
        rows = [{k: _plain(v) for k, v in r.items()} for r in await db.fetch(f"SELECT {sel} FROM `{table}` ORDER BY `id` DESC LIMIT 10")]
        return list({str(r["id"]): r for r in rows}.values())
    try:
        safe = check_sql(plan["sql"], set(schema), dialect)
        safe = re.sub(r"LIMIT\s+\d+\s*$", "LIMIT 10", safe, flags=re.I)
        rows = [{k: _plain(v) for k, v in r.items()} for r in await db.fetch(safe)]
    except (UnsafeSQL, Exception) as e:
        logger.info(f"[CATALOG CRUD] find_records failed: {e}")
        return None
    if rows and "id" not in rows[0]:
        return None
    seen, out = set(), []
    for r in rows:  # same record via several joined rows counts once
        if str(r["id"]) not in seen:
            seen.add(str(r["id"]))
            out.append(r)
    return out


async def load_record(session: AsyncSession, client_id: int, table: str, record_id: Any) -> Optional[Dict[str, Any]]:
    from app.services.catalog_report import _plain
    db = await client_db(session, client_id)
    if db is None or not _IDENT.match(table):
        return None
    rows = await db.fetch(f"SELECT * FROM `{table}` WHERE `id` = %s LIMIT 1", (record_id,))
    return {k: _plain(v) for k, v in rows[0].items()} if rows else None


# ------------------------------------------------------------------ update: the new values
_UPDATE_PROMPT = """The user wants to change an existing {record} record. You get its current values and the table's columns.
Return ONLY the columns the user asks to change, with the new value as the user said it (for "pick from" columns the
text as said, e.g. "Coimbatore"; it is looked up later). Do not repeat unchanged values. Dates YYYY-MM-DD (today is {today}).
Relative changes ("increase salary by 5000") must be computed from the current value.
Return JSON: {{"values": {{"<column>": <new value>}}, "unused": ["..."]}}"""


async def prepare_update(session: AsyncSession, client_id: int, table: str, record_name: str, record: Dict[str, Any],
                         text: str, llm=None) -> Dict[str, Any]:
    db = await client_db(session, client_id)
    if db is None:
        raise RuntimeError("client has no database connection")
    cols = await db.columns(table)
    links = {l.column: l for l in (await session.execute(select(CatalogLink).where(
        CatalogLink.client_id == client_id, CatalogLink.child_table == table, CatalogLink.status != "rejected"))).scalars()}
    spec = []
    for c in cols:
        if c["name"].lower() in SYSTEM_COLUMNS:
            continue
        item = {"column": c["name"], "type": c["type"], "current": record.get(c["name"])}
        l = links.get(c["name"])
        if l and l.parent_table:
            item["pick from"] = l.parent_table
        elif l and l.choices:
            item["choices"] = list(l.choices.values())[:20]
        spec.append(item)
    llm = llm or await _brain(session, client_id)
    d = await _ask_json(llm, _UPDATE_PROMPT.format(record=record_name, today=date.today().isoformat()), {"message": text, "columns": spec})
    if d is None:
        raise RuntimeError("value extraction failed")
    known = {c["name"] for c in cols} - SYSTEM_COLUMNS
    said = {k: v for k, v in (d.get("values") or {}).items() if k in known}

    fields, display, questions = {}, {}, []
    for col, val in said.items():
        label = _label(col)
        link = links.get(col)
        old = record.get(col)
        old_shown = old
        if link and (link.parent_table or link.choices) and old not in (None, "", 0, "0"):
            hit = await lookup(db, link, old)  # show the old value by name too
            old_shown = hit.get("label", old) if "id" in hit else old
        if not link or (not link.parent_table and not link.choices):
            new_id, new_shown = val, val
        else:
            hit = await lookup(db, link, val)
            if "id" not in hit:
                opts = hit.get("options")
                questions.append(f"**{label}**: " + (f"which one did you mean for \"{val}\"? " + ", ".join(map(str, opts[:6]))
                                                      if opts else f"I couldn't find \"{val}\"."))
                continue
            new_id, new_shown = hit["id"], hit["label"]
        if str(old) == str(new_id):
            continue  # no actual change
        fields[col] = new_id
        display[label] = {"old": old_shown, "new": new_shown}
    nothing_requested = not said
    if not fields and not questions and not nothing_requested:
        questions.append("I couldn't tell what to change. Which field should get which new value?")
    return {"fields": fields, "display": display, "questions": questions, "nothing_requested": nothing_requested}


def record_label(record_name: str, row: Dict[str, Any]) -> str:
    """'Customer (Dhanasri | 9342701117)': name-like values first, no repeats, no raw ids."""
    keys = [k for k in row if k != "id" and not str(k).endswith("_id") and str(row[k]).strip() not in ("", "None", "0", "0.0")]
    keys.sort(key=lambda k: (0 if "name" in str(k).lower() else 1))
    parts = []
    for k in keys:
        v = str(row[k])
        if v not in parts:
            parts.append(v)
    parts = parts[:3]
    return f"{record_name} (" + " | ".join(parts) + ")" if parts else f"{record_name} #{row.get('id')}"


# ------------------------------------------------------------------ "change Dharshini's mobile": which table is Dharshini in?
_WHO_PROMPT = """The user refers to one existing record in a business app. Return the words that identify that record
(a name, a number, a code), not the change requested. Return JSON: {"search": "..."} or {"search": null}."""


async def which_tables_have(session: AsyncSession, client_id: int, text: str, llm=None) -> Dict[str, Any]:
    """Look the named record up in the main tables of the catalog.
    Returns {"search": str|None, "hits": [{"table", "screen", "label"}]} (searches up to 80 main tables)."""
    db = await client_db(session, client_id)
    llm = llm or await _brain(session, client_id)
    who = await _ask_json(llm, _WHO_PROMPT, {"message": text})
    search = (who or {}).get("search")
    if db is None or not search or len(str(search).strip()) < 2:
        return {"search": search, "hits": []}
    search = str(search).strip()
    screens = (await session.execute(select(CatalogEntity).where(
        CatalogEntity.client_id == client_id, CatalogEntity.status != "rejected",
        CatalogEntity.kind.in_(["master", "transaction"])))).scalars().all()
    # Several screens can share a table (a dashboard and the list). Name each table after its master screen
    # (Employee, not Attendance Entry), else its plainest list screen: the one joining the fewest other tables.
    screens = sorted(screens, key=lambda e: (e.kind != "master", len(e.related_tables or []), len(e.filters or [])))
    seen, parts = set(), []
    for e in screens:
        t = e.primary_table
        if not t or t in seen or not _IDENT.match(t):
            continue
        seen.add(t)
        if len(seen) > 80:
            break
        cols = [c["name"] for c in await db.columns(t)
                if "name" in c["name"].lower() and not c["name"].lower().endswith("_id") and c["type"] in ("varchar", "char", "text")
                and _IDENT.match(c["name"])]
        if cols:
            parts.append((t, e, cols[:3]))
    if not parts:
        return {"search": search, "hits": []}
    # ONE round trip for all tables (connections are limited on shared hosting)
    sql = " UNION ALL ".join(
        f"(SELECT %s AS t, CAST(`{cols[0]}` AS CHAR) AS label FROM `{t}` WHERE "
        + " OR ".join(f"LOWER(`{c}`) LIKE LOWER(%s)" for c in cols) + " LIMIT 1)"
        for t, _e, cols in parts)
    args = []
    for t, _e, cols in parts:
        args += [t] + [f"%{search}%"] * len(cols)
    try:
        rows = await db.fetch(sql, tuple(args))
    except Exception as ex:
        logger.info(f"[CATALOG CRUD] name lookup failed: {ex}")
        return {"search": search, "hits": []}
    by_table = {t: e for t, e, _ in parts}
    hits = [{"table": r["t"], "screen": by_table[r["t"]], "label": r["label"]} for r in rows if r["t"] in by_table]
    return {"search": search, "hits": hits}


# ------------------------------------------------------------------ edit form ("edit QT-10" with no change named)
_AUDIT = re.compile(r"(^|_)(created|modified|updated|deleted)(_|$)|_by$|^log_status$|password|token|latitude|longitude", re.I)
_NUM = {"int", "bigint", "smallint", "tinyint", "mediumint", "decimal", "float", "double", "numeric", "real", "integer"}
_DATE = {"date", "datetime", "timestamp"}


async def build_edit_form(session: AsyncSession, client_id: int, table: str, record: Dict[str, Any],
                          record_name: str, max_fields: int = 25) -> Dict[str, Any]:
    """A pre-filled edit form for the widget's DynamicForm: dropdowns come from verified links / fixed choices."""
    db = await client_db(session, client_id)
    cols = await db.columns(table)
    links = {l.column: l for l in (await session.execute(select(CatalogLink).where(
        CatalogLink.client_id == client_id, CatalogLink.child_table == table, CatalogLink.status != "rejected"))).scalars()}
    fields = []
    for c in cols:
        name, typ = c["name"], str(c["type"]).lower()
        if name.lower() in SYSTEM_COLUMNS or _AUDIT.search(name) or "auto_increment" in str(c.get("extra") or ""):
            continue
        val = record.get(name)
        link = links.get(name)
        has_value = val not in (None, "", 0, "0", 0.0)
        if not has_value and not link:
            continue  # keep the form short: empty plain fields are rarely what the user wants to edit
        f = {"field": name, "label": _label(name), "initial_value": val}
        if link and link.choices:
            f["type"] = "dropdown"
            f["options"] = [{"value": k, "label": v} for k, v in link.choices.items()]
        elif link and link.parent_table and all(_IDENT.match(x or "") for x in (link.parent_table, link.parent_key or "id", link.display_column or "name")):
            try:
                rows = await db.fetch(f"SELECT `{link.parent_key or 'id'}` AS v, `{link.display_column or 'name'}` AS l "
                                      f"FROM `{link.parent_table}` ORDER BY `{link.display_column or 'name'}` LIMIT 300")
                seen, opts = set(), []
                for r in rows:
                    if str(r["v"]) not in seen and r["l"] not in (None, ""):
                        seen.add(str(r["v"]))
                        opts.append({"value": r["v"], "label": str(r["l"])})
                f["type"], f["options"] = "dropdown", opts
            except Exception:
                f["type"] = "number"
        elif typ in _DATE:
            f["type"] = "date"
            f["initial_value"] = str(val)[:10] if val else None
        elif typ in _NUM:
            f["type"] = "number"
        elif typ in ("text", "mediumtext", "longtext"):
            f["type"] = "textarea"
        else:
            f["type"] = "text"
        fields.append(f)
        if len(fields) >= max_fields:
            break
    return {"table_name": table, "label": f"Edit {record_name}", "display_title": f"Edit {record_name}", "fields": fields}


async def describe_changes(session: AsyncSession, client_id: int, table: str, record: Dict[str, Any],
                           submitted: Dict[str, Any]) -> Dict[str, Any]:
    """Keep only fields whose value really changed; show old -> new by name (City: Erode -> Chennai)."""
    db = await client_db(session, client_id)
    links = {l.column: l for l in (await session.execute(select(CatalogLink).where(
        CatalogLink.client_id == client_id, CatalogLink.child_table == table, CatalogLink.status != "rejected"))).scalars()}
    changed, display = {}, {}

    def same(a, b):
        if a in (None, "") and b in (None, ""):
            return True
        sa, sb = str(a), str(b)
        # the form shows dates as YYYY-MM-DD; a datetime column holding that day is unchanged
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", sb) and re.match(r"\d{4}-\d{2}-\d{2}[T ]", sa):
            return sa[:10] == sb
        try:
            return float(a) == float(b)
        except (TypeError, ValueError):
            return str(a).strip() == str(b).strip()

    for col, new in submitted.items():
        if col not in record or same(record.get(col), new):
            continue
        changed[col] = new
        old_shown, new_shown = record.get(col), new
        link = links.get(col)
        if link and (link.parent_table or link.choices):
            for which in ("old", "new"):
                v = record.get(col) if which == "old" else new
                if v in (None, "", 0, "0"):
                    continue
                hit = await lookup(db, link, v)
                if "id" in hit:
                    if which == "old":
                        old_shown = hit["label"]
                    else:
                        new_shown = hit["label"]
        display[_label(col)] = {"old": old_shown, "new": new_shown}
    return {"fields": changed, "display": display}
