"""Apply trace-mapper fixes to an already imported (and approved) catalog without re-importing.

- adds the app's own menu name ("Lead Management") to each screen's words
- corrects the table of add-forms from the latest catalog_draft.json (crm/lead_create -> crm_leads)
Rows an admin edited (source='manual') are not touched.

  python scripts/repair_catalog_from_trace.py <client_id> <app_base> <catalog_draft.json>
"""
import asyncio, json, sys
from sqlmodel import select

from app.core.database import async_session, engine
from app.models.catalog import CatalogEntity
from app.services.catalog_service import _with_menu_words


async def main(client_id: int, app_base: str, draft_path: str):
    draft = {p["url"]: p for p in json.load(open(draft_path, encoding="utf-8"))["pages"]}
    base = "/" + app_base.strip("/") + "/" if app_base.strip("/") else "/"
    words_added = tables_fixed = 0
    async with async_session() as s:
        rows = (await s.execute(select(CatalogEntity).where(CatalogEntity.client_id == client_id))).scalars().all()
        for e in rows:
            if e.source == "manual":
                continue
            new_syn = _with_menu_words(list(e.synonyms or []), e.menu_path, e.name)
            if new_syn != list(e.synonyms or []):
                e.synonyms = new_syn
                words_added += 1
            rel = e.url[len(base):] if e.url.startswith(base) else e.url.lstrip("/")
            d = draft.get(rel)
            if e.kind == "form" and d and d.get("primary_table") and d["primary_table"] != e.primary_table:
                print(f"  form {e.name:<20} {e.primary_table} -> {d['primary_table']}")
                e.primary_table = d["primary_table"]
                tables_fixed += 1
            s.add(e)
        await s.commit()
    print(f"client {client_id}: menu names added to {words_added} screens, {tables_fixed} form tables fixed")
    await engine.dispose()  # let the process exit (aiosqlite keeps a thread otherwise)


asyncio.run(main(int(sys.argv[1]), sys.argv[2], sys.argv[3]))
