"""
voice/steering.py -- K2 live steering (stop / change / continue) and hard partial-action gate.

Hard invariant (K2 exit gate):
  NO tool or side-effecting action may execute before a FINAL transcript arrives.
  Streaming partials may ONLY update the Orb live transcript pill and compute
  read-only prefetch hints.
"""

from __future__ import annotations

import logging
import re
import time
from enum import Enum
from typing import Callable, Optional

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger("bujji.voice.steering")

_STOP_RE = re.compile(
    r"^(?:bujji[\s,]+)?(?:stop|cancel|abort|never\s*mind|forget\s+it|quit\s+that|"
    r"hold\s+on|wait|aapu|aapandi|vaddu|oddu|raddhu)(?:\s+(?:that|it|now|please|bujji))?[.!?,]*$",
    re.IGNORECASE,
)

_CONTINUE_RE = re.compile(
    r"^(?:bujji[\s,]+)?(?:continue|resume|go\s+on|keep\s+going|carry\s+on|proceed|"
    r"finish\s+(?:it|that)|mundhuku\s+vellu|cheppu|malli\s+cheppu)(?:\s+(?:please|bujji))?[.!?,]*$",
    re.IGNORECASE,
)

_CHANGE_RE = re.compile(
    r"^(?:bujji[\s,]+)?(?:no[\s,]+(?:actually|instead|wait)?|actually[\s,]+|"
    r"instead[\s,]+|change\s+(?:it|that)\s+to|make\s+(?:it|that)|switch\s+to|not\s+that[\s,]+)"
    r"[\s,.:-]*(?P<replacement>.+?)[.!?,]*$",
    re.IGNORECASE,
)


class SteeringAction(str, Enum):
    NONE = "none"
    STOP = "stop"
    CHANGE = "change"
    CONTINUE = "continue"


class SteeringDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: SteeringAction
    original_text: str
    replacement_text: str = ""
    stop_latency_ms: Optional[float] = Field(default=None, ge=0.0)
    reason: str = ""


def classify_steering(text: str) -> SteeringDecision:
    """Deterministically classify a final utterance as STOP, CHANGE, CONTINUE, or NONE."""
    cleaned = (text or "").strip()
    if not cleaned:
        return SteeringDecision(action=SteeringAction.NONE, original_text="", reason="empty")

    if _STOP_RE.match(cleaned):
        return SteeringDecision(
            action=SteeringAction.STOP,
            original_text=cleaned,
            reason="matched_stop_command",
        )

    if _CONTINUE_RE.match(cleaned):
        return SteeringDecision(
            action=SteeringAction.CONTINUE,
            original_text=cleaned,
            reason="matched_continue_command",
        )

    m = _CHANGE_RE.match(cleaned)
    if m:
        repl = (m.group("replacement") or "").strip()
        if repl:
            return SteeringDecision(
                action=SteeringAction.CHANGE,
                original_text=cleaned,
                replacement_text=repl,
                reason="matched_change_command",
            )

    return SteeringDecision(action=SteeringAction.NONE, original_text=cleaned, reason="normal_utterance")


class PartialActionGate:
    """Guarantees zero action execution from streaming partials; records finalization timing."""

    def __init__(self) -> None:
        self.blocked_partial_actions: int = 0
        self.partials_seen: int = 0
        self.finals_accepted: int = 0
        self._last_partial: str = ""
        self._active_turn_id: int = -1

    def reset_turn(self, turn_id: int) -> None:
        self._active_turn_id = turn_id
        self._last_partial = ""

    def record_partial(self, text: str, *, turn_id: Optional[int] = None) -> None:
        """Store latest partial for UI/prefetch ONLY (never marks command ready to run)."""
        if turn_id is not None and turn_id != self._active_turn_id:
            self.reset_turn(turn_id)
        cleaned = (text or "").strip()
        if cleaned:
            self._last_partial = cleaned
            self.partials_seen += 1

    def allow_action_for_partial(self, _text: str) -> bool:
        """Hard gate: always returns False so no partial transcript can ever trigger a tool."""
        self.blocked_partial_actions += 1
        logger.debug("[PartialActionGate] Blocked premature action attempt on partial transcript.")
        return False

    def finalize(self, final_text: str) -> str:
        """Accept a finalized transcript as eligible for routing/execution."""
        cleaned = (final_text or "").strip()
        if cleaned:
            self.finals_accepted += 1
        self._last_partial = ""
        return cleaned

    @property
    def last_partial(self) -> str:
        return self._last_partial


def measure_stop_dispatch(cancel_fn: Callable[[], None]) -> float:
    """Execute cancel_fn synchronously and return measured stop-to-cancel latency in ms."""
    t0 = time.perf_counter()
    cancel_fn()
    return round((time.perf_counter() - t0) * 1000.0, 3)
