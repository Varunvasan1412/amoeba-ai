# Trace mapper

Builds a client's entity catalog automatically, replacing hand mapping in the admin panel.
It logs into the client's running web app, opens every menu page and Create form (it never
submits anything), and records the SQL each page runs. That shows which tables, joins and
filters a page really uses. It does not guess from table names.

## Steps

| Script | What it does | Output (`out/`) |
|---|---|---|
| `trace.py` | Crawls the app with the database query log switched on; restores the log setting when done | `trace_*.json` |
| `analyse.py` | Finds each page's main table, joins and filters; removes queries from the shared layout | `catalog_draft.json/.md` |
| `relations.py` | Finds table links (dropdowns, `*_id` columns, runtime joins) and checks each against the data | `relations.json` |
| `label.py` | The AI writes business names, synonyms and actions; empty unused tables are marked `unused` | `catalog_labeled.json/.md` |

`catalog_labeled.json` and `relations.json` are imported into Amoeba (`POST /api/catalog/import`).

## Setup

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # Linux/macOS: .venv/bin/pip
.venv/Scripts/python -m playwright install chromium
```

## Run

```bash
export TRACE_APP_URL=http://localhost:8080/App/public/   # the baseURL the app has hardcoded
export TRACE_REAL_URL=http://127.0.0.1/app/public/       # where it's actually served (if different)
export TRACE_USER=admin TRACE_PASS=...                   # an app login that can see every menu
export TRACE_DB_NAME=client_db TRACE_DB_USER=root TRACE_DB_PASS=
export LABEL_BUSINESS="an Indian uPVC windows & doors manufacturer"
export OPENAI_API_KEY=...                                # label.py; model: LABEL_MODEL (default gpt-5.6-luna)

python trace.py && python analyse.py && python relations.py && python label.py
```

## Notes

- **Use a copy of the production database.** Tables that are empty are marked `unused`, so a
  test database with little data hides real tables.
- The DB user needs `SUPER` (or `SYSTEM_VARIABLES_ADMIN`) to switch the general log on and off.
- Links with "delete", "save", "approve", "logout" and similar in the URL are never visited
  (see `UNSAFE` in `trace.py`). Pop-ups are dismissed, never confirmed.
- `out/` contains real client data (SQL with values). It is git-ignored; don't share it.
- The login form is assumed to have `username` and `password` fields. Adjust `trace.py` for other apps.
