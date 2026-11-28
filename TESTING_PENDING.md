# Pending tests: entity catalog (branch `feat/entity-catalog`)

Things that were built and checked automatically, but still need a person to test them in the
real app. Tick each box when done; write what went wrong under any that fail.

Test client: **new-look** (`D:\Xaamp-8.2\htdocs\new-look`, database `u161593822_upvc_master`).
Use a test client: some steps below **write to the database**.

---

## 0. Setup (do once)

- [ ] Merge or check out branch `feat/entity-catalog`, then restart the backend.
      New tables `catalog_entity` and `catalog_link` are created on startup.
- [ ] In **AI Infrastructure**, set the client's provider to **OpenAI** and model to **`gpt-5.6-luna`**.
- [ ] Backend log after the first chat message shows `gpt-5.6-luna`, **not** `gpt-4o-mini`.
- [ ] The client's database connection in Amoeba points to the new-look database.
- [ ] Admin → **Screen Catalog** → **Import**:
      - `scripts/trace_mapper/out/catalog_labeled.json`
      - `scripts/trace_mapper/out/relations.json`
      - App base path: the path where new-look's pages live, as the browser shows it
        (e.g. `/new-look/public/` or `/NewLook_v3/public/`)
- [ ] The import message says about 121 screens and 315 links.
- [ ] Click **Approve all high-confidence**. The summary shows 0 to review.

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
      **CRM lead** and a **customer**, so Amoeba asks which one. Re-send it as "change customer Dharshini's mobile ..."
      and you get the update card.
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
