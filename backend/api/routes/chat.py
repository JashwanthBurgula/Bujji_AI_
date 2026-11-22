"""
api/routes/chat.py — REST endpoints for text-based chat and session management.

Endpoints
---------
POST /api/chat
    Text in → text reply + optional base64 WAV audio out.
    Full pipeline: Tool Router → Session Memory → LLM → TTS.

GET  /api/history/{session_id}
    Full turn-by-turn history for a session.

DELETE /api/history/{session_id}
    Clear session memory (user says "forget everything").

GET  /api/sessions
    List all active sessions with metadata.

POST /api/sessions/new
    Explicitly create a new session, returns session_id.
"""
from __future__ import annotations

import base64
import logging
import time
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.concurrency import run_in_threadpool

from api.dependencies import (
    get_stt, get_llm, get_tts, get_speaker, get_summariser, get_ltm,
    get_or_create_session, delete_session, list_sessions,
)
from api.models import (
    ChatRequest, ChatResponse,
    HistoryResponse, TurnRecord,
    SessionInfo, SessionListResponse,
)
from tools import tool_router

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["chat"])


# ── POST /api/chat ───────────────────────────────────────────────────────────

@router.post("/chat", response_model=ChatResponse)
async def chat(req: ChatRequest):
    """
    Text → text + audio.

    Send text input, receive Bujji's reply as text and optionally as
    base64-encoded WAV audio. Session memory is maintained automatically.
    """
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=422, detail="text must not be empty")

    # Language: use hint if valid, otherwise default to "en"
    lang = req.language.strip().lower() if req.language else "en"
    if lang not in ("en", "te"):
        lang = "en"

    # ── Session memory ────────────────────────────────────────────────────
    sid, session = get_or_create_session(req.session_id)
    summariser   = get_summariser()

    # ── Tool routing ──────────────────────────────────────────────────────
    route = await run_in_threadpool(tool_router.route, text)
    tool_name:   Optional[str] = None
    tool_result: Optional[str] = None
    if route:
        tool_name, tool_result = route
        logger.debug("chat: tool=%s result=%s", tool_name, tool_result[:60])

    # ── Summarise overflow if needed ──────────────────────────────────────
    if session.needs_summarisation() and summariser:
        raw     = session.get_overflow_turns_text()
        summary = await run_in_threadpool(summariser.summarise, raw)
        session.set_overflow_summary(summary)

    # ── Long-term memory: inject relevant memories as context ────────────────
    ltm = get_ltm()
    ltm_context = ""
    if ltm:
        try:
            ltm_context = await run_in_threadpool(ltm.load_context, text)
        except Exception as e:
            logger.warning("chat: LTM load_context failed (%s) — continuing.", e)

    history       = session.get_history() or None
    extra_context = "\n".join(filter(None, [session.get_overflow_summary(), ltm_context]))

    # ── LLM / Fast-path reply ─────────────────────────────────────────
    if tool_result:
        reply = tool_result
    else:
        llm   = get_llm()
        reply = await run_in_threadpool(
            llm.generate,
            text,
            history,
            extra_context,
            None,
            None,
            lang,
        )

    # ── Record turn in session memory ────────────────────────────────
    session.add_turn(
        user_text=text,
        assistant_text=reply,
        language=lang,
        tool_name=tool_name,
    )
    turn = session.turn_count

    # ── Persist to long-term memory (async, non-blocking) ──────────────────
    if ltm:
        try:
            await run_in_threadpool(ltm.save_turn, text, reply, lang, tool_name)
        except Exception as e:
            logger.warning("chat: LTM save_turn failed (%s) — session memory unaffected.", e)

    # ── TTS (optional — skip if BUJJI_API_NO_TTS=1 for speed) ────────────
    audio_b64: Optional[str] = None
    if not _tts_disabled():
        try:
            tts     = get_tts()
            speaker = get_speaker()
            wav     = await run_in_threadpool(tts.generate_speech, reply, lang, speaker)
            audio_b64 = base64.b64encode(wav).decode("ascii")
        except Exception as e:
            logger.warning("chat: TTS failed (%s) — returning text only.", e)

    logger.info(
        "chat: sid=%s turn=%d lang=%s tool=%s reply='%s...'",
        sid, turn, lang, tool_name or "none", reply[:60],
    )

    return ChatResponse(
        session_id=sid,
        user_text=text,
        reply=reply,
        language=lang,
        tool_name=tool_name,
        tool_result=tool_result,
        audio_b64=audio_b64,
        turn=turn,
    )


# ── GET /api/history/{session_id} ────────────────────────────────────────────

@router.get("/history/{session_id}", response_model=HistoryResponse)
async def get_history(session_id: str):
    """Return the full conversation history for a session."""
    sid, session = get_or_create_session(session_id)

    live_records = []
    with session._lock:
        for i, t in enumerate(session._turns, start=1):
            live_records.append(TurnRecord(
                turn=i,
                user_text=t.user_text,
                assistant_text=t.assistant_text,
                language=t.language,
                tool_name=t.tool_name,
                timestamp=t.timestamp,
            ))

    return HistoryResponse(
        session_id=sid,
        turn_count=session.turn_count,
        live_turns=live_records,
        overflow_summary=session.get_overflow_summary(),
    )


# ── DELETE /api/history/{session_id} ─────────────────────────────────────────

@router.delete("/history/{session_id}")
async def clear_history(session_id: str):
    """Clear all conversation memory for a session."""
    sid, session = get_or_create_session(session_id)
    session.clear()
    logger.info("API: session %s cleared by user.", sid)
    return {"session_id": sid, "status": "cleared"}


# ── GET /api/sessions ─────────────────────────────────────────────────────────

@router.get("/sessions", response_model=SessionListResponse)
async def get_sessions():
    """List all active sessions with metadata."""
    sessions = list_sessions()
    return SessionListResponse(
        sessions=[SessionInfo(**s) for s in sessions],
        total=len(sessions),
    )


# ── POST /api/sessions/new ────────────────────────────────────────────────────

@router.post("/sessions/new")
async def new_session():
    """Explicitly create a new session. Returns the new session_id."""
    sid, _ = get_or_create_session(None)
    return {"session_id": sid, "status": "created"}


# ── DELETE /api/sessions/{session_id} ────────────────────────────────────────

@router.delete("/sessions/{session_id}")
async def close_session(session_id: str):
    """Terminate and delete a session."""
    found = delete_session(session_id)
    if not found:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return {"session_id": session_id, "status": "deleted"}


# ── Helper ────────────────────────────────────────────────────────────────────

def _tts_disabled() -> bool:
    import os
    return os.environ.get("BUJJI_API_NO_TTS", "0").strip() == "1"
