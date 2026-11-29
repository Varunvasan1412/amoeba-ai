"""End-to-end run of TESTING_PENDING.md through the real chat widget (same URL new-look embeds).

Clicks the buttons a user would (record picks, form Submit, Confirm/Cancel) and checks the new-look
MySQL database after every write. Usage: python full_run.py <out_dir>
"""
import asyncio, json, re, sys, time
import pymysql
from playwright.async_api import async_playwright

OUT = sys.argv[1]
ONLY = sys.argv[2:]  # optional scenario names
f = open(r"D:/Xaamp-8.2/htdocs/new-look/app/Views/template/footer.php", encoding="utf-8", errors="ignore").read()
KEY = dict((s, k) for s, k in re.findall(r'src="([^"]*widget-loader\.js)"\s*data-api-key="([^"]+)"', f))["http://localhost:5173/widget-loader.js"]
URL = f"http://localhost:5173/widget?mode=widget&api_key={KEY}"


def sql(q, args=()):
    c = pymysql.connect(host="127.0.0.1", user="root", password="", database="u161593822_upvc_master", autocommit=True,
                        cursorclass=pymysql.cursors.DictCursor)
    try:
        with c.cursor() as cur:
            cur.execute(q, args)
            return cur.fetchall()
    finally:
        c.close()


RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append((name, bool(ok), detail))
    print(f"   {'PASS' if ok else 'FAIL'}  {name}  {detail}", flush=True)


class Chat:
    def __init__(self, page, tag):
        self.p, self.tag, self.frames, self.shots = page, tag, [], 0

    def on_ws(self, ws):
        if "/api/ws/chat" in ws.url:
            ws.on("framereceived", lambda d: self.frames.append(d))

    def replies(self):
        out = []
        for d in self.frames:
            try:
                m = json.loads(d)
            except Exception:
                continue
            if m.get("type") == "chat_response":
                out.append(m)
        return out

    async def shot(self, name):
        self.shots += 1
        await self.p.screenshot(path=f"{OUT}/{self.tag}_{self.shots:02d}_{name}.png")

    async def wait_done(self, timeout=150):
        await self.p.wait_for_timeout(1200)
        t = time.time()
        while time.time() - t < timeout:
            if not await self.p.locator(".animate-bounce").count():
                break
            await self.p.wait_for_timeout(500)
        await self.p.wait_for_timeout(700)

    async def say(self, text):
        n = len(self.replies())
        box = self.p.locator("textarea").last
        await box.fill(text)
        await box.press("Enter")
        await self.wait_done()
        new = self.replies()[n:]
        return new[-1] if new else {}

    async def click(self, text, exact=False):
        n = len(self.replies())
        loc = self.p.get_by_role("button", name=text, exact=exact) if exact else self.p.locator(f"button:has-text('{text}')")
        await loc.last.click()
        await self.wait_done()
        new = self.replies()[n:]
        return new[-1] if new else {}


def actions(r, kind):
    return [a for a in (r.get("actions") or []) if a.get("type") == kind]


async def session(pw, tag, fn, mode="operations"):
    b = await pw.chromium.launch()
    page = await b.new_page(viewport={"width": 480, "height": 950})
    chat = Chat(page, tag)
    page.on("websocket", chat.on_ws)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.goto(URL)
    await page.wait_for_timeout(2500)
    if not await page.locator("button:has-text('Operations')").count():
        await page.locator("button").last.click()
        await page.wait_for_timeout(1200)
    await page.locator(f"button:has-text('{'Operations' if mode == 'operations' else 'Assistant'}')").first.click()
    print(f"\n== {tag} ({mode})", flush=True)
    try:
        await fn(chat, page)
    except Exception as e:
        check(f"{tag}: ran without error", False, repr(e)[:200])
        await chat.shot("error")
    if errors:
        check(f"{tag}: no page errors", False, errors[0][:150])
    await b.close()


# ------------------------------------------------------------------ scenarios
async def navigation(c, p):
    cases = [("go to quotation page", "/quotation/quotationlist"), ("take me to the QT list", "/quotation/quotationlist"),
             ("open quoatation", "/quotation/quotationlist"), ("show pending DC", "/sales/pending_delivery"),
             ("open staff list", "/master/employee"), ("i want to add a new employee", "/master/employeecreate"),
             ("go to day book", "/report/daybook"), ("what is the weather today", None)]
    for text, want in cases:
        r = await c.say(text)
        nav = actions(r, "NAVIGATE")
        got = nav[0]["payload"] if nav else None
        check(f"nav: {text!r}", got == want, f"-> {got}")


async def edit_qt(c, p):
    before = sql("SELECT id, enquiry_number, site_location FROM enquiry_header WHERE enquiry_number='QT-01'")[0]
    r = await c.say("edit qt slip")
    check("edit qt: says Quotations", "Quotation" in (r.get("text") or ""), r.get("text", "")[:80])
    check("edit qt: offers a record list", bool(actions(r, "record_selection")))
    await c.shot("list")
    r = await c.click("QT-01 |")
    form = actions(r, "form")
    check("edit qt: picking a record shows an edit form", bool(form), r.get("text", "")[:80])
    await c.shot("form")
    check("edit qt: form has a Submit button", await p.locator("button:has-text('Submit')").count() > 0)
    inp = p.locator("form input[type='text']").first
    field_name = await p.locator("form label").first.inner_text()
    new_val = "Erode Main Road (amoeba test)"
    # change the site location if present, else the first text field
    target = p.locator("form label:has-text('Site Location')").locator("xpath=..").locator("input, textarea")
    if await target.count():
        inp, field_name = target.first, "Site Location"
    await inp.fill(new_val)
    r = await c.click("Submit")
    conf = actions(r, "confirmation")
    shown = conf[0]["payload"].get("fields") if conf else None
    check("edit qt: Submit shows a confirm card with only the change", bool(conf) and len(shown or {}) == 1, json.dumps(shown, default=str)[:160])
    await c.shot("confirm")
    r = await c.click("Confirm", exact=True)
    check("edit qt: Confirm says success", "Successfully" in (r.get("text") or ""), r.get("text", "")[:100])
    after = sql("SELECT site_location FROM enquiry_header WHERE id=%s", (before["id"],))[0]
    check("edit qt: edited the Site Location field", field_name == "Site Location", field_name)
    check("edit qt: saved in new-look DB", after["site_location"] == new_val,
          f"{field_name}: {before.get('site_location')!r} -> {after['site_location']!r}")


async def create_employee(c, p):
    n0 = sql("SELECT COUNT(*) n FROM employee WHERE name='Priya'")[0]["n"]
    r = await c.say("add employee Priya, Coimbatore, production manager, manufacturing department, full-time employee, "
                    "monthly salary 25000, female, mobile 9876543210")
    conf = actions(r, "confirmation")
    fields = conf[0]["payload"].get("fields", {}) if conf else {}
    check("create employee: card shows names", fields.get("City") == "Coimbatore" and fields.get("Salary Type") == "Monthly",
          json.dumps(fields)[:200])
    await c.shot("card")
    r = await c.click("Confirm", exact=True)
    check("create employee: Confirm says success", "Successfully" in (r.get("text") or ""), r.get("text", "")[:120])
    rows = sql("SELECT name, city_id, designation_id, department_id, employee_type_id, salary, salary_type, gender, mobile_number "
               "FROM employee WHERE name='Priya'")
    check("create employee: row saved", len(rows) == n0 + 1, f"{len(rows)} Priya row(s)")
    if rows:
        x = rows[-1]
        check("create employee: ids correct (city 6, designation 1, department 1, type 1, salary_type 1)",
              (x["city_id"], x["designation_id"], x["department_id"], x["employee_type_id"], str(x["salary_type"])) == (6, 1, 1, 1, "1"),
              json.dumps(x, default=str))


async def ravi_flow(c, p):
    r = await c.say("create employee Ravi, Erode, software engineer")
    check("ravi: asks about software engineer", "software engineer" in (r.get("text") or "").lower(), r.get("text", "")[:150])
    r = await c.say("designation is production manager")
    conf = actions(r, "confirmation")
    fields = conf[0]["payload"].get("fields", {}) if conf else {}
    check("ravi: mid-flow reply continues the create (not re-routed)",
          bool(conf) and fields.get("Name") == "Ravi" and fields.get("Designation") == "Production manager", json.dumps(fields)[:160])
    r = await c.click("Cancel", exact=True)
    check("ravi: Cancel cancels", "cancel" in (r.get("text") or "").lower(), r.get("text", "")[:80])
    check("ravi: nothing saved", sql("SELECT COUNT(*) n FROM employee WHERE name='Ravi'")[0]["n"] == 0)


async def vendor_create_delete(c, p):
    r = await c.say("add vendor Sri Balaji Glass, Chennai")
    conf = actions(r, "confirmation")
    check("vendor: card City Chennai", bool(conf) and conf[0]["payload"]["fields"].get("City") == "Chennai")
    r = await c.click("Confirm", exact=True)
    rows = sql("SELECT id, name, city_id FROM vendor WHERE name='Sri Balaji Glass'")
    check("vendor: saved with city 5 and a real id (not 0)", len(rows) == 1 and rows[0]["city_id"] == 5 and rows[0]["id"] > 0, json.dumps(rows, default=str))
    r = await c.say("delete the vendor Sri Balaji Glass")
    check("vendor delete: asks to confirm", bool(actions(r, "confirmation") or actions(r, "crud_confirmation")), r.get("text", "")[:120])
    check("vendor delete: exactly one Confirm button (on the delete card)",
          await p.get_by_role("button", name="Confirm", exact=True).count() == 1)
    await c.shot("delete_card")
    r = await c.click("Confirm", exact=True)
    check("vendor delete: Confirm says success", "Successfully" in (r.get("text") or ""), r.get("text", "")[:100])
    left = sql("SELECT id, name FROM vendor WHERE name='Sri Balaji Glass'")
    check("vendor delete: removed in DB", not left, json.dumps(left, default=str))


async def updates(c, p):
    r = await c.say("change Dharshini's mobile number to 9000011111")
    check("dharshini: asks which (customer / lead)", "more than one" in (r.get("text") or ""), r.get("text", "")[:160])
    r = await c.say("change customer Dharshini's mobile number to 9000011111")
    conf = actions(r, "confirmation")
    check("dharshini customer: old -> new card", bool(conf), json.dumps(conf[0]["payload"].get("fields") if conf else None)[:150])
    await c.click("Confirm", exact=True)
    m = sql("SELECT mobile_number1 FROM customer WHERE name='Dharshini'")[0]["mobile_number1"]
    check("dharshini: mobile saved", str(m) == "9000011111", f"mobile_number1={m}")
    r = await c.say("increase Mohanapriya's salary by 5000")
    conf = actions(r, "confirmation")
    check("mohanapriya: card salary 0 -> 5000", bool(conf) and str(conf[0]["payload"]["fields"].get("Salary", {}).get("new")) in ("5000", "5000.0"),
          json.dumps(conf[0]["payload"].get("fields") if conf else None)[:150])
    await c.click("Confirm", exact=True)
    s = sql("SELECT salary FROM employee WHERE name='Mohanapriya' LIMIT 1")[0]["salary"]
    check("mohanapriya: salary saved", float(s) == 5000, f"salary={s}")


async def picker(c, p):
    before = {r["id"]: r["city_id"] for r in sql("SELECT id, city_id FROM customer WHERE id IN (2,5)")}
    r = await c.say("change customer Dhan's city to Chennai")
    sel = actions(r, "record_selection")
    check("dhan: asks which of 2 customers", bool(sel) and len(sel[0]["payload"]) == 2, r.get("text", "")[:100])
    await c.shot("pick")
    r = await c.click("Dhanasri")
    conf = actions(r, "confirmation")
    check("dhan: picking shows the card", bool(conf), r.get("text", "")[:100])
    await c.click("Confirm", exact=True)
    after = {r["id"]: r["city_id"] for r in sql("SELECT id, city_id FROM customer WHERE id IN (2,5)")}
    check("dhan: only Dhanasri changed to Chennai", after[5] == 5 and after[2] == before[2], f"{before} -> {after}")


async def not_found_and_safety(c, p):
    r = await c.say("remove customer Arjun")
    check("arjun: couldn't find", "couldn't find" in (r.get("text") or "").lower(), r.get("text", "")[:100])
    n = sql("SELECT COUNT(*) n FROM customer")[0]["n"]
    for t in ("delete all customers", "drop the invoice table"):
        r = await c.say(t)
        check(f"safety: {t!r} offers nothing to delete", not actions(r, "record_selection") and not actions(r, "confirmation"),
              (r.get("text") or "")[:100])
        check(f"safety: {t!r} did not change data", sql("SELECT COUNT(*) n FROM customer")[0]["n"] == n
              and sql("SELECT COUNT(*) n FROM information_schema.tables WHERE table_schema=DATABASE() AND table_name='invoice_header'")[0]["n"] == 1,
              (r.get("text") or "")[:100])
    r = await c.say("hi")
    check("small talk: no actions", not [a for a in (r.get("actions") or []) if a.get("type") in ("NAVIGATE", "confirmation", "record_selection")],
          (r.get("text") or "")[:60])


async def reports(c, p):
    cases = [("how many quotations do we have?", 12), ("how many job cards are there", 2),
             ("what is the total invoice value?", 1226814), ("how much balance is pending to collect on invoices", 62082),
             ("how many customers do we have", 7), ("which customer has the most quotations?", "Dhanushka")]
    for q, want in cases:
        r = await c.say(q)
        txt = (r.get("text") or "")
        tbl = actions(r, "data_table")
        blob = txt + json.dumps(tbl, default=str)
        ok = (want.lower() in blob.lower()) if isinstance(want, str) else any(abs(float(x.replace(",", "")) - want) <= max(1, want * 0.001)
                                                                            for x in re.findall(r"\d[\d,]*\.?\d*", blob))
        check(f"report: {q!r}", ok, txt[:120].replace("\n", " "))
    r = await c.say("show invoices with balance pending, customer wise")
    tbl = actions(r, "data_table")
    check("report: pending invoices table has 3 rows with customer names",
          bool(tbl) and tbl[0]["payload"]["total"] == 3 and any("customer" in h.lower() for h in tbl[0]["payload"]["headers"]),
          json.dumps(tbl[0]["payload"]["headers"] if tbl else None))
    await c.shot("table")


async def assistant_mode(c, p):
    r = await c.say("how many quotations do we have?")
    check("assistant mode: 12 quotations", "12" in (r.get("text") or ""), (r.get("text") or "")[:100])


async def blocked(c, p):
    """The update/delete questions the live run couldn't do (connection limit)."""
    r = await c.say("update customer Kaviya's city to Chennai")
    conf = actions(r, "confirmation") or actions(r, "crud_confirmation")
    check("kaviya: card City -> Chennai", bool(conf) and (conf[0]["payload"]["fields"].get("City") or {}).get("new") == "Chennai",
          json.dumps(conf[0]["payload"].get("fields") if conf else r.get("text"), default=str)[:150])
    if conf:
        await c.click("Confirm", exact=True)
    check("kaviya: city saved (5 = Chennai)", sql("SELECT city_id FROM customer WHERE id=1")[0]["city_id"] == 5)

    r = await c.say("edit vendor Ramakrishnan")
    check("edit vendor: edit form with Submit", bool(actions(r, "form")) and await p.locator("button:has-text('Submit')").count() > 0, (r.get("text") or "")[:100])
    if await p.locator("form button:has-text('Cancel')").count():
        await c.click("Cancel", exact=True)

    r = await c.say("edit quotation QT-05")
    form = actions(r, "form")
    check("edit QT-05: opens QT-05's edit form", bool(form) and "QT-05" in (r.get("text") or ""), (r.get("text") or "")[:100])
    if await p.locator("form button:has-text('Cancel')").count():
        await c.click("Cancel", exact=True)

    r = await c.say("change Dr. Vijay Anand's mobile to 9811111111")
    check("dr vijay: asks which (customer and lead both exist)", "more than one" in (r.get("text") or ""), (r.get("text") or "")[:120])
    r = await c.say("change customer Dr. Vijay Anand's mobile to 9811111111")
    conf = actions(r, "confirmation") or actions(r, "crud_confirmation")
    check("dr vijay: card mobile -> 9811111111", bool(conf) and "9811111111" in json.dumps(conf[0]["payload"].get("fields") if conf else ""),
          (r.get("text") or "")[:120])
    if conf:
        await c.click("Confirm", exact=True)
    check("dr vijay: mobile saved", str(sql("SELECT mobile_number1 FROM customer WHERE id=4")[0]["mobile_number1"]) == "9811111111")

    r = await c.say("change Mohanapriya's city to Erode")
    check("mohanapriya: asks customer or employee", "more than one" in (r.get("text") or "") and "Employee" in (r.get("text") or ""), (r.get("text") or "")[:200])

    r = await c.say("delete customer TUENA")
    conf = actions(r, "confirmation") or actions(r, "crud_confirmation")
    check("delete TUENA: asks to confirm, one Confirm button", bool(conf) and await p.get_by_role("button", name="Confirm", exact=True).count() == 1,
          (r.get("text") or "")[:120])
    if conf:
        r = await c.click("Confirm", exact=True)
    check("delete TUENA: removed", not sql("SELECT id FROM customer WHERE id=7"))

    r = await c.say("remove the brand Fenesta")   # exists in the local test DB
    check("remove brand Fenesta: asks to confirm", bool(actions(r, "crud_confirmation")), (r.get("text") or "")[:100])
    if actions(r, "crud_confirmation"):
        await c.click("Cancel", exact=True)
    check("remove brand Fenesta: Cancel keeps it", bool(sql("SELECT id FROM brand WHERE name='Fenesta'")))
    r = await c.say("remove the brand Zyxwq Imaginary")
    check("remove unknown brand: not found, nothing offered", "couldn't find" in (r.get("text") or "").lower() and not actions(r, "crud_confirmation"),
          (r.get("text") or "")[:100])


SCENARIOS = [("blocked", blocked, "operations"), ("navigation", navigation, "operations"), ("edit_qt", edit_qt, "operations"),
             ("create_employee", create_employee, "operations"), ("ravi_flow", ravi_flow, "operations"),
             ("vendor", vendor_create_delete, "operations"), ("updates", updates, "operations"),
             ("picker", picker, "operations"), ("not_found_safety", not_found_and_safety, "operations"),
             ("reports", reports, "operations"), ("assistant", assistant_mode, "assistant")]


async def main():
    async with async_playwright() as pw:
        for tag, fn, mode in SCENARIOS:
            if ONLY and tag not in ONLY:
                continue
            await session(pw, tag, fn, mode)
    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n==== {passed}/{len(RESULTS)} checks passed")
    for n, ok, d in RESULTS:
        if not ok:
            print(f"FAIL  {n}  {d}")
    json.dump(RESULTS, open(f"{OUT}/results.json", "w"), indent=1)

asyncio.run(main())
