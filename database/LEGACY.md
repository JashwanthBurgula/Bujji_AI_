# Legacy Directory — Retired

This root `database/` package is the **retired PostgreSQL ORM / setup layer** (see `docs/reports/gate-0-report.md`, Decision D2).

- **Active replacement:** Single-operator local SQLite (`backend/memory/long_term.py` + `backend/contacts/contact_resolver.py`) and ChromaDB vector memory.
- **Canonical entry point:** `backend/run.py`.
- `DATABASE_URL` defaults to empty string so no credentials are embedded in source code. Do not add new code here.
