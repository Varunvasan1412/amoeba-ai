"""Entity catalog: import + navigation resolution, against the new-look trace output.

Runs on an in-memory SQLite database (only the catalog tables) and calls the real
configured OpenAI model for the decision step. Skips if the trace output or key is missing.

  venv/Scripts/python -m pytest tests/test_catalog.py -q
"""
import asyncio
import json
import os
from pathlib import Path

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import SQLModel, select

from app.models.catalog import CatalogEntity, CatalogLink, MeaningChoice, AnswerFeedback
from app.services import catalog_service
from app.services.llm_provider_factory import make_openai_chat

OUT = Path(__file__).resolve().parents[2] / "scripts" / "trace_mapper" / "out"
pytestmark = pytest.mark.skipif(not (OUT / "catalog_labeled.json").exists() or not os.getenv("OPENAI_API_KEY"),
                                reason="needs trace_mapper output and OPENAI_API_KEY")
BASE = "/new-look/public/"

# (what a user types, url the assistant must open; None = must NOT navigate)
CASES = [
    ("go to quotation page", "quotation/quotationlist"),
    ("open quotes", "quotation/quotationlist"),
    ("take me to the QT list", "quotation/quotationlist"),
    ("show pending DC", "sales/pending_delivery"),
    ("open delivery challan", "sales/pending_delivery"),
    ("go to cutting", "sales/cuttinglist"),
    ("open job cards", "sales/jobcardlist"),
    ("purchase orders page", "inventory/purchase_order"),
    ("open goods receipt note", "inventory/grn"),
    ("open staff list", "master/employee"),
    ("i want to add a new employee", "master/employeecreate"),
    ("open customer outstanding report", "report/outstanding"),
    ("go to day book", "report/daybook"),
    ("open quoatation", "quotation/quotationlist"),  # typo
    ("how many quotations were created last week?", None),
    ("create a customer named Ravi from Erode", None),
    ("what is the weather today", None),
]


async def make_db():
    """Fresh in-memory catalog DB loaded from the trace output (created inside the caller's event loop)."""
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(SQLModel.metadata.create_all, tables=[CatalogEntity.__table__, CatalogLink.__table__, MeaningChoice.__table__, AnswerFeedback.__table__])
    maker = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with maker() as s:
        labeled = json.loads((OUT / "catalog_labeled.json").read_text(encoding="utf-8"))
        relations = json.loads((OUT / "relations.json").read_text(encoding="utf-8"))
        stats = await catalog_service.import_catalog(s, 1, labeled, relations, BASE)
    return engine, maker, stats


def test_import():
    async def check():
        engine, maker, stats = await make_db()
        assert stats["screens_added"] > 50 and stats["links_added"] > 50
        async with maker() as s:
            q = (await s.execute(select(CatalogEntity).where(CatalogEntity.url == BASE + "quotation/quotationlist"))).scalars().one()
            assert q.primary_table == "enquiry_header"
            link = (await s.execute(select(CatalogLink).where(CatalogLink.child_table == "employee", CatalogLink.column == "city_id"))).scalars().one()
            assert link.parent_table == "city"
            # re-import must not overwrite an admin's edit
            q.name, q.source = "Quotes (edited)", "manual"
            s.add(q)
            await s.commit()
            labeled = json.loads((OUT / "catalog_labeled.json").read_text(encoding="utf-8"))
            await catalog_service.import_catalog(s, 1, labeled, None, BASE)
            await s.refresh(q)
            assert q.name == "Quotes (edited)"
        await engine.dispose()
    asyncio.run(check())


def test_navigation():
    llm = make_openai_chat(os.getenv("CATALOG_TEST_MODEL", "gpt-5.6-luna"), 0)

    async def run():
        engine, maker, _ = await make_db()
        results = []
        async with maker() as s:
            for text, want in CASES:
                res = await catalog_service.resolve_navigation(s, 1, text, llm=llm)
                got = res["entity"].url[len(BASE):] if res else None
                results.append((text, want, got))
        await engine.dispose()
        return results

    results = asyncio.run(run())
    for text, want, got in results:
        print(f"{'OK ' if want == got else 'BAD'} {text!r:50} want={want} got={got}")
    wrong = [(t, w, g) for t, w, g in results if w != g]
    assert not wrong, f"{len(wrong)} wrong: {wrong}"


# ---------------------------------------------------------------- record creation (needs the local new-look MySQL)
NEWLOOK_DB = os.getenv("CATALOG_TEST_DB", "mysql+aiomysql://root@127.0.0.1:3306/u161593822_upvc_master")


def test_create_values():
    from app.services import catalog_crud
    db = catalog_crud.ClientDB(NEWLOOK_DB)
    try:
        asyncio.run(db.fetch("SELECT 1"))
    except Exception:
        pytest.skip("new-look MySQL not reachable")

    async def fake_db(session, cid):
        return db
    catalog_crud.client_db = fake_db
    llm = make_openai_chat(os.getenv("CATALOG_TEST_MODEL", "gpt-5.6-luna"), 0)

    async def run():
        engine, maker, _ = await make_db()
        async with maker() as s:
            text = ("add employee Priya, Coimbatore, production manager, manufacturing department, "
                    "full-time employee, monthly salary 25000, female, mobile 9876543210")
            target = await catalog_crud.resolve_create_target(s, 1, text, llm=llm)
            assert target and target.primary_table == "employee"
            full = await catalog_crud.prepare_create(s, 1, "employee", "Employee", text, llm=llm)
            # unknown designation must be asked back, never guessed
            ravi = await catalog_crud.prepare_create(s, 1, "employee", "Employee",
                                                     "create employee Ravi, Erode, software engineer", llm=llm)
        await engine.dispose()
        return full, ravi

    full, ravi = asyncio.run(run())
    f = full["fields"]
    assert f["name"] == "Priya" and f["salary_type"] == "1" and not full["questions"]
    assert full["display"]["City"] == "Coimbatore" and full["display"]["Department"] == "Manufacturing"
    assert full["display"]["Designation"] == "Production manager"
    assert isinstance(f["city_id"], int) and isinstance(f["designation_id"], int)
    assert ravi["fields"]["name"] == "Ravi" and ravi["display"].get("City") == "Erode"
    assert any("software engineer" in q for q in ravi["questions"])


# ---------------------------------------------------------------- questions & reports (needs the local new-look MySQL)
# Expected answers were computed by hand with SQL on the new-look test database (2026-11-28).
REPORT_CASES = [
    ("how many quotations do we have?", 12),
    ("how many job cards are there", 2),
    ("what is the total invoice value?", 1226814),
    ("how much balance is pending to collect on invoices", 62082),
    ("how many customers do we have", 7),
    ("which customer has the most quotations?", "Dhanushka"),
    ("how many leads do we have?", 7),                  # page shows status NOT IN (won/lost/...): the NOT must survive
    ("which city has the most customers?", "Pallipalayam"),
    ("how many pending invoices are there?", 4),        # names the Invoice page ("Pending Invoice") -> what it lists
    ("how many job cards are in cutting?", 0),          # names two screens -> not forced onto Job Card
]


def _contains(rows, want):
    for r in rows or []:
        for v in r.values():
            if isinstance(want, str) and isinstance(v, str) and want.lower() in v.lower():
                return True
            if not isinstance(want, str):
                try:
                    if abs(float(v) - want) <= max(1, abs(want) * 0.001):
                        return True
                except (TypeError, ValueError):
                    pass
    return False


def test_reports():
    from app.services import catalog_crud, catalog_report
    db = catalog_crud.ClientDB(NEWLOOK_DB)
    try:
        asyncio.run(db.fetch("SELECT 1"))
    except Exception:
        pytest.skip("new-look MySQL not reachable")

    async def fake_db(session, cid):
        return db
    catalog_report.client_db = fake_db
    llm = make_openai_chat(os.getenv("CATALOG_TEST_MODEL", "gpt-5.6-luna"), 0)

    async def run():
        engine, maker, _ = await make_db()
        out = []
        async with maker() as s:
            for q, want in REPORT_CASES:
                rep = await catalog_report.answer(s, 1, q, llm=llm)
                out.append((q, want, rep))
            listing = await catalog_report.answer(s, 1, "list all quotations with customer name", llm=llm)
        await engine.dispose()
        return out, listing

    out, listing = asyncio.run(run())
    wrong = []
    for q, want, rep in out:
        ok = bool(rep and _contains(rep.get("rows"), want))
        print(f"{'OK ' if ok else 'BAD'} {q!r:55} want={want} got={(rep or {}).get('rows')}  sql={(rep or {}).get('sql')}")
        if not ok:
            wrong.append(q)
    assert listing and listing["rows"] and len(listing["rows"]) == 12, (listing or {}).get("sql")
    assert any("customer" in k.lower() for k in listing["rows"][0]), listing["rows"][0]
    assert not wrong, wrong


# ---------------------------------------------------------------- update & delete (needs the local new-look MySQL)
def test_update_delete():
    from app.services import catalog_crud
    db = catalog_crud.ClientDB(NEWLOOK_DB)
    try:
        asyncio.run(db.fetch("SELECT 1"))
    except Exception:
        pytest.skip("new-look MySQL not reachable")

    async def fake_db(session, cid):
        return db
    catalog_crud.client_db = fake_db
    llm = make_openai_chat(os.getenv("CATALOG_TEST_MODEL", "gpt-5.6-luna"), 0)

    async def run():
        engine, maker, _ = await make_db()
        async with maker() as s:
            text = "change Mohanapriya's salary to 30000 monthly and move her to Coimbatore"
            emp = await catalog_crud.find_records(s, 1, "employee", "Employee", text, llm=llm)
            rec = await catalog_crud.load_record(s, 1, "employee", emp[0]["id"])
            up = await catalog_crud.prepare_update(s, 1, "employee", "Employee", rec, text, llm=llm)
            by_mobile = await catalog_crud.find_records(s, 1, "customer", "Customer", "change the city of the customer with mobile 9342701117 to Erode", llm=llm)
            several = await catalog_crud.find_records(s, 1, "customer", "Customer", "change Dhan's city to Chennai", llm=llm)
            vendor = await catalog_crud.find_records(s, 1, "vendor", "Vendor", "delete the vendor Ramakrishnan", action="delete", llm=llm)
            none = await catalog_crud.find_records(s, 1, "customer", "Customer", "remove customer Arjun", action="delete", llm=llm)
        await engine.dispose()
        return emp, up, by_mobile, several, vendor, none

    emp, up, by_mobile, several, vendor, none = asyncio.run(run())
    assert len(emp) == 1 and emp[0]["id"] == 1
    assert float(up["fields"]["salary"]) == 30000 and str(up["fields"]["salary_type"]) == "1"
    assert up["display"]["City"] == {"old": "Pallipalayam", "new": "Coimbatore"} and not up["questions"]
    assert [r["id"] for r in by_mobile] == [5]                 # found by mobile number, not by name
    assert sorted(r["id"] for r in several) == [2, 5]          # "Dhan" -> Dhanushka and Dhanasri: user must pick
    assert [r["id"] for r in vendor] == [1]
    assert none == []                                          # no such customer: say so, never guess


# ---------------------------------------------------------------- one router for every message (catalog clients)
ROUTER_CASES = [
    ("go to quotation page", "navigate", "enquiry_header"),
    ("create a customer named Ravi from Erode", "create", "customer"),
    ("add employee Priya, Coimbatore, production manager", "create", "employee"),
    ("change Dharshini's mobile number to 9000011111", "update", None),   # type not named: found in data below
    ("increase Mohanapriya's salary by 5000", "update", "employee"),
    ("delete the vendor Ramakrishnan", "delete", "vendor"),
    ("how many quotations do we have?", "question", None),
    ("which customer has the most quotations?", "question", None),
    ("total invoice value this month", "question", None),
    ("hi there", "other", None),
    ("what can you do?", "other", None),
]


def test_router():
    llm = make_openai_chat(os.getenv("CATALOG_TEST_MODEL", "gpt-5.6-luna"), 0)

    async def run():
        engine, maker, _ = await make_db()
        out = []
        async with maker() as s:
            for text, want_action, want_table in ROUTER_CASES:
                r = await catalog_service.route_message(s, 1, text, llm=llm)
                action = r["action"] if r else "other"          # no shortlist at all = nothing to do with the app
                table = r["entity"].primary_table if r and r.get("entity") else None
                out.append((text, want_action, want_table, action, table))
        await engine.dispose()
        return out

    from app.services import catalog_crud
    db = catalog_crud.ClientDB(NEWLOOK_DB)

    async def fake_db(session, cid):
        return db
    catalog_crud.client_db = fake_db

    async def lookup():
        engine, maker, _ = await make_db()
        async with maker() as s:
            r = await catalog_crud.which_tables_have(s, 1, "change Dharshini's mobile number to 9000011111", llm=llm)
        await engine.dispose()
        return r
    found = asyncio.run(lookup())
    print("which_tables_have:", found["search"], [h["table"] for h in found["hits"]])
    assert "customer" in [h["table"] for h in found["hits"]], found   # in new-look she is also a CRM lead -> Amoeba asks which

    wrong = []
    for text, wa, wt, a, t in asyncio.run(run()):
        ok = a == wa and (wt is None or t == wt)
        print(f"{'OK ' if ok else 'BAD'} {text!r:55} want={wa}/{wt} got={a}/{t}")
        if not ok:
            wrong.append(text)
    assert not wrong, wrong


# ---------------------------------------------------------------- follow-ups and corrections
FOLLOW_UP_CASES = [
    # (previous question, new message, is follow-up?, is correction?, words that must appear in the rewrite)
    ("how many pending invoices?", "no, I meant the ones where money is still due", True, True, ["invoice"]),
    ("how many quotations do we have?", "and last month?", True, False, ["quotation", "last month"]),
    ("list all customers from Erode", "what about Coimbatore?", True, False, ["customer", "coimbatore"]),
    ("how many quotations do we have?", "open lead management", False, False, []),
    ("how many quotations do we have?", "thanks", False, False, []),
]


def test_follow_ups():
    llm = make_openai_chat(os.getenv("CATALOG_TEST_MODEL", "gpt-5.6-luna"), 0)

    async def run():
        out = []
        for prev, new, *_ in FOLLOW_UP_CASES:
            hist = [{"role": "user", "content": prev}, {"role": "ai", "content": "(answer)"}]
            out.append(await catalog_service.resolve_follow_up(None, 1, new, hist, llm=llm))
        return out

    wrong = []
    for (prev, new, want_fu, want_corr, words), r in zip(FOLLOW_UP_CASES, asyncio.run(run())):
        ok = r is not None and r["is_follow_up"] == want_fu and (not want_fu or (r["is_correction"] == want_corr
             and all(w in r["question"].lower() for w in words)))
        print(f"{'OK ' if ok else 'BAD'} {new!r:50} -> {r}")
        if not ok:
            wrong.append(new)
    assert not wrong, wrong
