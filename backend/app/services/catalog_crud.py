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
    def __init__(self, url: str):
        self.url = make_url(url)
        self.mysql = "mysql" in self.url.drivername

    async def fetch(self, sql: str, args: tuple = ()) -> List[Dict[str, Any]]:
        if self.mysql:
            import aiomysql
            conn = await aiomysql.connect(host=self.url.host, port=self.url.port or 3306, user=self.url.username,
                                          password=self.url.password or "", db=self.url.database, charset="utf8mb4")
            try:
                async with conn.cursor(aiomysql.DictCursor) as cur:
                    await cur.execute(sql, args)
                    return list(await cur.fetchall())
            finally:
                conn.close()
        import asyncpg
        conn = await asyncpg.connect(user=self.url.username, password=self.url.password, database=self.url.database,
                                     host=self.url.host, port=self.url.port or 5432)
        try:
            n = iter(range(1, 1000))
            pg_sql = re.sub(r"%s", lambda _: f"${next(n)}", sql).replace("`", '"')
            return [dict(r) for r in await conn.fetch(pg_sql, *args)]
        finally:
            await conn.close()

    async def columns(self, table: str) -> List[Dict[str, Any]]:
        if self.mysql:
            sql = """SELECT column_name AS name, data_type AS type, is_nullable AS nullable, column_default AS dflt, extra
                     FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = %s ORDER BY ordinal_position"""
        else:
            sql = """SELECT column_name AS name, data_type AS type, is_nullable AS nullable, column_default AS dflt, '' AS extra
                     FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position"""
        rows = await self.fetch(sql, (table,))
        return [{k.lower(): v for k, v in r.items()} for r in rows]


async def client_db(session: AsyncSession, client_id: int) -> Optional[ClientDB]:
    cfg = await session.get(ClientConfig, client_id)
    return ClientDB(cfg.db_connection_url) if cfg and cfg.db_connection_url else None


# ------------------------------------------------------------------ 1. which record type
_TARGET_PROMPT = """A user of a business app wants to add a new record. Which kind of record?
Pick only from the candidate screens given; match on meaning (users use everyday words and abbreviations).
Return JSON: {"screen_id": <id or null>}"""


async def resolve_create_target(session: AsyncSession, client_id: int, text: str, llm=None) -> Optional[CatalogEntity]:
    cands = [e for e in await catalog_service.shortlist(session, client_id, text, k=10)
             if e.primary_table and e.kind != "report"]
    if not cands:
        return None
    llm = llm or await _brain(session, client_id)
    menu = [{"screen_id": e.id, "name": e.name, "kind": e.kind, "also_called": (e.synonyms or [])[:8], "what": e.description} for e in cands]
    d = await _ask_json(llm, _TARGET_PROMPT, {"message": text, "candidates": menu})
    sid = str((d or {}).get("screen_id") or "")
    chosen = next((e for e in cands if str(e.id) == sid), None)
    if chosen and chosen.kind != "form":  # prefer the add-new form's entry (same table)
        form = next((e for e in cands if e.kind == "form" and e.primary_table == chosen.primary_table), None)
        chosen = form or chosen
    return chosen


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
