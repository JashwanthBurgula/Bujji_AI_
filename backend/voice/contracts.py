"""
voice/contracts.py -- Pydantic v2 contracts and typed errors for continuous conversation.

Defines all structured payloads crossing boundaries between:
  - TurnManager (state machine, session lifecycle, cancellation, steering)
  - StreamingSTT (partials, endpointing, final transcripts)
  - StreamingTTS (sentence chunking, abortable playback, barge-in timing)
  - TurnMetricsStore (SQLite per-turn latency persistence & p50/p95 reporting)
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from core.errors import BujjiError, ErrorCode


class TurnState(str, Enum):
    """Explicit state machine states for a continuous voice session."""

    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    ACTING = "acting"
    SPEAKING = "speaking"


class SteeringAction(str, Enum):
    """Classification of user mid-task steering utterances."""

    NONE = "none"
    STOP = "stop"
    REDIRECT = "redirect"
    REORDER = "reorder"
    CLOSE_SESSION = "close_session"


class TranscriptEvent(BaseModel):
    """A partial or final transcript emitted by the streaming STT coordinator."""

    model_config = ConfigDict(frozen=True)

    turn_id: int = Field(ge=0)
    task_id: str
    text: str
    is_final: bool = False
    language: str = "en"
    confidence: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    engine: str = "unknown"
    latency_ms: Optional[float] = Field(default=None, ge=0.0)
    timestamp_utc: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class BargeInEvent(BaseModel):
    """Captured whenever user speech interrupts active TTS or acting work."""

    model_config = ConfigDict(frozen=True)

    interrupted_turn_id: int = Field(ge=0)
    new_turn_id: int = Field(ge=0)
    task_id: str
    from_state: TurnState
    stop_latency_ms: Optional[float] = Field(default=None, ge=0.0)
    reason: str = "user_speech"
    timestamp_utc: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class SteeringCommand(BaseModel):
    """Structured interpretation of a mid-task correction, stop, or reorder."""

    model_config = ConfigDict(frozen=True)

    action: SteeringAction
    raw_text: str
    target_hint: Optional[str] = None
    priority_index: Optional[int] = Field(default=None, ge=1)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class TurnEvent(BaseModel):
    """State transition event emitted by TurnManager to observers (Orb, logs, tests)."""

    model_config = ConfigDict(frozen=True)

    turn_id: int = Field(ge=0)
    task_id: str
    from_state: TurnState
    to_state: TurnState
    session_active: bool
    reason: str = ""
    timestamp_utc: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class TurnMetrics(BaseModel):
    """Per-turn measured stage latencies for SQLite persistence and p50/p95 analysis."""

    model_config = ConfigDict(validate_assignment=True)

    task_id: str
    turn_id: int = Field(ge=0)
    session_id: str
    language: str = "en"
    stt_engine: str = ""
    tts_engine: str = ""
    first_partial_ms: Optional[float] = Field(default=None, ge=0.0)
    endpoint_ms: Optional[float] = Field(default=None, ge=0.0)
    stt_final_ms: Optional[float] = Field(default=None, ge=0.0)
    route_ms: Optional[float] = Field(default=None, ge=0.0)
    llm_first_token_ms: Optional[float] = Field(default=None, ge=0.0)
    first_audio_ms: Optional[float] = Field(default=None, ge=0.0)
    barge_in_stop_ms: Optional[float] = Field(default=None, ge=0.0)
    total_turn_ms: Optional[float] = Field(default=None, ge=0.0)
    was_interrupted: bool = False
    outcome: str = "completed"
    timestamp_utc: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )


class LatencyStageSummary(BaseModel):
    """Aggregated percentile stats for a single latency metric stage."""

    model_config = ConfigDict(frozen=True)

    stage: str
    count: int
    p50_ms: float
    p95_ms: float
    min_ms: float
    max_ms: float


class LatencyReport(BaseModel):
    """Summary report generated from SQLite TurnMetricsStore."""

    model_config = ConfigDict(frozen=True)

    total_turns: int
    interrupted_turns: int
    excluded_turns: int = 0
    stages: List[LatencyStageSummary] = Field(default_factory=list)


class VoiceSessionError(BujjiError):
    """Typed error for continuous conversation state/session failures."""

    def __init__(
        self,
        message: str = "Continuous voice session error.",
        *,
        code: ErrorCode = ErrorCode.UNEXPECTED_ERROR,
        recoverable: bool = True,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            recoverable=recoverable,
            details=details,
            spoken_message={
                "en": "Voice session hit an error. Returning to standby.",
                "te": "Voice session lo samasya vachindi. Standby ki velthunnanu.",
            },
        )


class StreamingSTTError(BujjiError):
    """Typed error for streaming speech-to-text backend failures."""

    def __init__(
        self,
        message: str = "Streaming STT backend unavailable.",
        *,
        recoverable: bool = True,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(
            code=ErrorCode.MODEL_UNAVAILABLE,
            message=message,
            recoverable=recoverable,
            details=details,
            spoken_message={
                "en": "Speech recognition had a problem. Please repeat.",
                "te": "Mee maata sarigga vinapadaledu. Malli cheppandi.",
            },
        )


class StreamingTTSError(BujjiError):
    """Typed error for streaming TTS synthesis or playback failures."""

    def __init__(
        self,
        message: str = "Streaming TTS playback failed.",
        *,
        recoverable: bool = True,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(
            code=ErrorCode.UNEXPECTED_ERROR,
            message=message,
            recoverable=recoverable,
            details=details,
            spoken_message={
                "en": "I could not play audio right now.",
                "te": "Ippudu audio vinipinchalekapothunnanu.",
            },
        )
