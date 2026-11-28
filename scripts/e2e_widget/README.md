# Widget end-to-end test (new-look)

Drives the **real chat widget** (the same URL new-look embeds) in a headless browser like a user:
it types messages, clicks record picks, fills and submits forms, presses Confirm/Cancel, and then
checks the new-look MySQL database after every save. 10 scenarios, ~51 checks (TESTING_PENDING.md).

**It writes to the database. Back it up first and restore it after:**

```bash
MYSQL=/d/Xaamp-8.2/mysql/bin
$MYSQL/mysqldump.exe -uroot --single-transaction u161593822_upvc_master > newlook_backup.sql

# backend on :8000, widget/frontend on :5173 (see TESTING_PENDING.md section 0)
../trace_mapper/.venv/Scripts/python full_run.py ./out                 # all scenarios
../trace_mapper/.venv/Scripts/python full_run.py ./out edit_qt picker  # just some

$MYSQL/mysql.exe -uroot u161593822_upvc_master < newlook_backup.sql    # restore
```

Screenshots of each step and `results.json` land in the output folder. Expected values (12 quotations,
customer names, ids) are for the new-look test data of 28 Nov 2026.
