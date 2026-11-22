"""
api/models.py — Pydantic request/response models for the Bujji REST + WebSocket API.

All models use strict typing and include examples for auto-generated OpenAPI docs.
"""
from __future__ import annotations

from typing import List, Optional
from pydantic import BaseModel, Field


# ── Chat (text → text + audio) ──────────────────────────────────────────────

class ChatRequest(BaseModel):
    text:       str            = Field(...,    description="User's text input")
    session_id: Optional[str]  = Field(None,  description="Session ID for memory continuity. Auto-created if omitted.")
    language:   Optional[str]  = Field(None,  description="BCP-47 language hint ('en' or 'te'). Auto-detected if omitted.")

    model_config = {
        "json_schema_extra": {
            "example": {
                "text": "What time is it?",
                "session_id": "abc12345",
                "language": "en",
            }
        }
    }


class ChatResponse(BaseModel):
    session_id:  str           = Field(..., description="Session ID (use this in subsequent requests)")
    user_text:   str           = Field(..., description="Transcribed or echoed user input")
    reply:       str           = Field(..., description="Bujji's text reply")
    language:    str           = Field(..., description="Detected/used language ('en' or 'te')")
    tool_name:   Optional[str] = Field(None, description="Tool used (e.g. 'datetime'), if any")
    tool_result: Optional[str] = Field(None, description="Raw tool output, if any")
    audio_b64:   Optional[str] = Field(None, description="Base64-encoded WAV audio of Bujji's reply. null if TTS is disabled.")
    turn:        int           = Field(..., description="Turn number within this session")


# ── History ─────────────────────────────────────────────────────────────────

class TurnRecord(BaseModel):
    turn:           int
    user_text:      str
    assistant_text: str
    language:       str
    tool_name:      Optional[str]
    timestamp:      str


class HistoryResponse(BaseModel):
    session_id:    str
    turn_count:    int
    live_turns:    List[TurnRecord]
    overflow_summary: Optional[str] = Field(None, description="Summarised older context, if any")


# ── Session management ───────────────────────────────────────────────────────

class SessionInfo(BaseModel):
    session_id:    str
    turn_count:    int
    live_count:    int
    overflow_count: int
    last_language: Optional[str]


class SessionListResponse(BaseModel):
    sessions: List[SessionInfo]
    total:    int


# ── Health check ─────────────────────────────────────────────────────────────

class HealthResponse(BaseModel):
    status:      str = "ok"
    version:     str = "0.5.1"
    stt_loaded:  bool
    llm_ready:   bool
    tts_loaded:  bool
    ltm_ready:   bool = False
    active_sessions: int


# ── WebSocket message frames ─────────────────────────────────────────────────
# These are JSON-serialisable dicts sent over the WebSocket text channel.
# Audio bytes are sent as binary frames separately.

class WsTextFrame(BaseModel):
    """Sent by the server after processing audio — text transcript + reply."""
    event:      str  = "reply"      # "reply" | "error" | "no_speech" | "status"
    session_id: str
    turn:       int
    user_text:  str  = ""
    reply:      str  = ""
    language:   str  = "en"
    tool_name:  Optional[str] = None
    message:    str  = ""           # used for "error" and "status" events


class WsStatusFrame(BaseModel):
    """Sent by server to signal state changes."""
    event:   str   # "listening" | "transcribing" | "thinking" | "speaking" | "ready"
    message: str = ""
