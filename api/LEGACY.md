# Legacy Directory — Retired

This root `api/` package (`server.py`, `auth.py`, `routes/`) is the **retired PostgreSQL/JWT multi-user API server** (see `docs/reports/gate-0-report.md`, Decision D2).

- **Active replacement:** `backend/api/` (served via `python backend/run.py --serve`) and local SQLite memory (`backend/memory/long_term.py`).
- **Canonical entry point:** `backend/run.py`.
- Kept only because `backend/tests/test_runtime_gaps.py` tests `validate_auth_secrets` via `api.auth.create_access_token`. Do not add new code here.
