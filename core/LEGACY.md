# Legacy Directory — Retired

This root `core/` package is **legacy v1/v2 code** retired from active runtime paths (see `docs/reports/gate-0-report.md`, Decision D2).

- **Active replacement:** `backend/core/` (errors, identity, logger, task state, agent interface) and `backend/brain/` (Executive Brain, Intent Engine).
- **Canonical entry point:** `backend/run.py`.
- Kept only because legacy `api/routes/chat.py` and `frontend/app.py` still import from it. Do not add new code here.
