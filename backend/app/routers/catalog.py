"""Admin API for the entity catalog: import what the trace mapper produced, review, approve."""
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession
from sqlmodel import select

from app.core.auth_deps import get_current_active_admin
from app.core.database import get_session
from app.models.catalog import CatalogEntity, CatalogLink
from app.models.client_config import ClientConfig
from app.services import catalog_service

router = APIRouter(prefix="/catalog", tags=["Entity Catalog"])


async def _client(session: AsyncSession, client_id: int) -> ClientConfig:
    client = await session.get(ClientConfig, client_id)
    if not client:
        raise HTTPException(status_code=404, detail="Client not found")
    return client


class ImportBody(BaseModel):
    labeled: Dict[str, Any]                 # contents of out/catalog_labeled.json
    relations: Optional[Dict[str, Any]] = None  # contents of out/relations.json
    app_base: str                           # path or URL the app's pages live under, e.g. "/new-look/public/"


@router.post("/import")
async def import_catalog(body: ImportBody, client_id: int = Query(...),
                         session: AsyncSession = Depends(get_session), admin=Depends(get_current_active_admin)):
    await _client(session, client_id)
    if not body.labeled.get("screens"):
        raise HTTPException(status_code=400, detail="labeled.screens is empty: pass the contents of catalog_labeled.json")
    return await catalog_service.import_catalog(session, client_id, body.labeled, body.relations, body.app_base)


@router.get("/entities")
async def list_entities(client_id: int = Query(...), status: Optional[str] = None,
                        session: AsyncSession = Depends(get_session), admin=Depends(get_current_active_admin)):
    stmt = select(CatalogEntity).where(CatalogEntity.client_id == client_id)
    if status:
        stmt = stmt.where(CatalogEntity.status == status)
    return (await session.execute(stmt.order_by(CatalogEntity.menu_path))).scalars().all()


class EntityPatch(BaseModel):
    name: Optional[str] = None
    synonyms: Optional[List[str]] = None
    description: Optional[str] = None
    primary_table: Optional[str] = None
    status: Optional[str] = None  # draft | approved | rejected


@router.patch("/entities/{entity_id}")
async def update_entity(entity_id: int, patch: EntityPatch, session: AsyncSession = Depends(get_session),
                        admin=Depends(get_current_active_admin)):
    row = await session.get(CatalogEntity, entity_id)
    if not row:
        raise HTTPException(status_code=404, detail="Entity not found")
    if patch.status and patch.status not in ("draft", "approved", "rejected"):
        raise HTTPException(status_code=400, detail="status must be draft, approved or rejected")
    for k, v in patch.model_dump(exclude_none=True).items():
        setattr(row, k, v)
    if patch.model_dump(exclude_none=True, exclude={"status"}):
        row.source = "manual"  # edited by a person: re-imports must not overwrite it
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


@router.post("/entities/approve-high-confidence")
async def approve_high_confidence(client_id: int = Query(...), session: AsyncSession = Depends(get_session),
                                  admin=Depends(get_current_active_admin)):
    """One click: approve every draft screen whose table mapping the trace was sure about."""
    rows = (await session.execute(select(CatalogEntity).where(
        CatalogEntity.client_id == client_id, CatalogEntity.status == "draft", CatalogEntity.confidence == "high"))).scalars().all()
    for r in rows:
        r.status = "approved"
        session.add(r)
    await session.commit()
    return {"approved": len(rows)}


@router.get("/links")
async def list_links(client_id: int = Query(...), table: Optional[str] = None, confidence: Optional[str] = None,
                     session: AsyncSession = Depends(get_session), admin=Depends(get_current_active_admin)):
    stmt = select(CatalogLink).where(CatalogLink.client_id == client_id)
    if table:
        stmt = stmt.where(CatalogLink.child_table == table)
    if confidence:
        stmt = stmt.where(CatalogLink.confidence == confidence)
    return (await session.execute(stmt.order_by(CatalogLink.child_table, CatalogLink.column))).scalars().all()


class LinkPatch(BaseModel):
    parent_table: Optional[str] = None
    display_column: Optional[str] = None
    status: Optional[str] = None  # draft | approved | rejected


@router.patch("/links/{link_id}")
async def update_link(link_id: int, patch: LinkPatch, session: AsyncSession = Depends(get_session),
                      admin=Depends(get_current_active_admin)):
    row = await session.get(CatalogLink, link_id)
    if not row:
        raise HTTPException(status_code=404, detail="Link not found")
    if patch.status and patch.status not in ("draft", "approved", "rejected"):
        raise HTTPException(status_code=400, detail="status must be draft, approved or rejected")
    changes = patch.model_dump(exclude_none=True)
    for k, v in changes.items():
        setattr(row, k, v)
    if set(changes) - {"status"}:
        row.evidence = "edited by admin"
        row.confidence = "high"
        row.status = changes.get("status", "approved")
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return row


@router.get("/resolve")
async def resolve(q: str, client_id: int = Query(...), session: AsyncSession = Depends(get_session),
                  admin=Depends(get_current_active_admin)):
    """Debug: what would the assistant open for this message?"""
    res = await catalog_service.resolve_navigation(session, client_id, q)
    short = await catalog_service.shortlist(session, client_id, q)
    return {"query": q, "shortlist": [e.name for e in short],
            "opens": ({"name": res["entity"].name, "url": res["entity"].url} if res else None)}


# ---------------------------------------------------------------- answer feedback (thumbs up/down from the chat)
from app.models.catalog import AnswerFeedback  # noqa: E402

feedback_router = APIRouter(tags=["Answer Feedback"])


class FeedbackBody(BaseModel):
    session_id: Optional[str] = None
    question: str
    answer: str
    actions: Optional[list] = None
    rating: str = "down"
    comment: Optional[str] = None


@feedback_router.post("/feedback")
async def give_feedback(body: FeedbackBody, api_key: str = Query(...), session: AsyncSession = Depends(get_session)):
    """Called by the chat widget (authenticated by the client's widget key, like the chat itself)."""
    client = (await session.execute(select(ClientConfig).where(ClientConfig.api_key == api_key))).scalars().first()
    if not client:
        raise HTTPException(status_code=403, detail="Invalid API key")
    if body.rating not in ("up", "down"):
        raise HTTPException(status_code=400, detail="rating must be up or down")
    row = AnswerFeedback(client_id=client.id, session_id=(body.session_id or "")[:100], question=body.question[:4000],
                         answer=body.answer[:8000], actions=(body.actions or [])[:10], rating=body.rating,
                         comment=(body.comment or "").strip()[:2000] or None)
    session.add(row)
    await session.commit()
    return {"ok": True}


@router.get("/feedback")
async def list_feedback(client_id: int = Query(...), rating: Optional[str] = "down", status: Optional[str] = None,
                        session: AsyncSession = Depends(get_session), admin=Depends(get_current_active_admin)):
    stmt = select(AnswerFeedback).where(AnswerFeedback.client_id == client_id)
    if rating:
        stmt = stmt.where(AnswerFeedback.rating == rating)
    if status:
        stmt = stmt.where(AnswerFeedback.status == status)
    return (await session.execute(stmt.order_by(AnswerFeedback.id.desc()).limit(500))).scalars().all()


class FeedbackPatch(BaseModel):
    status: str  # new | reviewed


@router.patch("/feedback/{feedback_id}")
async def update_feedback(feedback_id: int, patch: FeedbackPatch, session: AsyncSession = Depends(get_session),
                          admin=Depends(get_current_active_admin)):
    row = await session.get(AnswerFeedback, feedback_id)
    if not row:
        raise HTTPException(status_code=404, detail="Feedback not found")
    if patch.status not in ("new", "reviewed"):
        raise HTTPException(status_code=400, detail="status must be new or reviewed")
    row.status = patch.status
    session.add(row)
    await session.commit()
    return row


# ---------------------------------------------------------------- learned meanings ("Did you mean" clicks)
from app.models.catalog import MeaningChoice  # noqa: E402


@router.get("/meanings")
async def list_meanings(client_id: int = Query(...), session: AsyncSession = Depends(get_session),
                        admin=Depends(get_current_active_admin)):
    """Per phrase: how often users picked each screen, and the default it has learned (if any)."""
    from app.services.catalog_report import learned_meaning, LEARN_AFTER
    rows = (await session.execute(select(MeaningChoice).where(MeaningChoice.client_id == client_id)
                                  .order_by(MeaningChoice.id.desc()))).scalars().all()
    names = {e.id: e.name for e in (await session.execute(select(CatalogEntity).where(CatalogEntity.client_id == client_id))).scalars()}
    out = {}
    for r in rows:
        p = out.setdefault(r.phrase, {"phrase": r.phrase, "picks": {}, "last_pick": r.created_at})
        p["picks"][names.get(r.entity_id, f"#{r.entity_id}")] = p["picks"].get(names.get(r.entity_id, f"#{r.entity_id}"), 0) + 1
    for p in out.values():
        d = await learned_meaning(session, client_id, p["phrase"])
        p["learned_default"] = names.get(d) if d else None
        p["learn_after"] = LEARN_AFTER
    return list(out.values())


@router.delete("/meanings")
async def forget_meaning(client_id: int = Query(...), phrase: str = Query(...), session: AsyncSession = Depends(get_session),
                         admin=Depends(get_current_active_admin)):
    """Forget what users chose for a phrase: Amoeba goes back to its own best guess and asks again."""
    rows = (await session.execute(select(MeaningChoice).where(
        MeaningChoice.client_id == client_id, MeaningChoice.phrase == phrase))).scalars().all()
    for r in rows:
        await session.delete(r)
    await session.commit()
    return {"forgotten": len(rows)}
