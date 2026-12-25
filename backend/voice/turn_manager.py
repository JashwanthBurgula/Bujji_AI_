"""
voice/turn_manager.py -- Continuous conversation state machine with barge-in & steering.

State graph:
    IDLE -> LISTENING (wake word / hotkey / open_session)
    LISTENING -> THINKING (final utterance received)
    LISTENING -> IDLE (close phrase / silence timeout / hotkey)
    THINKING -> ACTING (tool/agent execution begins)
    THINKING -> SPEAKING (direct reply ready)
    ACTING -> SPEAKING (action result narration)
    SPEAKING -> LISTENING (response finished while session active)
    THINKING|ACTING|SPEAKING -> LISTENING (barge-in interrupt: cancels active turn token!)
    ANY -> IDLE (close_session / timeout / stop phrase)

Every turn carries:
  - monotonic turn_id (for stale audio/token rejection)
  - UUID task_id (for structured log correlation)
  - threading.Event cancel_event (checked by streaming STT/LLM/TTS/agent steps)
  - TurnMetrics persisted to TurnMetricsStore (SQLite) on turn completion/interrupt
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from typing import Callable, List, Optional, Set

from voice.contracts import (
    BargeInEvent,
    SteeringAction,
    SteeringCommand,
    TurnEvent,
    TurnMetrics,
    TurnState,
    VoiceSessionError,
)
from voice.metrics_store import TurnMetricsStore

logger = logging.getLogger("bujji.voice.turn_manager")

_CLOSE_PHRASES = (
    "bye bujji",
    "goodbye bujji",
    "bye",
    "go to sleep",
    "sleep now",
    "stop listening",
    "end session",
    "exit conversation",
    "vellostha",
    "bye bujjee",
    "బై బుజ్జి",
    "ఆపు బుజ్జి",
)

_STOP_PHRASES = (
    "stop",
    "cancel",
    "never mind",
    "nevermind",
    "wait stop",
    "hold on",
    "aapu",
    "vaddu",
    "aagandi",
    "ఆపు",
    "వద్దు",
    "ఆగండి",
)

_REDIRECT_PATTERNS = (
    re.compile(r"^(?:no|nope|wait|actually|not that|not him|not her)[, ]+(?P<hint>.+)$", re.I),
    re.compile(r"^(?:i meant|make it|change to|switch to|the other)[ ]+(?P<hint>.+)$", re.I),
    re.compile(r"^(?:kaadu|ledhu|adi kaadu)[, ]+(?P<hint>.+)$", re.I),
)

_ORDINALS = {
    "first": 1,
    "1st": 1,
    "one": 1,
    "second": 2,
    "2nd": 2,
    "two": 2,
    "third": 3,
    "3rd": 3,
    "three": 3,
    "fourth": 4,
    "4th": 4,
    "four": 4,
}

_REORDER_PATTERN = re.compile(
    r"\b(?:do\s+(?:the\s+)?(?P<ord>first|second|third|fourth|1st|2nd|3rd|4th)\s+(?:one\s+)?first|"
    r"(?P<ord2>first|second|third|fourth|1st|2nd|3rd|4th)\s+one\s+first)\b",
    re.I,
)

# Valid transitions for strict state machine integrity.
# LISTENING -> SPEAKING is intentionally allowed so a wake session can deliver
# its spoken greeting immediately after opening without passing through THINKING.
_ALLOWED_TRANSITIONS: dict[TurnState, Set[TurnState]] = {
    TurnState.IDLE: {TurnState.IDLE, TurnState.LISTENING, TurnState.SPEAKING},
    TurnState.LISTENING: {
        TurnState.IDLE,
        TurnState.LISTENING,
        TurnState.THINKING,
        TurnState.SPEAKING,
    },
    TurnState.THINKING: {
        TurnState.IDLE,
        TurnState.LISTENING,
        TurnState.THINKING,
        TurnState.ACTING,
        TurnState.SPEAKING,
    },
    TurnState.ACTING: {
        TurnState.IDLE,
        TurnState.LISTENING,
        TurnState.ACTING,
        TurnState.SPEAKING,
    },
    TurnState.SPEAKING: {
        TurnState.IDLE,
        TurnState.LISTENING,
        TurnState.THINKING,
        TurnState.ACTING,
        TurnState.SPEAKING,
    },
}


def _has_stage_timings(metrics: TurnMetrics) -> bool:
    """True if at least one real stage timing was recorded (excludes empty close turns)."""
    return any(
        getattr(metrics, field) is not None
        for field in (
            "first_partial_ms",
            "endpoint_ms",
            "stt_final_ms",
            "route_ms",
            "llm_first_token_ms",
            "first_audio_ms",
            "barge_in_stop_ms",
        )
    )


def classify_steering(text: str) -> SteeringCommand:
    """Classify a mid-task or interrupt utterance into a SteeringCommand (EN + TE)."""
    cleaned = (text or "").strip()
    lowered = cleaned.lower().strip(".,!? ")
    if not lowered:
        return SteeringCommand(action=SteeringAction.NONE, raw_text=cleaned, confidence=0.0)

    if any(phrase == lowered or lowered.startswith(phrase + " ") for phrase in _CLOSE_PHRASES):
        return SteeringCommand(
            action=SteeringAction.CLOSE_SESSION,
            raw_text=cleaned,
            confidence=0.95,
        )

    if any(phrase == lowered for phrase in _STOP_PHRASES):
        return SteeringCommand(
            action=SteeringAction.STOP,
            raw_text=cleaned,
            confidence=0.95,
        )

    reorder_match = _REORDER_PATTERN.search(lowered)
    if reorder_match:
        tok = (reorder_match.group("ord") or reorder_match.group("ord2") or "").lower()
        idx = _ORDINALS.get(tok)
        return SteeringCommand(
            action=SteeringAction.REORDER,
            raw_text=cleaned,
            priority_index=idx,
            confidence=0.9,
        )

    for pat in _REDIRECT_PATTERNS:
        m = pat.match(cleaned)
        if m:
            hint = m.group("hint").strip(" .,!?")
            if hint:
                return SteeringCommand(
                    action=SteeringAction.REDIRECT,
                    raw_text=cleaned,
                    target_hint=hint,
                    confidence=0.85,
                )

    return SteeringCommand(action=SteeringAction.NONE, raw_text=cleaned, confidence=1.0)


class TurnToken:
    """Immutable identity + cooperative cancellation handle for a single voice turn."""

    def __init__(self, turn_id: int, task_id: str, session_id: str) -> None:
        self.turn_id = turn_id
        self.task_id = task_id
        self.session_id = session_id
        self.cancel_event = threading.Event()
        self.started_monotonic = time.monotonic()

    @property
    def is_cancelled(self) -> bool:
        return self.cancel_event.is_set()

    def cancel(self) -> None:
        self.cancel_event.set()


class TurnManager:
    """Coordinates continuous voice session state, barge-in cancellation, and metrics."""

    def __init__(
        self,
        *,
        silence_timeout_s: float = 60.0,
        metrics_store: Optional[TurnMetricsStore] = None,
        on_state_change: Optional[Callable[[TurnEvent], None]] = None,
        on_barge_in: Optional[Callable[[BargeInEvent], None]] = None,
        on_cancel_output: Optional[Callable[[], None]] = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.silence_timeout_s = max(1.0, float(silence_timeout_s))
        self._metrics_store = metrics_store
        self._on_state_change = on_state_change
        self._on_barge_in = on_barge_in
        self._on_cancel_output = on_cancel_output
        self._clock = clock

        self._lock = threading.RLock()
        self._state = TurnState.IDLE
        self._session_active = False
        self._session_id = ""
        self._turn_seq = 0
        self._active_token: Optional[TurnToken] = None
        self._active_metrics: Optional[TurnMetrics] = None
        self._pending_interrupted_metrics: Optional[TurnMetrics] = None
        self._pending_interrupted_start: Optional[float] = None
        self._last_activity_at = self._clock()
        self._steering_history: List[SteeringCommand] = []

    @property
    def state(self) -> TurnState:
        with self._lock:
            return self._state

    @property
    def session_active(self) -> bool:
        with self._lock:
            return self._session_active

    @property
    def active_turn_id(self) -> int:
        with self._lock:
            return self._active_token.turn_id if self._active_token else 0

    @property
    def active_token(self) -> Optional[TurnToken]:
        with self._lock:
            return self._active_token

    @property
    def active_task_id(self) -> str:
        with self._lock:
            return self._active_token.task_id if self._active_token else ""

    @property
    def session_id(self) -> str:
        with self._lock:
            return self._session_id

    @property
    def steering_history(self) -> List[SteeringCommand]:
        with self._lock:
            return list(self._steering_history)

    def is_turn_active(self, turn_id: int) -> bool:
        """True if turn_id matches the current live turn and has not been cancelled."""
        with self._lock:
            return (
                self._active_token is not None
                and self._active_token.turn_id == turn_id
                and not self._active_token.is_cancelled
            )

    def open_session(
        self,
        reason: str = "wake_word",
        language: str = "en",
        start_state: TurnState = TurnState.LISTENING,
    ) -> TurnToken:
        """Open a continuous conversation session (IDLE -> LISTENING or SPEAKING for greeting)."""
        if start_state not in (TurnState.LISTENING, TurnState.SPEAKING):
            raise VoiceSessionError(
                f"Invalid session start_state: {start_state.value}",
                details={"start_state": start_state.value},
            )
        with self._lock:
            self._session_active = True
            self._session_id = f"sess-{uuid.uuid4().hex[:10]}"
            self._steering_history.clear()
            self._last_activity_at = self._clock()
            token = self._new_turn_unlocked(language=language)
            event = self._transition_unlocked(start_state, reason=reason)
        self._emit_state(event)
        return token

    def close_session(self, reason: str = "user_exit") -> None:
        """Cancel any active turn, flush real metrics, and return to IDLE."""
        cancel_cb: Optional[Callable[[], None]] = None
        metrics_to_save: Optional[TurnMetrics] = None
        with self._lock:
            if self._active_token and not self._active_token.is_cancelled:
                self._active_token.cancel()
                cancel_cb = self._on_cancel_output
            metrics_to_save = self._finalize_metrics_unlocked(outcome=f"session_closed:{reason}")
            # Avoid polluting SQLite latency metrics with empty/unstarted session-close records
            if metrics_to_save is not None and not _has_stage_timings(metrics_to_save):
                metrics_to_save = None
            self._session_active = False
            event = self._transition_unlocked(TurnState.IDLE, reason=reason)

        if cancel_cb:
            self._safe_invoke(cancel_cb, "on_cancel_output")
        self._persist_metrics(metrics_to_save)
        self._emit_state(event)

    def start_new_turn(self, language: str = "en", reason: str = "next_turn") -> TurnToken:
        """Start the next listening turn inside an active session."""
        with self._lock:
            if not self._session_active:
                raise VoiceSessionError("Cannot start turn when session is inactive.")
            metrics_to_save = self._finalize_metrics_unlocked(outcome="completed")
            self._last_activity_at = self._clock()
            token = self._new_turn_unlocked(language=language)
            event = self._transition_unlocked(TurnState.LISTENING, reason=reason)

        self._persist_metrics(metrics_to_save)
        self._emit_state(event)
        return token

    def transition(self, target: TurnState, reason: str = "") -> TurnEvent:
        """Perform a validated state transition within the continuous session."""
        with self._lock:
            if target not in _ALLOWED_TRANSITIONS[self._state]:
                raise VoiceSessionError(
                    f"Invalid state transition: {self._state.value} -> {target.value}",
                    details={"from_state": self._state.value, "to_state": target.value},
                )
            self._last_activity_at = self._clock()
            event = self._transition_unlocked(target, reason=reason)
        self._emit_state(event)
        return event

    def record_stage_latency(self, stage: str, latency_ms: float) -> None:
        """Attach a measured stage latency (ms) to the active turn's metrics."""
        if latency_ms < 0:
            return
        with self._lock:
            if self._active_metrics is None:
                return
            if hasattr(self._active_metrics, stage):
                setattr(self._active_metrics, stage, round(float(latency_ms), 3))

    def finish_turn(self, outcome: str = "completed") -> Optional[TurnMetrics]:
        """Finalize and persist metrics for the current turn, returning to LISTENING."""
        with self._lock:
            metrics_to_save = self._finalize_metrics_unlocked(outcome=outcome)
            event: Optional[TurnEvent] = None
            if self._session_active and self._state != TurnState.IDLE:
                self._last_activity_at = self._clock()
                event = self._transition_unlocked(TurnState.LISTENING, reason=f"turn_{outcome}")

        self._persist_metrics(metrics_to_save)
        if event:
            self._emit_state(event)
        return metrics_to_save

    def handle_barge_in(
        self,
        reason: str = "user_speech",
        language: str = "en",
    ) -> BargeInEvent:
        """Interrupt active THINKING/ACTING/SPEAKING work immediately and listen for new input."""
        t0 = time.perf_counter()
        cancel_cb: Optional[Callable[[], None]] = None
        old_metrics: Optional[TurnMetrics] = None

        with self._lock:
            from_state = self._state
            old_turn_id = self._active_token.turn_id if self._active_token else 0
            old_task_id = self._active_token.task_id if self._active_token else ""
            if self._active_token:
                self._active_token.cancel()
            cancel_cb = self._on_cancel_output
            if self._active_metrics is not None:
                self._active_metrics.was_interrupted = True
            self._session_active = True
            if not self._session_id:
                self._session_id = f"sess-{uuid.uuid4().hex[:10]}"
            new_token = self._new_turn_unlocked(language=language)
            self._last_activity_at = self._clock()
            state_event = self._transition_unlocked(TurnState.LISTENING, reason=f"barge_in:{reason}")

        # Cancel TTS / downstream output immediately outside the lock to prevent deadlocks
        if cancel_cb:
            self._safe_invoke(cancel_cb, "on_cancel_output")

        stop_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        # Attach stop latency to interrupted turn metrics before saving
        with self._lock:
            old_metrics = self._last_finalized_metrics_swap(
                old_turn_id=old_turn_id,
                old_task_id=old_task_id,
                stop_ms=stop_ms,
            )

        barge_event = BargeInEvent(
            interrupted_turn_id=old_turn_id,
            new_turn_id=new_token.turn_id,
            task_id=new_token.task_id,
            from_state=from_state,
            stop_latency_ms=stop_ms,
            reason=reason,
        )

        logger.info(
            "barge_in task_id=%s interrupted_turn=%d new_turn=%d from=%s stop_ms=%.3f reason=%s",
            barge_event.task_id,
            barge_event.interrupted_turn_id,
            barge_event.new_turn_id,
            barge_event.from_state.value,
            stop_ms,
            reason,
        )

        self._persist_metrics(old_metrics)
        self._emit_state(state_event)
        if self._on_barge_in:
            self._safe_invoke(lambda: self._on_barge_in(barge_event), "on_barge_in")
        return barge_event

    def apply_steering(self, text: str) -> SteeringCommand:
        """Classify and apply a mid-task steering utterance to the live session."""
        cmd = classify_steering(text)
        with self._lock:
            if cmd.action != SteeringAction.NONE:
                self._steering_history.append(cmd)
            self._last_activity_at = self._clock()

        if cmd.action == SteeringAction.CLOSE_SESSION:
            self.close_session(reason="close_phrase")
        elif cmd.action == SteeringAction.STOP:
            self.handle_barge_in(reason="steering_stop")
        elif cmd.action in (SteeringAction.REDIRECT, SteeringAction.REORDER):
            logger.info(
                "steering_applied task_id=%s action=%s hint=%r priority=%s",
                self.active_task_id,
                cmd.action.value,
                cmd.target_hint,
                cmd.priority_index,
            )
        return cmd

    def check_timeout(self) -> bool:
        """Close the session if idle/listening exceeded silence_timeout_s. Returns True if closed."""
        with self._lock:
            if not self._session_active:
                return False
            if self._state != TurnState.LISTENING:
                return False
            elapsed = self._clock() - self._last_activity_at
            if elapsed < self.silence_timeout_s:
                return False

        self.close_session(reason="silence_timeout")
        return True

    def touch_activity(self) -> None:
        """Refresh the silence timeout timer (e.g. when partial speech arrives)."""
        with self._lock:
            self._last_activity_at = self._clock()

    def _new_turn_unlocked(self, language: str = "en") -> TurnToken:
        self._turn_seq += 1
        task_id = f"turn-{uuid.uuid4().hex[:8]}"
        token = TurnToken(
            turn_id=self._turn_seq,
            task_id=task_id,
            session_id=self._session_id,
        )
        # Preserve previous metrics if interrupted inside handle_barge_in
        self._pending_interrupted_metrics = self._active_metrics
        self._pending_interrupted_start = (
            self._active_token.started_monotonic if self._active_token else None
        )
        self._active_token = token
        self._active_metrics = TurnMetrics(
            task_id=task_id,
            turn_id=token.turn_id,
            session_id=self._session_id,
            language=language,
        )
        return token

    def _last_finalized_metrics_swap(
        self,
        *,
        old_turn_id: int,
        old_task_id: str,
        stop_ms: float,
    ) -> Optional[TurnMetrics]:
        prev = self._pending_interrupted_metrics
        started = self._pending_interrupted_start
        self._pending_interrupted_metrics = None
        self._pending_interrupted_start = None
        if prev is None or prev.turn_id != old_turn_id:
            return None
        prev.was_interrupted = True
        prev.barge_in_stop_ms = stop_ms
        prev.outcome = "interrupted"
        if started is not None:
            prev.total_turn_ms = round(max(0.0, (time.monotonic() - started) * 1000.0), 3)
        return prev

    def _finalize_metrics_unlocked(self, outcome: str) -> Optional[TurnMetrics]:
        metrics = self._active_metrics
        token = self._active_token
        self._active_metrics = None
        if metrics is None:
            return None
        if token is not None and metrics.total_turn_ms is None:
            metrics.total_turn_ms = round((time.monotonic() - token.started_monotonic) * 1000.0, 3)
        if not metrics.was_interrupted:
            metrics.outcome = outcome
        return metrics

    def _transition_unlocked(self, target: TurnState, reason: str = "") -> TurnEvent:
        prev = self._state
        self._state = target
        token = self._active_token
        return TurnEvent(
            turn_id=token.turn_id if token else 0,
            task_id=token.task_id if token else "",
            from_state=prev,
            to_state=target,
            session_active=self._session_active,
            reason=reason,
        )

    def _emit_state(self, event: TurnEvent) -> None:
        logger.debug(
            "turn_state task_id=%s turn_id=%d %s->%s active=%s reason=%s",
            event.task_id,
            event.turn_id,
            event.from_state.value,
            event.to_state.value,
            event.session_active,
            event.reason,
        )
        if self._on_state_change:
            self._safe_invoke(lambda: self._on_state_change(event), "on_state_change")

    def _persist_metrics(self, metrics: Optional[TurnMetrics]) -> None:
        if metrics is None or self._metrics_store is None:
            return
        try:
            self._metrics_store.record(metrics)
        except Exception as exc:
            logger.warning("Failed to persist turn metrics task_id=%s: %s", metrics.task_id, exc)

    @staticmethod
    def _safe_invoke(fn: Callable[[], None], label: str) -> None:
        try:
            fn()
        except Exception as exc:
            logger.warning("Callback %s raised an error: %s", label, exc)
