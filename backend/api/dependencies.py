"""
api/dependencies.py — Shared service registry for FastAPI dependency injection.

All heavy models (Whisper, Ollama, XTTS) are loaded ONCE at startup via the
FastAPI lifespan. Routes access them through these dependency functions.

Design
------
- Models live in module-level singletons (_stt, _llm, _tts, _speaker).
- `init_services()` is called by the lifespan in main.py.
- Per-session SessionMemory objects live in `_sessions` dict keyed by session_id.
- Sessions are evicted if idle for SESSION_TTL_SECONDS (default 1 hour).
- Thread-safe: _sessions_lock guards the sessions dict.
"""
from __future__ import annotations

import logging
import os
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

logger = logging.getLogger(__name__)

# ── Module-level singletons ─────────────────────────────────────────────────
_stt:        object = None   # WhisperSTT
_llm:        object = None   # OllamaLLM
_tts:        object = None   # TTSManager
_speaker:    object = None   # SpeakerProfile
_summariser: object = None   # ContextSummariser
_ltm:        object = None   # LongTermMemory (Phase 4 persistent memory)

# ── Session store ────────────────────────────────────────────────────────────
SESSION_TTL_SECONDS = int(os.environ.get("BUJJI_SESSION_TTL", "3600"))  # 1 hour
_sessions:     dict[str, dict] = {}   # {session_id: {"memory": SessionMemory, "last_seen": float}}
_sessions_lock = threading.Lock()


def init_services(
    whisper_model:    str  = "small",
    ollama_model:     str  = "qwen2.5:7b",
    num_ctx:          int  = 2048,
    num_thread:       int  = 4,
    voice_sample:     Optional[str] = None,
    max_exchanges:    int  = 5,
) -> None:
    """
    Load all heavy models. Called once during FastAPI lifespan startup.
    Subsequent requests reuse these singletons — no per-request model loading.
    """
    global _stt, _llm, _tts, _speaker, _summariser, _ltm

    import env_setup  # noqa: F401 — redirects caches, fixes sys.path
    from stt.whisper_stt import WhisperSTT, ALLOWED_LANGUAGES, LANGUAGE_FALLBACK
    from llm.factory     import create_llm
    from memory.summariser import ContextSummariser

    # Language config
    bujji_lang = os.environ.get("BUJJI_LANGUAGE", "auto").strip().lower()
    stt_lang = bujji_lang if bujji_lang in ("en", "te") else None

    logger.info("API: loading Whisper %s (lang=%s)…", whisper_model, bujji_lang)
    _stt = WhisperSTT(
        model_size=whisper_model,
        device="cpu",
        compute_type="int8",
        language=stt_lang,
        beam_size=5,
        confidence_threshold=0.25,
        language_allowlist=ALLOWED_LANGUAGES,
        language_fallback=LANGUAGE_FALLBACK,
    )
    logger.info("API: Whisper loaded.")

    logger.info("API: initializing LLM (%s)…", ollama_model)
    _llm = create_llm(model=ollama_model, num_ctx=num_ctx, num_thread=num_thread)
    _summariser = ContextSummariser(_llm)
    logger.info("API: LLM ready.")

    # TTS is lazy — XTTS weights load on the first generate_speech() call.
    from voice_loop import build_tts_manager
    sample = voice_sample or os.environ.get("BUJJI_VOICE_SAMPLE")
    _tts, _speaker = build_tts_manager(sample)
    logger.info("API: TTSManager ready (XTTS lazy).")

    # LongTermMemory — persistent cross-session memory (Phase 4)
    # Use IdentityManager (same singleton as voice_loop) so both entry-points
    # always share the exact same stable UUID-based user_id.
    from memory.long_term import LongTermMemory
    from core.identity import get_identity_manager
    user_id = get_identity_manager().current_user()
    _ltm = LongTermMemory(user_id=user_id, llm=_llm)
    logger.info("API: LongTermMemory ready (user=%s uuid=%s).", get_identity_manager()._username, user_id)

    try:
        from memory.reminders import ReminderStore
        from tools.os_assistant import ensure_action_engine
        from tools.schedule_tool import make_schedule_handler
        from tools.registry import Tool, tool_router
        db_path = Path(os.environ.get("BUJJI_MEMORY_DB") or str(__import__("paths").MEMORY_DB))
        db_path.parent.mkdir(parents=True, exist_ok=True)
        reminder_store = ReminderStore(user_id=user_id, db_path=db_path)
        ensure_action_engine(reminder_store)
        tool_router._tools = [t for t in tool_router._tools if t.name != "scheduler"]
        tool_router.register(Tool(
            name        = "scheduler",
            description = (
                "Sets, lists, or cancels reminders, alarms, and timers. "
                "Handles: 'remind me', 'set alarm', 'set a timer', 'wake me up', "
                "'list alarms', 'cancel timer', 'how much time left'."
            ),
            keywords    = [
                r"\bremind\s+me\b",
                r"\bset\s+(?:an?\s+)?alarm\b",
                r"\balarm\s+(?:at|for|in|after|tomorrow)\b",
                r"\bwake\s+me\s+up\b",
                r"\bset\s+(?:a\s+)?timer\b",
                r"\btimer\s+for\b",
                r"\bstart\s+(?:a\s+)?timer\b",
                r"\blist\s+(?:my\s+)?(?:alarm|reminder|timer)s?\b",
                r"\bcancel\s+(?:all\s+)?(?:alarm|reminder|timer)s?\b",
                r"\bhow\s+(?:much\s+)?time\s+(?:is\s+)?(?:left|remaining)\b",
                r"\breminder\b",
            ],
            handler     = make_schedule_handler(reminder_store),
            priority    = 20,
        ))
        logger.info("API: OS action engine and scheduler registered.")
    except Exception as e:
        logger.warning("API: OS action engine and scheduler registration failed: %s", e)


# ── FastAPI dependency callables ─────────────────────────────────────────────

def get_stt():
    if _stt is None:
        raise RuntimeError("STT not initialised — call init_services() first.")
    return _stt


def get_llm():
    if _llm is None:
        raise RuntimeError("LLM not initialised — call init_services() first.")
    return _llm


def get_tts():
    if _tts is None:
        raise RuntimeError("TTS not initialised — call init_services() first.")
    return _tts


def get_speaker():
    if _speaker is None:
        raise RuntimeError("Speaker not initialised — call init_services() first.")
    return _speaker


def get_summariser():
    return _summariser  # may be None if not yet initialised — callers check


def get_ltm():
    """Return the LongTermMemory singleton. May be None if init_services() has not run."""
    return _ltm  # callers must handle None (e.g. API starts before lifespan completes)


# ── Session management ───────────────────────────────────────────────────────

def get_or_create_session(session_id: Optional[str] = None) -> tuple[str, object]:
    """
    Return (session_id, SessionMemory) for the given ID.
    Creates a new session if session_id is None or unknown.
    Updates last_seen timestamp on every access.
    """
    from memory.session import SessionMemory
    max_ex = int(os.environ.get("BUJJI_MAX_EXCHANGES", "5"))

    with _sessions_lock:
        # Evict expired sessions first
        _evict_stale()

        if session_id and session_id in _sessions:
            entry = _sessions[session_id]
            entry["last_seen"] = time.time()
            return session_id, entry["memory"]

        # Create new session
        sid    = session_id or str(uuid.uuid4())[:8]
        memory = SessionMemory(max_exchanges=max_ex, session_id=sid)
        _sessions[sid] = {"memory": memory, "last_seen": time.time()}
        logger.info("API: new session created id=%s", sid)
        return sid, memory


def delete_session(session_id: str) -> bool:
    """Clear and remove a session. Returns True if it existed."""
    with _sessions_lock:
        if session_id in _sessions:
            _sessions[session_id]["memory"].clear()
            del _sessions[session_id]
            logger.info("API: session deleted id=%s", session_id)
            return True
        return False


def list_sessions() -> list[dict]:
    """Return metadata for all active sessions."""
    with _sessions_lock:
        _evict_stale()
        result = []
        for sid, entry in _sessions.items():
            mem = entry["memory"]
            result.append({
                "session_id":     sid,
                "turn_count":     mem.turn_count,
                "live_count":     mem.live_count,
                "overflow_count": mem.overflow_count,
                "last_language":  (mem.last_turn().language if mem.last_turn() else None),
            })
        return result


def _evict_stale() -> None:
    """Remove sessions idle longer than SESSION_TTL_SECONDS. Call with lock held."""
    now     = time.time()
    expired = [sid for sid, e in _sessions.items()
               if now - e["last_seen"] > SESSION_TTL_SECONDS]
    for sid in expired:
        logger.info("API: evicting idle session id=%s", sid)
        del _sessions[sid]
