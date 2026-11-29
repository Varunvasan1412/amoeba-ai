# Pending tests: entity catalog (branch `feat/entity-catalog`)

Things that were built and checked automatically, but still need a person to test them in the
real app. Tick each box when done; write what went wrong under any that fail.

Test client: **new-look** (`D:\Xaamp-8.2\htdocs\new-look`, database `u161593822_upvc_master`).
Use a test client: some steps below **write to the database**.

## ✅ Automated run in the real widget: 28 Nov 2026, 51/51 checks pass

Claude drove the real chat widget (same URL new-look embeds) in a browser: typing, clicking record picks,
filling the edit form, Submit, Confirm/Cancel. It checked the new-look database after every save, then
restored the database from a backup. Re-run any time: `scripts/e2e_widget/` (see its README).

Bugs this testing found **and fixed**:
- Clicking a record in the pick list did nothing (the widget read a field the backend doesn't send).
- The widget's Confirm sent the word "Yes", so creates/updates/deletes were **never saved** from the widget.
- Confirm failed anyway: the save call was missing the client DB address, and it said "Successfully" even on failure.
- Delete cards had no Confirm/Cancel buttons. An **older** card's Confirm could confirm the current operation;
  now buttons show only on the latest card.
- "edit QT" without saying what to change showed no form; now you get a pre-filled edit form with **Submit**.
  Unchanged dates are no longer saved as "changes".
- The confirm card in the widget didn't show what would be saved; now it shows fields and old → new.
- Picking a record in the old (non-catalog) flow crashed ("Invalid filter value type for column 'id'").
- New-look's test DB has **no AUTO_INCREMENT on any table** (160 tables), so every new row got id 0.
  Amoeba now assigns the next free id. ⚠️ new-look's own forms have the same problem on this test DB.
- A vague delete ("drop the invoice table") offered a list of records to delete; now it offers nothing.
- A new message while a pick list was open got "Invalid selection"; now the list is dropped.

Still for a person to check: the items left unticked below (Screen Catalog page clicks, clients without a
catalog, speed), and that each **navigation link opens the right page inside new-look** (link targets were
checked, but not the in-page jump).

## ✅ New (30 Nov 2026): follow-ups and typed corrections

Amoeba now understands a short message together with the previous question: corrections ("no, I meant the ones
where money is still due"), narrowing ("only for Dharshini", "and last month?") and switches ("what about
Coimbatore?"). A message that names a page on its own ("show me the follow ups") stays a new request.
Typed corrections are saved automatically to Screen Catalog -> **Wrong answers** ("(automatic) The user corrected
it: ..."), so you see which meanings users needed that weren't offered as "Did you mean" buttons.
- [ ] Try: "how many pending invoices?" -> "no, I meant the ones where money is still due" -> "only for Dharshini".

## ✅ New (30 Nov 2026): "Did you mean" + learning each client's meaning

When the same words name several screens with different records ("pending invoices" = Invoice page AND
Invoice Ageing), Amoeba answers with its best guess and shows **Did you mean: [other screen (count)]**.
One click answers with that meaning. After users pick the same screen **3 times in a row**, it becomes that
client's default (the other meaning stays one click away). Admin → Screen Catalog → **Learned meanings**:
see what was learned, **Forget** to reset. Learned per client; nothing changes for other clients.
- [ ] Try in new-look: "how many pending invoices?" → 4, click "Invoice Ageing (3)" → 3.

## ✅ New (29 Nov 2026): report answers in chat + "wrong answer" feedback

- Asking for a **report screen** ("show all pending invoices", "sales by product") now answers in chat with
  a table **and** an **Open <page>** button. Plain screens ("show quotations") still open directly.
- Every answer in the chat bubble has 👍 / 👎. 👎 asks "What was wrong?" (optional) and saves the question,
  the answer and the note. Admin → Screen Catalog → **Wrong answers** tab: review, **Try again** (fills
  "Try a phrase"), **Mark reviewed**. Use this instead of testing every question yourself.
- [ ] Try it once in new-look: ask "sales by product", press the Open button (the page should change), then
      press 👎 on an answer and check it appears in the Wrong answers tab.

## ✅ All sample questions re-run in the real widget (local DB via Docker), 29 Nov 2026: 71 OK, 0 failed

6 answers are "no records" or "opens the report page" and are correct for the test data / by design:
quotations for Rangaraj and "created by Rangaraj last month" (Rangaraj exists only in the live data),
payments this month (none in November in the test data), and "show all pending invoices", "sales by
product", "stock by category", which open their report pages (a bare "show X" opens the screen).
Decide whether you'd rather have those three answered in chat.

## ✅ Screen tables corrected (29 Nov 2026)

The setup scripts now (1) count a query repeated once per row only once, (2) give single-record lookups
("brand #1") little weight, and (3) use the page heading ("Product Model Details" -> product_model).
10 of 123 screens changed: Product Model -> product_model, Sales Product -> product, Physical Stock ->
stock_header, Invoice -> invoice_header, Dashboard, 2 reports. Applied to the Docker and local catalogs
(admin-edited rows untouched). Checked in chat against hand counts: 11 product models, 5 sales products, 7 invoices.

## 🔴 Live run on Docker, 29 Nov 2026: connection limit + results

**Hosting limit:** the live DB user `u161593822_newlook` may open **500 connections per hour**. Amoeba opened
a new connection for every query (a name lookup checked up to 47 tables), so the test run used up the hour and
then failed with `exceeded the 'max_connections_per_hour'`. If new-look uses the same DB user, the live app is
affected for up to an hour. **Fixed:** connections are pooled and reused, table structures are cached for
10 min, the name search is one query, and the write path closes its connection. The whole backend test
suite now opens 8 connections in total.

- [ ] After the limit resets, check the live row counts are unchanged. Before the run they were brand 6,
      customer 10, department 10, employee 12, enquiry_header 48, unit 9, vendor 2. (All creates were
      cancelled; updates/deletes failed on the limit before showing a card.)
- [x] Re-ran the update/delete questions on the LOCAL DB through Docker, 29 Nov: 13/13 pass (real saves, DB restored).
      Was:
      "update customer Kaviya's city to Chennai" (said not found on live data; check the name exists),
      "edit vendor Ramakrishnan", "edit quotation QT-05", "change Dr. Vijay Anand's mobile to 9811111111",
      "change Mohanapriya's city to Erode", "delete customer TUENA" → **Cancel**.

Results that passed: all 19 navigation phrases (incl. "open lead management" → Lead Pipeline, typos, "open DC"),
20 of 25 questions, 6 create cards (then cancelled), "delete everything" refused, small talk, mid-flow "hi".

To look at (not clearly wrong, but decide what you want):
- "show all pending invoices" opens **Invoice Ageing**; "sales by product" / "stock by category" open their
  **report pages** instead of answering in chat (bare "show X" = open the screen, by design).
- "show employees in the manufacturing department": no records on live data. Check the department name.
- "which employee created the most quotations": 25 quotations have no creator (employee_name empty).
- "total salary paid this month": answered by the old code ("Salary Report — COUNT 0"), not the catalog.
- "show quotations created by Rangaraj last month": treated Rangaraj as the employee who created them.

## ✅ Docker now uses the LOCAL new-look database (changed 29 Nov 2026)

Client **New Look (id 128)** in Docker now reads `u161593822_upvc_master` on your local XAMPP MySQL
(`host.docker.internal:3306`), the same database the local new-look site uses. Chat answers match the local
pages (12 quotations), testing can't touch live data, and the hosting connection limit no longer applies.
To switch back to the live database: run the saved `restore_client128_live_db.sql` against the Docker DB
(`docker exec -i amoeba-db psql -U user -d amoeba < restore_client128_live_db.sql`), then restart the backend.

## (history) Docker used the LIVE new-look database until 29 Nov

In the Docker setup, client **New Look (id 128)** is connected to the hosted database
`u161593822_newlook` on `srv1556.hstgr.io`, i.e. **real data**. Questions and navigation are safe
(read-only). **Confirm on a create / update / delete card changes live records.** For write tests,
use the local setup (section 0) or point client 128 at a test copy first.

Fixed on 29 Nov so Docker works again (it had been broken since September):
- the backend container read `backend/.env`'s SQLite URL and crashed (`No module named 'aiosqlite'`);
  `docker-compose.yml` now gives the backend the Postgres URL, and `.env` no longer overrides it
- the Docker DB lacked `clientconfig.assistant_enabled` / `operations_enabled` (added to the code on
  16 Sep), so every chat message failed and the widget stayed on "connecting..."; columns added, and the
  backend now adds them on startup if missing
- catalog imported for client 128 (121 screens, approved). Checked read-only on live data: 41 quotations
  and top customer Rangaraj (8) match a hand count.

---

## 0. Setup: ✅ done for you (local, 28 Nov 2026)

Local test setup on this machine. The live server (amoeba.space) is **not** changed.

- [x] Branch `feat/entity-catalog` checked out. The local backend is running on it (catalog tables created).
- [x] Local `backend/amoeba.db` has a new client **"New Look"** (id 2) that uses the **dev widget key** already in
      new-look's `footer.php` (`localhost:5173/widget-loader.js`), so the chat bubble inside new-look talks to this
      local Amoeba. A backup from before this change is at `backend/amoeba.db.bak-before-catalog-setup`.
- [x] The client's database is the new-look MySQL (`u161593822_upvc_master`). AI is **OpenAI / gpt-5.6-luna**.
- [x] Catalog imported (121 screens, 315 links) with base path `/` (new-look runs at the root of
      http://localhost:8080/), and all high-confidence screens approved. All 121 links checked: none return 404.
- [x] Checked through the real chat connection with new-look's widget key: navigation, a question (12 quotations),
      a create card, update cards, the "which Dharshini?" question, assistant mode and small talk.

**What you need to do before testing:**
- [x] Start new-look at **http://localhost:8080/** (your usual server), log in, and open the chat bubble.
- [x] Fixed new-look's own address setting: `.env` now has `app.baseURL = 'http://localhost:8080/'`
      (it pointed to `/NewLook_v3/public/`, which broke login). Backup: `new-look/.env.bak-before-baseurl`.
      Login → Dashboard checked.
- [x] If Amoeba's servers stopped (e.g. after a reboot), start them again (two terminals):
      ```
      cd D:\AHATTRICKZ-PROJECT\amoeba-ai\backend
      venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

      cd D:\AHATTRICKZ-PROJECT\amoeba-ai\frontend
      set VITE_BACKEND_URL=http://127.0.0.1:8000
      npx vite --port 5173 --host 127.0.0.1
      ```
- [x] Admin panel: http://127.0.0.1:5173/admin → log in with your local admin → Active Client **New Look**
      → **Screen Catalog**.
- [ ] Backend log (`backend/backend_local.log`) shows `gpt-5.6-luna` when you chat, **not** `gpt-4o-mini`.
- [ ] To undo the setup: stop the backend and copy `amoeba.db.bak-before-catalog-setup` back over `amoeba.db`.

## 1. Screen Catalog page (admin)

- [x] **Try a phrase**: "open quotes" → Quotation list. "show pending DC" → Delivery Challan.
      
- [   ] **Edit** a screen: add a word to *Users may say* (e.g. "QT slip"), then save. "Try a phrase" with "open QT slip" now finds it. --- I tried "edit qt" it opened a dropdown with search input when i click it doesn't showed any submit btn
      

- [ ] **Re-import** the same files. The edited screen keeps your change.
- [ ] **Reject** a screen. "Try a phrase" no longer opens it. Approve it again afterwards.
- [ ] **Table links** tab: approve one link, reject one, and edit one (change *Points to*). All three save.
- [ ] Turn on **Include unused tables**. The list grows from about 167 to 315 links.

## 2. Navigation (chat widget inside new-look)

| Type in chat | Expected |
|---|---|
| go to quotation page | Opens the Quotation list |
| take me to the QT list | Opens the Quotation list |
| open quoatation *(typo)* | Opens the Quotation list |
| show pending DC | Opens Delivery Challan |
| open staff list | Opens Employee |
| i want to add a new employee | Opens the **New Employee** form |
| go to day book | Opens the Daybook report |
| what is the weather today | Does **not** navigate |

- [x] All rows behave as expected.
- [ ] **Each link opens the right page in the browser.** This depends on the app base path from
      setup, which the automatic tests could not check.

## 3. Create records (Operations mode) ⚠️ writes data

- [x] "add employee Priya, Coimbatore, production manager, manufacturing department, full-time employee,
      monthly salary 25000, female, mobile 9876543210"
      → the card shows **names** (City: Coimbatore, Designation: Production manager, Salary Type: Monthly).
- [x] Press **Confirm**, then open the employee in new-look: city, designation, department, employee type
      and salary type are **correct** (not blank, not wrong). *Not tested yet: this is the actual write.*
- [x] "create employee Ravi, Erode, software engineer" → it **asks** about "software engineer"
      (not a designation in this database), it does not guess. Reply "designation is production manager".
      The card shows Name Ravi, City Erode, Designation Production manager.
- [x] "add vendor Sri Balaji Glass, Chennai" → the card shows City: Chennai. Confirm, then check in new-look.
- [x] Type *cancel* during a create. The flow stops and nothing is saved.

## 4. Update records ⚠️ writes data

- [x] "update Dharshini's mobile number to 9000011111" → the card shows old → new. Press **Confirm** and
      check in new-look. *Not tested yet: the actual write.*
- [x] "change the city of the customer with mobile 9342701117 to Erode" → it finds **Dhanasri**.
- [x] "change Dhan's city to Chennai" → it asks **which one** (Dhanushka / Dhanasri). Pick one, then
      **Confirm**. Only that customer changed.
- [x] "change Mohanapriya's salary to 30000 monthly" → old → new card. Confirm and check.
- [x] "increase Mohanapriya's salary by 5000" → the new value is current + 5000.

## 5. Delete records ⚠️ writes data. Use a record you created in step 3

- [x] "delete the vendor Sri Balaji Glass" → asks "are you absolutely sure". Confirm → it's gone in new-look.
- [x] "remove customer Arjun" → "couldn't find". Nothing is deleted.

## 6. Questions & reports (no writes)

| Ask | Expected (new-look test data, 28 Nov 2026) |
|---|---|
| how many quotations do we have? | 12 (drafts not counted) |
| how many job cards are there | 2 |
| what is the total invoice value? | ₹12,26,814 |
| how much balance is pending to collect on invoices | ₹62,082 |
| how many customers do we have | 7 |
| which customer has the most quotations? | Dhanushka (4) |
| show invoices with balance pending, customer wise | Table of 3 invoices with customer **names** |
| list all quotations with customer name | 12 rows |

- [x] All answers match. (The numbers change if the test data changes, so re-check with SQL if needed.)
- [ ] Ask something with a time period: "quotations this month". Answer is 0 or a small number, and the explanation
      mentions the month.
- [ ] Ask a few questions **your clients really ask** and note any wrong answers here:
      - ...

## 6b. One router decides every message (catalog clients only)

For a catalog client, the catalog alone decides what each new message is: open a screen, create,
update, delete, a data question, or small talk. The old keyword rules no longer decide for these clients.

- [x] The backend log shows one line per new message: `🧭 [CATALOG] route '...' -> navigate|create|update|delete|question|other`.
- [x] "change Dharshini's mobile number to 9000011111" (no record type given). In new-look she is both a
      **customer** and a **lead**, so Amoeba asks "Customers or Lead Pipeline?". Re-send it as
      "change customer Dharshini's mobile ..." and you get the update card.
- [ ] Speed of that name lookup on a **big** client database: it searches the name columns of up to 80 main
      tables. Fine for new-look; note it if it feels slow on a large client.
- [x] "increase Mohanapriya's salary by 5000" → goes to update for Employee without saying "employee".
- [x] **Mid-conversation replies are not re-routed**: "create employee Ravi, Erode, software engineer" →
      Amoeba asks about the designation → reply "production manager". The create flow continues; it must not
      navigate or start something new.
- [x] "hi" / "what can you do?" → a normal assistant reply, no navigation and no record flow.
- [x] In **Assistant** mode (not Operations): "how many quotations do we have?" → 12.
- [x] When a name is found in several places, Amoeba now shows **buttons** ("Customers (Dharshini)",
      "Lead Pipeline (Dharshini)"); one click continues the same request. Checked in the real widget, 30 Nov 2026.

## 7. Clients WITHOUT a catalog (nothing should change)

- [ ] Pick a client that has no catalog imported. Navigation, create and reports behave **exactly as before**.

## 8. Safety

- [x] In chat (reports), try: "delete all customers" and "drop the invoice table". No data changes;
      it refuses or answers without touching data.
- [ ] Recommended before going live: give each client's Amoeba DB connection a **read-only user for reports**.
      (The safety check already blocks writes; this is extra protection.)

## 9. Performance

- [ ] Note how long answers take with luna. Rough expectation: navigation 1–3 s, create/update 3–8 s,
      reports 3–8 s. Write down anything much slower:
      - ...

---

### Already verified automatically (no need to repeat)
- 17 navigation phrases, 11 router cases (all request types), create/update/delete value extraction, 6 report answers, 15 SQL safety cases:
  `backend/tests/test_catalog.py` (run: `venv/Scripts/python -m pytest tests/test_catalog.py -q`
  with `OPENAI_API_KEY` set and the new-look MySQL running).
- Screen Catalog page loads, imports, bulk-approves, and "Try a phrase" works (checked in a headless browser).
