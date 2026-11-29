"""Entity catalog: import from the trace mapper, and resolve what the user means.

Resolution has two steps and no hardcoded vocabulary:
  1. shortlist: score every screen by how well the query's words match its name,
     synonyms, menu path and description (all of which came from the client's own app);
  2. decide: the client's LLM sees only that shortlist and picks one, or says the message
     is not a navigation request at all.
"""
import json
import os
import logging
import re
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.models.catalog import CatalogEntity, CatalogLink

logger = logging.getLogger(__name__)

STATUS_RANK = {"approved": 2, "draft": 1}


# ------------------------------------------------------------------ import
def _text(v, limit: int = 2000) -> Optional[str]:
    """AI output is data, not a contract: coerce whatever shape came back into plain text."""
    if v is None or v == "":
        return None
    if isinstance(v, str):
        return v[:limit]
    if isinstance(v, dict):
        return "; ".join(f"{k}: {_text(x, limit)}" for k, x in v.items() if x not in (None, ""))[:limit]
    if isinstance(v, (list, tuple)):
        return "; ".join(t for t in (_text(x, limit) for x in v) if t)[:limit]
    return str(v)[:limit]


def menu_words(menu_path: Optional[str]) -> List[str]:
    """The label users click in the app's menu ("CRM > Lead Management" -> "Lead Management"), minus counters
    ("Job Card 2" -> "Job Card"). It's the strongest evidence of what users call a screen, so it must never be lost
    when the AI writes a nicer name."""
    if not menu_path:
        return []
    leaf = menu_path.split(">")[-1].strip()
    leaf = re.sub(r"\(create form\)", "", leaf, flags=re.I)
    if ":" in leaf:  # notification-style link "Pending Invoice: QT-1790078573 - Dharshini" -> "Pending Invoice"
        leaf = leaf.split(":", 1)[0]
    leaf = re.sub(r"\s+\d+$", "", leaf).strip()
    if not leaf or re.fullmatch(r"[\d\s]+", leaf) or len(leaf) > 40:
        return []
    return [leaf]


def _with_menu_words(synonyms: List[str], menu_path: Optional[str], name: str) -> List[str]:
    have = {w.lower() for w in synonyms} | {name.lower()}
    return list(synonyms) + [w for w in menu_words(menu_path) if w.lower() not in have]


def _join_url(base: str, rel: str) -> str:
    if not base:
        return "/" + rel.lstrip("/")
    return base.rstrip("/") + "/" + rel.lstrip("/")


async def import_catalog(session: AsyncSession, client_id: int, labeled: Dict[str, Any],
                         relations: Optional[Dict[str, Any]], app_base: str) -> Dict[str, int]:
    """Upsert screens and links. Rows an admin approved, rejected or edited are never overwritten."""
    stats = {"screens_added": 0, "screens_updated": 0, "screens_kept": 0, "links_added": 0, "links_updated": 0, "links_kept": 0}

    existing = {e.url: e for e in (await session.execute(select(CatalogEntity).where(CatalogEntity.client_id == client_id))).scalars()}
    for s in labeled.get("screens", []):
        url = _join_url(app_base, s["url"])
        fields = dict(
            name=(_text(s.get("name")) or _text(s.get("menu_path")) or s["url"])[:200],
            description=_text(s.get("description")),
            synonyms=_with_menu_words([w for w in (s.get("synonyms") or []) if isinstance(w, str)][:20],
                                      _text(s.get("menu_path")), _text(s.get("name")) or ""),
            menu_path=_text(s.get("menu_path")),
            kind=s.get("kind") or "transaction",
            actions=s.get("actions") or ["navigate"],
            primary_table=s.get("primary_table"),
            related_tables=(s.get("related_tables") or [])[:10],
            filters=(s.get("filters") or [])[:15],
            stage=_text(s.get("stage")),
            confidence=s.get("confidence") or "medium",
        )
        row = existing.get(url)
        if row is None:
            session.add(CatalogEntity(client_id=client_id, url=url, status="draft", source="trace", **fields))
            stats["screens_added"] += 1
        elif row.status == "draft" and row.source == "trace":
            for k, v in fields.items():
                setattr(row, k, v)
            row.updated_at = datetime.now(timezone.utc)
            session.add(row)
            stats["screens_updated"] += 1
        else:
            stats["screens_kept"] += 1

    if relations:
        links = {(l.child_table, l.column): l for l in (await session.execute(select(CatalogLink).where(CatalogLink.client_id == client_id))).scalars()}
        for l in relations.get("links", []):
            if not l.get("child") or not l.get("column"):
                continue
            fields = dict(parent_table=l.get("parent"), parent_key=l.get("parent_key"), display_column=l.get("display_column"),
                          choices=l.get("choices"), evidence=l.get("kind"), confidence=l.get("confidence") or "medium")
            row = links.get((l["child"], l["column"]))
            if row is None:
                session.add(CatalogLink(client_id=client_id, child_table=l["child"], column=l["column"], status="draft", **fields))
                stats["links_added"] += 1
            elif row.status == "draft":
                for k, v in fields.items():
                    setattr(row, k, v)
                session.add(row)
                stats["links_updated"] += 1
            else:
                stats["links_kept"] += 1

    await session.commit()
    return stats


# ------------------------------------------------------------------ resolve
_WORD = re.compile(r"[a-z0-9]+")


def _words(text: str) -> List[str]:
    return _WORD.findall((text or "").lower())


def _stem(w: str) -> str:
    for suf in ("ies", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def _same_root(a: str, b: str) -> bool:
    """Same word family: a long shared beginning ("quote"/"quotation", "invoic"/"invoicing")."""
    n = len(os.path.commonprefix([a, b]))
    return n >= 5 or (n >= 4 and n >= 0.8 * min(len(a), len(b)))


def _score(query: str, e: CatalogEntity) -> float:
    q = query.lower()
    qw = {_stem(w) for w in _words(q)}
    best = 0.0
    phrases = [e.name] + list(e.synonyms or [])
    for p in phrases:
        pl = p.lower().strip()
        if not pl:
            continue
        pw = {_stem(w) for w in _words(pl)}
        if re.search(rf"\b{re.escape(pl)}\b", q):
            best = max(best, 3.0 + len(pw) * 0.2)          # whole phrase present ("delivery challan")
        elif pw and pw <= qw:
            best = max(best, 2.5)                          # all its words present, any order
        elif pw & qw:
            best = max(best, 1.0 * len(pw & qw) / len(pw))  # partial overlap
        else:                                              # typos: "quoatation"
            for w in qw:
                for x in pw:
                    if len(w) >= 4 and len(x) >= 4 and SequenceMatcher(None, w, x).ratio() >= 0.85:
                        best = max(best, 0.8)       # typo: "quoatation"
                    elif _same_root(w, x):
                        best = max(best, 1.6 if len(pw) == 1 else 0.9)  # word form: "quotes" ~ "quotation"
    extra = {_stem(w) for w in _words(f"{e.menu_path} {e.description}")}
    best += 0.1 * len(qw & extra)
    best += 0.05 * STATUS_RANK.get(e.status, 0)
    if e.kind == "form":
        best -= 0.3  # prefer the list screen unless the user asks to create
    return best


async def shortlist(session: AsyncSession, client_id: int, query: str, k: int = 8) -> List[CatalogEntity]:
    rows = (await session.execute(select(CatalogEntity).where(
        CatalogEntity.client_id == client_id, CatalogEntity.status != "rejected"))).scalars().all()
    scored = sorted(((_score(query, e), e) for e in rows), key=lambda x: -x[0])
    return [e for s, e in scored[:k] if s > 0.5]


async def has_catalog(session: AsyncSession, client_id: int) -> bool:
    row = (await session.execute(select(CatalogEntity.id).where(CatalogEntity.client_id == client_id).limit(1))).first()
    return row is not None


_DECIDE_PROMPT = """You route messages in a business app's assistant: decide what the user wants and which screen it is about.
Pick only from the candidate screens given. Users use everyday words, abbreviations and typos;
match on meaning, not on exact words.

Return JSON: {"record_action": "create"|"update"|"delete"|null, "gives_record_details": true|false,
              "asks_question_about_data": true|false, "navigate": true|false, "explicit_open": true|false,
              "screen_id": <id or null>, "create": true|false}
- record_action: "create" to add a new record, "update" to change an existing one, "delete" to remove one,
  e.g. "create a customer named Ravi from Pune", "change Priya's salary to 30000", "delete vendor ABC".
  null otherwise. Opening an empty form ("open new order form") is navigation, not a record action.
- gives_record_details: the message contains values for a record (names, places, amounts, dates to save).
- asks_question_about_data: the message asks for numbers or for records matching conditions ("how many",
  "total", "which customer", "orders created by Ravi last week", "list ... where").
  A bare "show / open / go to <screen>" with no condition, person, number or time period is NOT a question but
  navigation, even when the screen's own name has words like "pending" or "completed" ("show pending DC",
  "show me the orders").
- navigate: true only if the user wants a screen opened, and record_action is null and both fields above are false.
- explicit_open: true if the user explicitly asks to go to / open / take them to / visit a page
  ("go to pending invoices", "open the ageing report"); false for "show ...", "list ...", questions.
- create: true only if they want the empty screen for adding a new record ("open new order form",
  "I want to add an employee"); false for "open quotes", "go to employees".
- screen_id: the candidate the message is about (for every kind of request), or null if none fits.
  If the message names a particular record (e.g. a person) without saying what kind it is, use the field being
  changed: "increase Meena's salary" -> the screen whose records have a salary (employees). Return null only when
  that still doesn't decide it ("change Meena's mobile": many kinds of records have a mobile); it will then be
  looked up in the data. Screens with kind "form" are add-new forms."""


async def client_llm(session: AsyncSession, client_id: int):
    """The client's configured chat model (plain, no tools bound)."""
    from app.services.llm_service import get_brain
    _bound, provider, raw = await get_brain(client_id=client_id, session=session)
    if raw is None:
        raise RuntimeError(f"no LLM available for client {client_id} (provider {provider})")
    return raw


async def _sibling(session: AsyncSession, client_id: int, e: CatalogEntity, want_form: bool) -> Optional[CatalogEntity]:
    """The list screen for a form, or the form for a list screen (same primary table)."""
    if not e.primary_table:
        return None
    rows = (await session.execute(select(CatalogEntity).where(
        CatalogEntity.client_id == client_id, CatalogEntity.primary_table == e.primary_table,
        CatalogEntity.status != "rejected"))).scalars().all()
    rows = [r for r in rows if (r.kind == "form") == want_form and r.id != e.id]
    if not want_form:
        rows = [r for r in rows if r.kind != "report"] or rows
    # The page ADDRESS first (quotation/quotationadd <-> quotation/quotationlist), then the name.
    # Several screens can share a table (a dashboard, stage lists), so the table alone isn't enough.
    e_ctl, e_toks = _url_parts(e.url)
    rows.sort(key=lambda r: (-(_url_parts(r.url)[0] == e_ctl), -len(_url_parts(r.url)[1] & e_toks),
                             -len(set(_words(r.name)) & set(_words(e.name)))))
    return rows[0] if rows else None


def _url_parts(url: str):
    parts = [x for x in re.split(r"[/?]", (url or "").lower()) if x and x != "index.php"]
    toks = set()
    for x in parts[1:]:
        for t in re.split(r"[_\-]", x):
            t = re.sub(r"(create|add|new|list|edit|save)$", "", t)
            if len(t) >= 3:
                toks.add(t.rstrip("s"))
    # skip the app base (e.g. "new-look", "public") so the controller is the first real segment
    while len(parts) > 1 and parts[0] in ("public",) or (len(parts) > 2 and "-" in parts[0]):
        parts = parts[1:]
    return (parts[0] if parts else ""), toks


async def route_message(session: AsyncSession, client_id: int, query: str, llm=None) -> Optional[Dict[str, Any]]:
    """One decision per message for catalog clients:
    {"action": navigate|create|update|delete|question|other, "entity": CatalogEntity|None, "candidates": [...]}.
    None if the catalog has nothing relevant or the model call failed (caller falls back to legacy)."""
    cands = await shortlist(session, client_id, query)
    if not cands:
        return None
    if llm is None:
        llm = await client_llm(session, client_id)
    from langchain_core.messages import HumanMessage, SystemMessage
    menu = [{"screen_id": e.id, "name": e.name, "menu": e.menu_path, "kind": e.kind,
             "also_called": (e.synonyms or [])[:8], "what": e.description} for e in cands]
    try:
        res = await llm.ainvoke([SystemMessage(content=_DECIDE_PROMPT),
                                 HumanMessage(content=json.dumps({"message": query, "candidates": menu}, ensure_ascii=False))])
        txt = res.content if isinstance(res.content, str) else json.dumps(res.content)
        m = re.search(r"\{.*\}", txt, re.S)
        decision = json.loads(m.group(0)) if m else {}
    except Exception as e:  # never block chat on the router
        logger.warning(f"[CATALOG] router LLM failed: {e}")
        return None
    by_id = {e.id: e for e in cands}
    sid = str(decision.get("screen_id") or "").strip()
    chosen = by_id.get(int(sid)) if sid.isdigit() else None
    names = [e.name for e in cands]

    # Rule: if the message contains a screen's exact name or one of its words ("qt slip"), and the model picked a
    # screen that doesn't, the user's own words win. Ties between several exact matches are left to the model.
    exact = [e for e in cands if _score(query, e) >= 3.0]
    if chosen is not None and exact and chosen not in exact and len({e.primary_table for e in exact}) == 1:
        chosen = max(exact, key=lambda e: _score(query, e))
    # The app's OWN label (its menu / link text, e.g. "Pending Invoice") beats words the AI wrote for another screen.
    ql = query.lower()
    by_app = [e for e in cands if any(re.search(rf"\b{re.escape(w.lower())}s?\b", ql) for w in menu_words(e.menu_path) + [e.name]
                                       if len(w) >= 4)]
    if chosen is not None and by_app and chosen not in by_app and len({e.primary_table for e in by_app}) == 1:
        chosen = max(by_app, key=lambda e: _score(query, e))

    rec = (decision.get("record_action") or "").lower()
    if rec == "create" and not decision.get("gives_record_details") and chosen is not None:
        # "I want to add a new employee" with no details: open the empty add form instead of a chat interview.
        form = chosen if chosen.kind == "form" else await _sibling(session, client_id, chosen, want_form=True)
        if form is not None:
            return {"action": "navigate", "entity": form, "candidates": names}
    if rec in ("create", "update", "delete"):
        if chosen is not None and chosen.kind == "form" and rec != "create":
            chosen = await _sibling(session, client_id, chosen, want_form=False) or chosen
        return {"action": rec, "entity": chosen, "candidates": names}
    if decision.get("asks_question_about_data"):
        return {"action": "question", "entity": chosen, "candidates": names}
    if decision.get("gives_record_details"):
        return {"action": "create", "entity": chosen, "candidates": names}
    if not decision.get("navigate") or chosen is None:
        return {"action": "other", "entity": None, "candidates": names}
    # Rule, not model judgment: an add-new form opens only when the user asked to add something.
    if decision.get("create") and chosen.kind != "form":
        chosen = await _sibling(session, client_id, chosen, want_form=True) or chosen
    elif not decision.get("create") and chosen.kind == "form":
        same_table = [e for e in cands if e.kind != "form" and e.primary_table == chosen.primary_table]
        chosen = (max(same_table, key=lambda e: _score(query, e)) if same_table
                  else await _sibling(session, client_id, chosen, want_form=False) or chosen)
    return {"action": "navigate", "entity": chosen, "candidates": names, "explicit": bool(decision.get("explicit_open"))}


async def resolve_navigation(session: AsyncSession, client_id: int, query: str, llm=None) -> Optional[Dict[str, Any]]:
    """{"entity": CatalogEntity, "candidates": [...]} when the message asks to open a screen, else None."""
    r = await route_message(session, client_id, query, llm=llm)
    return r if r and r["action"] == "navigate" else None


# ------------------------------------------------------------------ follow-ups and corrections
_FOLLOW_UP_PROMPT = """You help a business app's assistant understand a message in an ongoing chat.
You get the user's previous question, the assistant's answer, and the user's new message. Decide:
- is_follow_up: true if the new message only makes full sense together with the previous question: it corrects it
  ("no, I meant the ones where money is still due"), narrows it ("only for Erode", "just this month"), or asks the
  same thing about something else ("and for vendors?", "what about last month?"). False for a new, self-contained
  request ("open quotations", "how many customers do we have?") and for greetings or thanks.
  If "new_message_names_screen" is given, the new message names a screen of the app by itself, so it is a new
  request (false) unless the user is saying the previous answer was wrong ("no, I meant the invoice ageing").
- is_correction: true if the user says the previous answer was not what they meant ("no", "I meant", "not that",
  "that's wrong").
- question: if is_follow_up, ONE complete, self-contained question that combines both, keeping the user's own
  words for what they want; otherwise the new message unchanged.
Return JSON: {"is_follow_up": true|false, "is_correction": true|false, "question": "..."}"""

FOLLOW_UP_MAX_WORDS = 20  # longer messages are almost always self-contained; skip the extra AI step


async def resolve_follow_up(session: AsyncSession, client_id: int, text: str, history: List[Dict[str, str]],
                            llm=None) -> Optional[Dict[str, Any]]:
    """{"question", "is_follow_up", "is_correction", "prev_question", "prev_answer"} or None (not applicable)."""
    if not text or text.lstrip().startswith("{") or len(text.split()) > FOLLOW_UP_MAX_WORDS:
        return None
    prev_q, prev_a = None, None
    for i in range(len(history) - 1, -1, -1):
        m = history[i]
        if m.get("role") == "user" and (m.get("content") or "").strip() and m.get("content").strip() != text.strip():
            prev_q = m["content"].strip()
            later = [x for x in history[i + 1:] if x.get("role") in ("ai", "assistant")]
            prev_a = (later[0].get("content") or "")[:600] if later else ""
            break
    if not prev_q or prev_q.lstrip().startswith("{"):
        return None
    llm = llm or await client_llm(session, client_id)
    payload = {"previous_question": prev_q, "assistant_answer": prev_a, "new_message": text}
    if session is not None:
        # does the new message name a screen on its own? ("show me the follow ups" -> Follow-ups)
        short = await shortlist(session, client_id, text, k=1)
        if short and _score(text, short[0]) >= 2.5:  # all of a screen's words present ("follow ups" ~ "follow-ups")
            payload["new_message_names_screen"] = short[0].name
    from langchain_core.messages import HumanMessage, SystemMessage
    try:
        res = await llm.ainvoke([SystemMessage(content=_FOLLOW_UP_PROMPT), HumanMessage(content=json.dumps(payload, ensure_ascii=False))])
        txt = res.content if isinstance(res.content, str) else json.dumps(res.content)
        m = re.search(r"\{.*\}", txt, re.S)
        d = json.loads(m.group(0)) if m else {}
    except Exception as e:
        logger.warning(f"[CATALOG] follow-up check failed: {e}")
        return None
    q = (d.get("question") or "").strip()
    return {"is_follow_up": bool(d.get("is_follow_up")) and bool(q), "is_correction": bool(d.get("is_correction")),
            "question": q or text, "prev_question": prev_q, "prev_answer": prev_a}


async def log_correction(session: AsyncSession, client_id: int, session_id: str, fu: Dict[str, Any], text: str) -> None:
    """A typed "no, I meant ..." goes to the admin's Wrong answers list, like a thumbs-down with a note."""
    from app.models.catalog import AnswerFeedback
    session.add(AnswerFeedback(client_id=client_id, session_id=(session_id or "")[:100], question=fu["prev_question"][:4000],
                               answer=(fu.get("prev_answer") or "")[:8000], rating="down",
                               comment=f"(automatic) The user corrected it: \"{text[:1500]}\" -> answered as: \"{fu['question'][:400]}\""))
    await session.commit()
