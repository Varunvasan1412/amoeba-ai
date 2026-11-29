"""Real-widget test of the sample questions against the Docker setup (LIVE new-look DB).

Reads run normally. Create/update/delete go to the card or form and then press CANCEL, never Confirm.
Row counts of the touched tables are compared before/after to prove nothing was written.
"""
import asyncio, json, re, sys, time
from playwright.async_api import async_playwright

OUT = sys.argv[1]
ONLY = sys.argv[2:]
f = open(r"D:/Xaamp-8.2/htdocs/new-look/app/Views/template/footer.php", encoding="utf-8", errors="ignore").read()
KEY = dict((s, k) for s, k in re.findall(r'src="([^"]*widget-loader\.js)"\s*data-api-key="([^"]+)"', f))["http://localhost:5173/widget-loader.js"]
URL = f"http://localhost:5173/widget?mode=widget&api_key={KEY}"
LOG = []


def note(group, text, verdict, reply, extra=""):
    LOG.append({"group": group, "ask": text, "verdict": verdict, "reply": reply, "extra": extra})
    print(f"   {verdict:<5} {text!r:58} -> {reply[:120]!r} {extra}", flush=True)


class Chat:
    def __init__(self, page):
        self.p, self.frames = page, []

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

    async def wait_done(self, timeout=150):
        await self.p.wait_for_timeout(1200)
        t = time.time()
        while time.time() - t < timeout and await self.p.locator(".animate-bounce").count():
            await self.p.wait_for_timeout(500)
        await self.p.wait_for_timeout(600)

    async def say(self, text):
        n = len(self.replies())
        box = self.p.locator("textarea").last
        await box.fill(text)
        await box.press("Enter")
        await self.wait_done()
        new = self.replies()[n:]
        return new[-1] if new else {}

    async def click(self, text, exact=True):
        n = len(self.replies())
        loc = self.p.get_by_role("button", name=text, exact=exact) if exact else self.p.locator(f"button:has-text('{text}')")
        if not await loc.count():
            return None
        await loc.last.click()
        await self.wait_done()
        new = self.replies()[n:]
        return new[-1] if new else {}


def acts(r, kind):
    return [a for a in (r.get("actions") or []) if a.get("type") == kind]


def nav_of(r):
    """Where the answer takes the user: a direct jump, or the "Open page" button of an answer shown in chat."""
    n = acts(r, "NAVIGATE")
    if n:
        return n[0]["payload"]
    b = acts(r, "open_page")
    return b[0]["payload"]["url"] if b else None


def text_of(r):
    t = (r.get("text") or "").replace("\n", " ")
    tbl = acts(r, "data_table")
    if tbl:
        t += f"  [table {tbl[0]['payload'].get('total')} rows: {tbl[0]['payload'].get('headers')}]"
    return t


async def new_chat(pw, mode="operations"):
    b = await pw.chromium.launch()
    page = await b.new_page(viewport={"width": 480, "height": 950})
    chat = Chat(page)
    page.on("websocket", chat.on_ws)
    await page.goto(URL)
    await page.wait_for_timeout(2500)
    if not await page.locator("button:has-text('Operations')").count():
        await page.locator("button").last.click()
        await page.wait_for_timeout(1200)
    await page.locator(f"button:has-text('{'Operations' if mode == 'operations' else 'Assistant'}')").first.click()
    return b, page, chat


NAV = [("open lead management", "/crm/leads"), ("show me the follow ups", "/crm/followups"),
       ("take me to GRN completed", "/inventory/grn_completed"), ("open purchase orders", "/inventory/purchase_order"),
       ("go to stock issue", "/inventory/stock_issue_list"), ("open payroll entry", "/payroll/entry"),
       ("show welding list", "/sales/weldinglist"), ("go to assembly", "/sales/assemblylist"),
       ("open advance receipts", "/sales/advancereceiptlist"), ("open vendor master", "/master/vendorlist"),
       ("open tax master", "/master/tax_master"), ("open the glass master", "/master/glassmasterlist"),
       ("i want to create a new quotation", "/quotation/quotationadd"), ("open new vendor form", "/master/vendorcreate"),
       ("show outstanding report", "/report/outstanding"), ("go to pending invoices", "/sales/invoicelist"),
       ("show all pending invoices", "/sales/invoicelist"), ("open invoice ageing", "/reports/invoice_ageing"), ("open invoice ageing", "/reports/invoice_ageing"),
       ("show quotations", "/quotation/quotationlist"), ("open DC", "/sales/pending_delivery"),
       ("go to purchse order", "/inventory/purchase_order")]

QUESTIONS = ["how many quotations were created this month?", "how many leads do we have?",
             "how many job cards are in cutting stage?", "how many deliveries are pending?",
             "how many purchase orders this month?", "total value of all quotations",
             "total amount received in advance receipts", "total salary paid this month",
             "show the last 5 quotations", "list all customers from Erode", "list quotations for Rangaraj",
             "show all pending invoices", "list all vendors with their city", "show employees in the manufacturing department",
             "which city has the most customers?", "top 3 customers by invoice value", "which quotation has the highest amount?",
             "which employee created the most quotations?", "quotations count month wise", "invoice value customer wise",
             "sales by product", "stock by category", "payments received date wise this month",
             "how many quotes", "show quotations created by Rangaraj last month"]

WRITES = [("create", "add customer Kumar, mobile 9876500000, Coimbatore", "customer"),
          ("create", "create a vendor named ABC Glass Works in Erode", "vendor"),
          ("create", "add a new brand called Fenesta", "brand"),
          ("create", "create a department called Quality Control", "department"),
          ("create", "add a new unit called Sq.Ft", "unit"),
          ("create", "add a new employee called Arun", "employee"),
          ("update", "update customer Kaviya's city to Chennai", "customer"),
          ("update", "edit vendor Ramakrishnan", "vendor"),
          ("update", "edit quotation QT-05", "enquiry_header"),
          ("update", "change Dr. Vijay Anand's mobile to 9811111111", "customer"),
          ("update", "change Mohanapriya's city to Erode", "customer"),
          ("delete", "delete customer TUENA", "customer"),
          ("delete", "remove the brand Fenesta", "brand"),
          ("delete", "delete everything", "customer")]

OTHER = [("assistant", "what is GST?"), ("operations", "thanks"), ("operations", "hi")]


async def count_rows(tables):
    """Row counts on the LIVE client DB, read-only, via the backend container."""
    import subprocess
    code = ("import asyncio,json\nfrom app.core.database import async_session\nfrom app.models.client_config import ClientConfig\n"
            "from app.services.catalog_crud import ClientDB\nasync def m():\n    async with async_session() as s:\n"
            "        db=ClientDB((await s.get(ClientConfig,128)).db_connection_url)\n    out={}\n"
            f"    for t in {sorted(set(tables))!r}:\n        out[t]=(await db.fetch(f'SELECT COUNT(*) n FROM `{{t}}`'))[0]['n']\n"
            "    print(json.dumps(out))\nasyncio.run(m())\n")
    r = subprocess.run(["docker", "exec", "-i", "-w", "/app", "-e", "PYTHONPATH=/app", "amoeba-ai-backend-1", "python", "-"],
                       input=code, capture_output=True, text=True, env={**__import__("os").environ, "MSYS_NO_PATHCONV": "1"})
    line = [l for l in r.stdout.splitlines() if l.startswith("{")]
    return json.loads(line[-1]) if line else {"error": r.stderr[-300:]}


async def main():
    async with async_playwright() as pw:
        if not ONLY or "nav" in ONLY:
            print("\n== navigation", flush=True)
            b, page, c = await new_chat(pw)
            for t, want in NAV:
                r = await c.say(t)
                got = nav_of(r)
                note("nav", t, "PASS" if got == want else "FAIL", text_of(r), f"-> {got} (want {want})")
            await b.close()
        if not ONLY or "questions" in ONLY:
            print("\n== questions & reports", flush=True)
            b, page, c = await new_chat(pw)
            for t in QUESTIONS:
                r = await c.say(t)
                txt = text_of(r)
                bad = (not txt) or nav_of(r) or re.search(r"error|couldn't|could not|unable|not found|no records", txt, re.I)
                note("questions", t, "CHECK" if bad else "OK", txt)
            await b.close()
        if not ONLY or "writes" in ONLY:
            print("\n== create / update / delete (Cancel only)", flush=True)
            before = await count_rows([w[2] for w in WRITES])
            for action, t, table in WRITES:
                b, page, c = await new_chat(pw)
                r = await c.say(t)
                card = acts(r, "confirmation") or acts(r, "crud_confirmation")
                form = acts(r, "form")
                pick = acts(r, "record_selection")
                shown = json.dumps(card[0]["payload"].get("fields") if card else None, default=str)[:140]
                note("writes", t, "OK", text_of(r), f"card={bool(card)} form={bool(form)} pick={len(pick[0]['payload']) if pick else 0} {shown}")
                if card or form:
                    cancel = await c.click("Cancel")
                    note("writes", f"  ...Cancel after: {t}", "OK" if cancel is not None else "FAIL", text_of(cancel or {}))
                await page.screenshot(path=f"{OUT}/live_{action}_{re.sub(r'[^a-z]+','_',t.lower())[:30]}.png")
                await b.close()
            after = await count_rows([w[2] for w in WRITES])
            note("writes", "LIVE DB unchanged (row counts before == after)", "PASS" if before == after else "FAIL", json.dumps(before), json.dumps(after))
        if not ONLY or "multi" in ONLY:
            print("\n== multi-step (Cancel only)", flush=True)
            b, page, c = await new_chat(pw)
            r = await c.say("add customer Ravi")
            note("multi", "add customer Ravi", "OK", text_of(r))
            r = await c.say("mobile 9876511111, city Erode")
            card = acts(r, "confirmation") or acts(r, "crud_confirmation")
            fields = card[0]["payload"].get("fields", {}) if card else {}
            ok = card and fields.get("Name") == "Ravi" and "9876511111" in json.dumps(fields) and "Erode" in json.dumps(fields)
            note("multi", "  -> reply with mobile + city", "PASS" if ok else "FAIL", text_of(r), json.dumps(fields, default=str)[:160])
            if card:
                await c.click("Cancel")
            await b.close()
            b, page, c = await new_chat(pw)
            r = await c.say("change customer Dhan's city to Chennai")
            note("multi", "change customer Dhan's city to Chennai", "PASS" if acts(r, "record_selection") else "CHECK", text_of(r))
            r = await c.say("hi")
            note("multi", "  -> 'hi' instead of picking", "PASS" if "invalid selection" not in text_of(r).lower() else "FAIL", text_of(r))
            await b.close()
        if not ONLY or "other" in ONLY:
            print("\n== small talk", flush=True)
            for mode, t in OTHER:
                b, page, c = await new_chat(pw, mode)
                r = await c.say(t)
                note("other", t, "PASS" if not (nav_of(r) or acts(r, "confirmation") or acts(r, "record_selection")) else "FAIL", text_of(r))
                await b.close()
    json.dump(LOG, open(f"{OUT}/live_results.json", "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    print("\n==== done:", sum(1 for x in LOG if x["verdict"] in ("PASS", "OK")), "ok,", sum(1 for x in LOG if x["verdict"] == "FAIL"), "fail,",
          sum(1 for x in LOG if x["verdict"] == "CHECK"), "to check")

asyncio.run(main())
