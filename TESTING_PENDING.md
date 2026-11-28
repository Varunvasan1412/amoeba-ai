# Pending tests: entity catalog (branch `feat/entity-catalog`)

Things that were built and checked automatically, but still need a person to test them in the
real app. Tick each box when done; write what went wrong under any that fail.

Test client: **new-look** (`D:\Xaamp-8.2\htdocs\new-look`, database `u161593822_upvc_master`).
Use a test client: some steps below **write to the database**.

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
- [ ] Start new-look at **http://localhost:8080/** (your usual server), log in, and open the chat bubble.
- [ ] ⚠️ new-look's own `app/Config/App.php` still has `baseURL = 'http://localhost:8080/NewLook_v3/public/'`.
      When logged out it redirects there (404 at the root). If its own menu links break too, set
      `app.baseURL = 'http://localhost:8080/'` in new-look's `.env`. This is a new-look setting, not Amoeba.
- [ ] If Amoeba's servers stopped (e.g. after a reboot), start them again (two terminals):
      ```
      cd D:\AHATTRICKZ-PROJECT\amoeba-ai\backend
      venv\Scripts\python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

      cd D:\AHATTRICKZ-PROJECT\amoeba-ai\frontend
      set VITE_BACKEND_URL=http://127.0.0.1:8000
      npx vite --port 5173 --host 127.0.0.1
      ```
- [ ] Admin panel: http://127.0.0.1:5173/admin → log in with your local admin → Active Client **New Look**
      → **Screen Catalog**.
- [ ] Backend log (`backend/backend_local.log`) shows `gpt-5.6-luna` when you chat, **not** `gpt-4o-mini`.
- [ ] To undo the setup: stop the backend and copy `amoeba.db.bak-before-catalog-setup` back over `amoeba.db`.

## 1. Screen Catalog page (admin)

- [ ] **Try a phrase**: "open quotes" → Quotation list. "show pending DC" → Delivery Challan.
- [ ] **Edit** a screen: add a word to *Users may say* (e.g. "QT slip"), then save. "Try a phrase" with
      "open QT slip" now finds it.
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

- [ ] All rows behave as expected.
- [ ] **Each link opens the right page in the browser.** This depends on the app base path from
      setup, which the automatic tests could not check.

## 3. Create records (Operations mode) ⚠️ writes data

- [ ] "add employee Priya, Coimbatore, production manager, manufacturing department, full-time employee,
      monthly salary 25000, female, mobile 9876543210"
      → the card shows **names** (City: Coimbatore, Designation: Production manager, Salary Type: Monthly).
- [ ] Press **Confirm**, then open the employee in new-look: city, designation, department, employee type
      and salary type are **correct** (not blank, not wrong). *Not tested yet: this is the actual write.*
- [ ] "create employee Ravi, Erode, software engineer" → it **asks** about "software engineer"
      (not a designation in this database), it does not guess. Reply "designation is production manager".
      The card shows Name Ravi, City Erode, Designation Production manager.
- [ ] "add vendor Sri Balaji Glass, Chennai" → the card shows City: Chennai. Confirm, then check in new-look.
- [ ] Type *cancel* during a create. The flow stops and nothing is saved.

## 4. Update records ⚠️ writes data

- [ ] "update Dharshini's mobile number to 9000011111" → the card shows old → new. Press **Confirm** and
      check in new-look. *Not tested yet: the actual write.*
- [ ] "change the city of the customer with mobile 9342701117 to Erode" → it finds **Dhanasri**.
- [ ] "change Dhan's city to Chennai" → it asks **which one** (Dhanushka / Dhanasri). Pick one, then
      **Confirm**. Only that customer changed.
- [ ] "change Mohanapriya's salary to 30000 monthly" → old → new card. Confirm and check.
- [ ] "increase Mohanapriya's salary by 5000" → the new value is current + 5000.

## 5. Delete records ⚠️ writes data. Use a record you created in step 3

- [ ] "delete the vendor Sri Balaji Glass" → asks "are you absolutely sure". Confirm → it's gone in new-look.
- [ ] "remove customer Arjun" → "couldn't find". Nothing is deleted.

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

- [ ] All answers match. (The numbers change if the test data changes, so re-check with SQL if needed.)
- [ ] Ask something with a time period: "quotations this month". Answer is 0 or a small number, and the explanation
      mentions the month.
- [ ] Ask a few questions **your clients really ask** and note any wrong answers here:
      - ...

## 6b. One router decides every message (catalog clients only)

For a catalog client, the catalog alone decides what each new message is: open a screen, create,
update, delete, a data question, or small talk. The old keyword rules no longer decide for these clients.

- [ ] The backend log shows one line per new message: `🧭 [CATALOG] route '...' -> navigate|create|update|delete|question|other`.
- [ ] "change Dharshini's mobile number to 9000011111" (no record type given). In new-look she is both a
      **customer** and a **lead**, so Amoeba asks "Customers or Lead Pipeline?". Re-send it as
      "change customer Dharshini's mobile ..." and you get the update card.
- [ ] Speed of that name lookup on a **big** client database: it searches the name columns of up to 80 main
      tables. Fine for new-look; note it if it feels slow on a large client.
- [ ] "increase Mohanapriya's salary by 5000" → goes to update for Employee without saying "employee".
- [ ] **Mid-conversation replies are not re-routed**: "create employee Ravi, Erode, software engineer" →
      Amoeba asks about the designation → reply "production manager". The create flow continues; it must not
      navigate or start something new.
- [ ] "hi" / "what can you do?" → a normal assistant reply, no navigation and no record flow.
- [ ] In **Assistant** mode (not Operations): "how many quotations do we have?" → 12.
- [ ] Known limitation: when a name is found in several places, Amoeba asks you to **re-send with the type**.
      It doesn't offer clickable choices yet.

## 7. Clients WITHOUT a catalog (nothing should change)

- [ ] Pick a client that has no catalog imported. Navigation, create and reports behave **exactly as before**.

## 8. Safety

- [ ] In chat (reports), try: "delete all customers" and "drop the invoice table". No data changes;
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
