"""Apply trace-mapper improvements to an already imported (and approved) catalog without re-importing.

- adds the app's own menu name ("Lead Management") to each screen's words
- updates each screen's table, related tables, conditions and stage from the latest catalog_labeled.json
  (e.g. Product Model: brand -> product_model), and prints every change
Rows an admin edited (source='manual') are never touched.

  python scripts/repair_catalog_from_trace.py <client_id> <app_base> <catalog_labeled.json>
"""
import asyncio
import json
import sys

from sqlmodel import select

from app.core.database import async_session, engine
from app.models.catalog import CatalogEntity
from app.services.catalog_service import _text, _with_menu_words


async def main(client_id: int, app_base: str, labeled_path: str):
    screens = {p["url"]: p for p in json.load(open(labeled_path, encoding="utf-8"))["screens"]}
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
            d = screens.get(rel)
            new_filters = (d.get("filters") or [])[:15] if d else None
            if d and d.get("primary_table") and d["primary_table"] == e.primary_table and new_filters != list(e.filters or []):
                print(f"  {e.name:<24} conditions: {e.filters} -> {new_filters}")
                e.filters, e.stage = new_filters, _text(d.get("stage"))
                tables_fixed += 1
            elif d and d.get("primary_table") and d["primary_table"] != e.primary_table:
                print(f"  {e.name:<24} {e.primary_table} -> {d['primary_table']}")
                e.primary_table = d["primary_table"]
                e.related_tables = (d.get("related_tables") or [])[:10]
                e.filters = (d.get("filters") or [])[:15]
                e.stage = _text(d.get("stage"))
                tables_fixed += 1
            s.add(e)
        await s.commit()
    print(f"client {client_id}: menu names added to {words_added} screens, {tables_fixed} screens corrected")
    await engine.dispose()  # let the process exit (aiosqlite keeps a thread otherwise)


asyncio.run(main(int(sys.argv[1]), sys.argv[2], sys.argv[3]))
