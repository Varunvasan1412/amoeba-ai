"""Questions and reports answered from the entity catalog.

  "how many quotations this month?"  /  "sales by customer last quarter"
    -> shortlist the screens the question is about (catalog)
    -> context: their tables' real columns, verified links, stage filters, fixed choices
    -> the client's LLM writes ONE MySQL/Postgres SELECT
    -> sqlglot check: single read-only SELECT, only context tables, no risky functions, LIMIT added
    -> run; on a SQL error the LLM gets one repair attempt; otherwise the caller falls back.
"""
import json
import logging
import re
from datetime import date
from typing import Any, Dict, List, Optional, Set

import sqlglot
from sqlglot import exp
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import or_
from sqlmodel import select

from app.models.catalog import CatalogEntity, CatalogLink
from app.services import catalog_service
from app.services.catalog_crud import ClientDB, client_db, SYSTEM_COLUMNS

logger = logging.getLogger(__name__)

MAX_ROWS = 500
MAX_TABLES = 12
BLOCKED_FUNCS = {"sleep", "benchmark", "load_file", "pg_sleep", "pg_read_file", "pg_ls_dir", "lo_import", "get_lock",
                 "release_lock", "sys_exec", "sys_eval", "dblink", "pg_read_binary_file"}


_DATE_LITERAL = re.compile(r"\d{4}-\d{2}-\d{2}")


class UnsafeSQL(ValueError):
    pass


# ------------------------------------------------------------------ safety
def check_sql(sql: str, allowed: Set[str], dialect: str) -> str:
    """Return a safe, LIMITed version of the query or raise UnsafeSQL."""
    try:
        stmts = [s for s in sqlglot.parse(sql, read=dialect) if s is not None]
    except Exception as e:
        raise UnsafeSQL(f"could not parse SQL: {e}")
    if len(stmts) != 1:
        raise UnsafeSQL("exactly one statement is allowed")
    tree = stmts[0]
    if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
        raise UnsafeSQL(f"only SELECT is allowed (got {tree.key})")
    bad_nodes = [getattr(exp, n) for n in ("Insert", "Update", "Delete", "Drop", "Create", "Alter", "Command", "Into", "Lock", "Set", "Use")
                 if hasattr(exp, n)]
    for node in tree.walk():
        if isinstance(node, tuple(bad_nodes)):
            raise UnsafeSQL(f"{type(node).__name__} is not allowed")
    if re.search(r"\bfor\s+update\b|\block\s+in\s+share\s+mode\b|\binto\s+(out|dump)file\b", sql, re.I):
        raise UnsafeSQL("locking or file output is not allowed")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    used = {t.name.lower() for t in tree.find_all(exp.Table) if t.name}
    unknown = used - {a.lower() for a in allowed} - ctes
    if unknown:
        raise UnsafeSQL(f"tables not allowed here: {', '.join(sorted(unknown))}")
    if any(t.args.get("db") for t in tree.find_all(exp.Table)):
        raise UnsafeSQL("cross-database references are not allowed")
    for f in tree.find_all(exp.Anonymous, exp.Func):
        name = (f.name if isinstance(f, exp.Anonymous) else f.sql_name()).lower()
        if name in BLOCKED_FUNCS:
            raise UnsafeSQL(f"function {name} is not allowed")
    if isinstance(tree, exp.Select) and not tree.args.get("limit"):
        tree = tree.limit(MAX_ROWS)
    return tree.sql(dialect=dialect)


# ------------------------------------------------------------------ context
async def _context(session: AsyncSession, client_id: int, db: ClientDB, question: str, hint_table: Optional[str],
                   forced_entity_id: Optional[int] = None):
    screens = await catalog_service.shortlist(session, client_id, question, k=6)
    if hint_table:
        extra = (await session.execute(select(CatalogEntity).where(
            CatalogEntity.client_id == client_id, CatalogEntity.primary_table == hint_table,
            CatalogEntity.status != "rejected", CatalogEntity.kind != "form"))).scalars().first()
        if extra and extra not in screens:
            screens.append(extra)
    screens = [s for s in screens if s.kind != "form"]
    tables: List[str] = []
    for s in screens:
        for t in [s.primary_table] + list(s.related_tables or [])[:4]:
            if t and t not in tables:
                tables.append(t)
    links = (await session.execute(select(CatalogLink).where(
        CatalogLink.client_id == client_id, CatalogLink.status != "rejected",
        or_(CatalogLink.confidence != "low", CatalogLink.status == "approved")))).scalars().all()
    # add the lookup tables that context tables point to (customer_id -> customer), so names can be shown
    for l in links:
        if l.child_table in tables and l.parent_table and l.parent_table not in tables and len(tables) < MAX_TABLES:
            tables.append(l.parent_table)
    tables = tables[:MAX_TABLES]

    schema = {}
    for t in tables:
        cols = await db.columns(t)
        if cols:
            schema[t] = [f"{c['name']} {c['type']}" for c in cols if c["name"].lower() not in ("created_by", "updated_by")]
    tables = [t for t in tables if t in schema]
    ctx_links = []
    for l in links:
        if l.child_table not in schema:
            continue
        if l.parent_table and l.parent_table in schema:
            ctx_links.append(f"{l.child_table}.{l.column} -> {l.parent_table}.{l.parent_key or 'id'} (show {l.parent_table}.{l.display_column or 'name'})")
        elif l.choices:
            ctx_links.append(f"{l.child_table}.{l.column} values: " + ", ".join(f"{k}={v}" for k, v in list(l.choices.items())[:12]))
    def definition(s):
        # fixed dates in a screen's conditions are its default view period (e.g. "this month"), not its meaning
        conds = [f for f in (s.filters or []) if not _DATE_LITERAL.search(f)]
        stage = s.stage if s.stage and not _DATE_LITERAL.search(s.stage) else None
        return stage or ", ".join(conds[:3]) or None
    ctx_screens = [{"screen": s.name, "also_called": (s.synonyms or [])[:6], "main_table": s.primary_table,
                    "meaning": s.description, "this screen shows rows where": definition(s)}
                   for s in screens]
    # The screen the question NAMES (its own name, menu label or words appear as a phrase): "how many pending
    # invoices" -> the Invoice page. Its records and conditions are then the answer's base, so the number
    # matches what users see on that page.
    named = None
    ql = question.lower()

    def says(phrase: str) -> bool:
        # a page is NAMED only by a multi-word name ("pending invoice", "job card"); a single common word
        # ("invoices", "quotations") is a general question about that kind of record, not about one page
        p = phrase.lower().strip()
        return len(p.split()) >= 2 and bool(re.search(rf"\b{re.escape(p)}s?\b", ql))

    hits = [s for s in screens if s.primary_table in schema and s.kind != "form"
            and any(says(w) for w in [s.name] + list(s.synonyms or []) + catalog_service.menu_words(s.menu_path))]
    # the app's own label ("Pending Invoice" in its menu/links) beats words the AI wrote for another screen
    by_app = [s for s in hits if any(says(w) for w in catalog_service.menu_words(s.menu_path) + [s.name])]
    pick = by_app or hits

    # ---- one phrase, several meanings ("pending invoices" = Invoice page AND Invoice Ageing): answer with the best
    # one, offer the others as "Did you mean" buttons, and learn the client's preferred meaning from the clicks.
    defs = {}
    for s in hits:
        defs.setdefault((s.primary_table, tuple(s.filters or [])), s)
    phrase = None
    alternatives: List[CatalogEntity] = []
    if len(defs) >= 2:
        matched = [w for s in hits for w in [s.name] + list(s.synonyms or []) + catalog_service.menu_words(s.menu_path) if says(w)]
        phrase = re.sub(r"s$", "", max(matched, key=len).lower().strip()) if matched else None
        chosen = None
        if forced_entity_id is not None:
            chosen = next((s for s in defs.values() if s.id == forced_entity_id), None)
        if chosen is None and phrase:
            learned_id = await learned_meaning(session, client_id, phrase)
            chosen = next((s for s in defs.values() if s.id == learned_id), None)
        if chosen is not None:
            pick = [chosen]
        primary_def = (pick[0].primary_table, tuple(pick[0].filters or [])) if len({(s.primary_table, tuple(s.filters or [])) for s in pick}) == 1 else None
        alternatives = [s for d, s in defs.items() if d != primary_def][:MAX_ALTERNATIVES]
    elif forced_entity_id is not None:
        pick = [s for s in hits if s.id == forced_entity_id] or pick
    # only when ONE screen is named: "job cards in cutting" names two (Job Card, Cutting) -> let the question decide.
    # Another screen counts as mentioned by its own name even if that's one word ("Cutting").
    if len({(s.primary_table, tuple(s.filters or [])) for s in pick}) == 1:
        cand = max(pick, key=lambda s: catalog_service._score(question, s))
        others = [s for s in screens if s.kind != "form" and (s.primary_table, tuple(s.filters or [])) != (cand.primary_table, tuple(cand.filters or []))
                  and any(len(w) >= 4 and re.search(rf"\b{re.escape(w.lower())}s?\b", ql) for w in [s.name] + catalog_service.menu_words(s.menu_path))]
        if not others or alternatives:
            named = cand
    if named is not None:
        named_by = [w for w in [named.name] + list(named.synonyms or []) + catalog_service.menu_words(named.menu_path) if says(w)]
        named = {"screen": named.name, "main_table": named.primary_table, "conditions": plain_conditions(named), "entity_id": named.id,
                 "named_by_the_words": max(named_by, key=len) if named_by else named.name}
    meanings = {"phrase": phrase, "alternatives": alternatives} if alternatives and named else None
    return tables, schema, ctx_links, ctx_screens, named, meanings


def plain_conditions(e: CatalogEntity) -> List[str]:
    """A screen's recorded conditions without fixed dates and without the page's own table aliases."""
    conds = [f for f in (e.filters or []) if not _DATE_LITERAL.search(f)]
    return [re.sub(r"`?\w+`?\.(`?\w+`?)", r"\1", c) for c in conds]


LEARN_AFTER = 3        # the same pick this many times in a row becomes the client's default meaning
MAX_ALTERNATIVES = 2


async def learned_meaning(session: AsyncSession, client_id: int, phrase: str) -> Optional[int]:
    """The screen this client's users chose for `phrase` the last LEARN_AFTER times in a row, if any."""
    from app.models.catalog import MeaningChoice
    rows = (await session.execute(select(MeaningChoice.entity_id).where(
        MeaningChoice.client_id == client_id, MeaningChoice.phrase == phrase)
        .order_by(MeaningChoice.id.desc()).limit(LEARN_AFTER))).scalars().all()
    return rows[0] if len(rows) == LEARN_AFTER and len(set(rows)) == 1 else None


async def remember_choice(session: AsyncSession, client_id: int, phrase: str, entity_id: int) -> None:
    from app.models.catalog import MeaningChoice
    session.add(MeaningChoice(client_id=client_id, phrase=phrase, entity_id=entity_id))
    await session.commit()


async def count_records(db: ClientDB, e: CatalogEntity, dialect: str) -> Optional[int]:
    """How many records a screen shows, straight from its recorded definition (no AI call)."""
    where = " AND ".join(f"({c})" for c in plain_conditions(e)) or "1=1"
    try:
        safe = check_sql(f"SELECT COUNT(*) AS n FROM `{e.primary_table}` WHERE {where}", {e.primary_table}, dialect)
        rows = await db.fetch(safe)
        return int(list(rows[0].values())[0]) if rows else None
    except Exception as ex:
        logger.info(f"[CATALOG REPORT] alternative count failed for {e.name}: {ex}")
        return None


_SQL_PROMPT = """You answer business questions by writing ONE read-only {dialect} SELECT query.
Today is {today}. Use only the tables and columns listed. Business words map to screens, and each screen
says which rows it shows: e.g. if "Pending Orders" shows rows where status_id = 0, then "pending orders" means
those rows of that table. Follow the given links for joins, and show names instead of ids (join the linked
table and select its display column). Rows flagged as deleted/inactive (e.g. log_status = 0) are usually hidden by
the screens; apply the same condition the screen uses. Give columns readable aliases.
For "how many" / "total" questions return the number(s); for lists return the useful columns, newest first.
When you join a lookup table (city, category, status...) count the main records with COUNT(DISTINCT main.id):
lookup tables can contain duplicate rows, and a plain COUNT(*) would count a record once per duplicate.
For the same reason, when you LIST records and join lookup tables, use SELECT DISTINCT so each record appears once.
IF "the_user_named_this_screen" is given, the user means exactly the records that screen shows, so the answer
matches what they see on it: select FROM its main_table and apply ALL its conditions. You may join other tables for
names or amounts and add conditions the question asks for (a customer, a period), but never count or list a
different set of records. The words that named the screen ("named_by_the_words", e.g. "pending invoice") are just its
name: they are NOT an extra condition ("pending" there does not mean "with a balance").
Otherwise, when several tables could answer, prefer the table dedicated to the document the user names (an invoice
table for invoice amounts, a receipt table for receipts) and its own amount columns.
Add a date condition ONLY when the question names a time period ("this month", "last week", "in 2026", "today").
Never add conditions the question and the screen definitions don't ask for.
Return JSON: {{"sql": "...", "title": "short title for the result", "explanation": "one plain sentence on what was counted/listed"}}
If the question cannot be answered from these tables, return {{"sql": null, "explanation": "why"}}."""


async def answer(session: AsyncSession, client_id: int, question: str, hint_table: Optional[str] = None, llm=None,
                 meaning_id: Optional[int] = None) -> Optional[Dict[str, Any]]:
    """Returns {"title", "explanation", "sql", "rows"} or None if the catalog path can't answer."""
    db = await client_db(session, client_id)
    if db is None:
        return None
    dialect = "mysql" if db.mysql else "postgres"
    tables, schema, links, screens, named, meanings = await _context(session, client_id, db, question, hint_table, meaning_id)
    if meaning_id is not None and meanings and meanings.get("phrase") and named and named.get("entity_id") == meaning_id:
        await remember_choice(session, client_id, meanings["phrase"], meaning_id)  # the user picked this meaning
    if not tables:
        return None
    llm = llm or await catalog_service.client_llm(session, client_id)
    from langchain_core.messages import HumanMessage, SystemMessage, AIMessage
    system = SystemMessage(content=_SQL_PROMPT.format(dialect="MySQL" if db.mysql else "PostgreSQL", today=date.today().isoformat()))
    payload = {"question": question, "screens": screens, "tables": schema, "links": links}
    if named:
        payload["the_user_named_this_screen"] = named
    user = HumanMessage(content=json.dumps(payload, ensure_ascii=False))
    messages = [system, user]
    last_err = None
    for attempt in range(2):
        try:
            res = await llm.ainvoke(messages)
        except Exception as e:
            logger.warning(f"[CATALOG REPORT] LLM failed: {e}")
            return None
        txt = res.content if isinstance(res.content, str) else json.dumps(res.content)
        m = re.search(r"\{.*\}", txt, re.S)
        try:
            plan = json.loads(m.group(0)) if m else {}
        except Exception:
            plan = {}
        if not plan.get("sql"):
            return {"title": None, "explanation": plan.get("explanation") or "I couldn't answer that from the data.", "sql": None, "rows": None}
        try:
            safe = check_sql(plan["sql"], set(tables), dialect)
            rows = await db.fetch(safe)
            out = {"title": plan.get("title") or "Result", "explanation": plan.get("explanation") or "", "sql": safe,
                   "rows": [{k: _plain(v) for k, v in r.items()} for r in rows]}
            if meanings:
                alts = []
                for alt in meanings["alternatives"]:
                    n = await count_records(db, alt, dialect)
                    alts.append({"entity_id": alt.id, "label": alt.name, "count": n})
                out["meanings"] = {"phrase": meanings["phrase"], "used": named.get("screen"), "alternatives": alts}
            return out
        except UnsafeSQL as e:
            last_err = f"rejected by safety check: {e}"
        except Exception as e:
            last_err = f"database error: {str(e)[:300]}"
        logger.info(f"[CATALOG REPORT] attempt {attempt + 1} failed: {last_err}")
        messages = messages + [AIMessage(content=txt), HumanMessage(content=f"That query failed ({last_err}). Return corrected JSON.")]
    return None


def _plain(v):
    from decimal import Decimal
    from datetime import datetime as _dt, date as _d
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral_value() else float(v)
    if isinstance(v, (_dt, _d)):
        return v.isoformat()
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return v
