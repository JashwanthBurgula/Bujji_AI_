"""
api/main.py — FastAPI application for Bujji backend.

Startup/shutdown
----------------
Model loading happens inside the `lifespan` context manager so FastAPI
handles it correctly on both startup and SIGTERM/Ctrl-C shutdown.
All heavy models load ONCE and are reused across every request via
the singletons in api/dependencies.py.

Endpoints
---------
GET  /              → health check (JSON)
GET  /health        → detailed health check
POST /api/chat      → text chat (see api/routes/chat.py)
GET  /api/history/{session_id}
DELETE /api/history/{session_id}
GET  /api/sessions
POST /api/sessions/new
DELETE /api/sessions/{session_id}
WS   /ws/voice/{session_id}

CORS
----
Allows localhost only by default. Set BUJJI_CORS_ORIGINS env var to
a comma-separated list of extra origins (e.g. for Android emulator at
http://10.0.2.2:8000).

Usage
-----
Start from run.py:
    python run.py --serve

Or directly:
    uvicorn api.main:app --host 127.0.0.1 --port 8000 --reload
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

import env_setup  # noqa: F401 — sets up sys.path and cache dirs early

from api.dependencies import init_services, _sessions
from api.routes import chat as chat_router
from api.routes import voice as voice_router
from api.routes import memory as memory_router
from api.models import HealthResponse

logger = logging.getLogger(__name__)

# ── Configuration from environment ──────────────────────────────────────────
_OLLAMA_MODEL  = os.environ.get("OLLAMA_MODEL",       "qwen2.5:7b")
_WHISPER_MODEL = os.environ.get("WHISPER_MODEL",       "small")
_NUM_CTX       = int(os.environ.get("BUJJI_NUM_CTX",  "2048"))
_NUM_THREAD    = int(os.environ.get("BUJJI_NUM_THREAD","4"))
_VOICE_SAMPLE  = os.environ.get("BUJJI_VOICE_SAMPLE")
_MAX_EXCHANGES = int(os.environ.get("BUJJI_MAX_EXCHANGES", "5"))

_CORS_ORIGINS  = [
    "http://localhost",
    "http://localhost:3000",
    "http://localhost:5173",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://10.0.2.2:8000",   # Android emulator → host loopback
]
_extra = os.environ.get("BUJJI_CORS_ORIGINS", "")
if _extra:
    _CORS_ORIGINS.extend([o.strip() for o in _extra.split(",") if o.strip()])


# ── Lifespan ─────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Load all models at startup; clean up on shutdown."""
    logger.info("Bujji API starting up…")
    logger.info("Model config: whisper=%s ollama=%s num_ctx=%d",
                _WHISPER_MODEL, _OLLAMA_MODEL, _NUM_CTX)

    init_services(
        whisper_model=_WHISPER_MODEL,
        ollama_model=_OLLAMA_MODEL,
        num_ctx=_NUM_CTX,
        num_thread=_NUM_THREAD,
        voice_sample=_VOICE_SAMPLE,
        max_exchanges=_MAX_EXCHANGES,
    )

    logger.info("Bujji API ready. All models loaded.")
    yield

    # Shutdown: clear all active sessions
    logger.info("Bujji API shutting down — clearing %d sessions…", len(_sessions))
    for entry in _sessions.values():
        entry["memory"].clear()
    _sessions.clear()
    logger.info("Bujji API shutdown complete.")


# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Bujji — Personal AI Assistant API",
    description=(
        "Local-first voice AI assistant. "
        "Supports English and Telugu. No cloud APIs."
    ),
    version="0.5.1",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# ── Middleware ────────────────────────────────────────────────────────────────

@app.middleware("http")
async def optional_bearer_auth_middleware(request, call_next):
    """Enforce Bearer token auth on non-health routes when BUJJI_API_AUTH=true or BUJJI_API_TOKEN is set."""
    import hmac

    expected = os.environ.get("BUJJI_API_TOKEN", "").strip()
    auth_flag = os.environ.get("BUJJI_API_AUTH", "false").strip().lower() in {"1", "true", "yes", "on"}
    if not auth_flag and not expected:
        return await call_next(request)
    if request.url.path in ("/", "/health"):
        return await call_next(request)
    if not expected:
        return JSONResponse(status_code=401, content={"detail": "API auth enabled without BUJJI_API_TOKEN"})
    hdr = request.headers.get("Authorization", "")
    provided = hdr[7:].strip() if hdr.lower().startswith("bearer ") else ""
    if not provided or not hmac.compare_digest(expected.encode("utf-8"), provided.encode("utf-8")):
        return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Routers ───────────────────────────────────────────────────────────────────

app.include_router(chat_router.router)
app.include_router(voice_router.router)
app.include_router(memory_router.router)


# ── Health endpoints ──────────────────────────────────────────────────────────

@app.get("/", include_in_schema=False)
async def root():
    return JSONResponse({
        "name":    "Bujji API",
        "version": "0.5.1",
        "status":  "ok",
        "docs":    "/docs",
    })


@app.get("/health", response_model=HealthResponse, tags=["system"])
async def health():
    """
    Detailed health check. Confirms which models are loaded and how many
    active sessions exist. Useful for client startup handshake.
    """
    from api.dependencies import _stt, _llm, _tts, _ltm, _sessions
    return HealthResponse(
        status="ok",
        version="0.5.1",
        stt_loaded=_stt is not None,
        llm_ready=_llm is not None,
        tts_loaded=_tts is not None,
        ltm_ready=_ltm is not None,
        active_sessions=len(_sessions),
    )


# ── Global exception handler ──────────────────────────────────────────────────

@app.exception_handler(Exception)
async def global_exception_handler(request, exc):
    logger.exception("Unhandled API error: %s", exc)
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error. Check server logs."},
    )
