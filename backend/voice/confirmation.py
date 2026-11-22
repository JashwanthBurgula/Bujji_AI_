"""
voice/confirmation.py -- Voice Confirmation State Manager for Bujji AI.

Phase 4A core deliverable:
Enforces two-turn voice confirmation for sensitive, moderate, or high-impact actions:
  Turn 1: Voice command -> Intent understanding -> Confirmation requested -> Spoken question
  Turn 2: Affirmative reply ("yes" / "avunu") -> Execute verified tool -> Spoken response
          Negative reply ("no" / "cancel" / "vaddu") -> Cancel action -> Spoken cancellation
          Timeout (> timeout_seconds) -> Auto-cancel -> Spoken timeout notification

Feature flag:
  `BUJJI_VOICE_CONFIRMATION_ENABLED=1` (default ON). When "0", voice confirmation is disabled
  and commands execute immediately without intercepting the user turn.
"""

from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

logger = logging.getLogger("bujji.voice.confirmation")

_AFFIRMATIVE_EN = {
    "yes", "confirm", "proceed", "sure", "do it", "yeah", "yep",
    "ok", "okay", "execute", "go ahead", "accept", "please do", "run it"
}
_AFFIRMATIVE_TE = {
    "avunu", "sare", "ha", "chesuko", "avunandi", "sare cheyi", "ok", "cheyandi"
}

_NEGATIVE_EN = {
    "no", "cancel", "stop", "abort", "don't", "do not", "never mind",
    "nope", "deny", "reject", "wait", "hold on"
}
_NEGATIVE_TE = {
    "vaddu", "oddu", "kadu", "aapu", "vaddandi", "cancel cheyi", "oddu le"
}


@dataclass
class PendingConfirmation:
    """Represents an action awaiting voice confirmation."""
    action: str
    parameters: Dict[str, Any] = field(default_factory=dict)
    question: str = ""
    language: str = "en"
    task: Optional[Any] = None
    created_at: float = field(default_factory=time.monotonic)
    timeout_seconds: float = 10.0

    @property
    def is_expired(self) -> bool:
        return (time.monotonic() - self.created_at) > self.timeout_seconds


class VoiceConfirmationManager:
    """
    Coordinates pending voice confirmation state across conversation turns.
    """

    def __init__(self, default_timeout_seconds: float = 10.0) -> None:
        self.default_timeout_seconds = default_timeout_seconds
        self._pending: Optional[PendingConfirmation] = None

    @staticmethod
    def is_enabled() -> bool:
        """Check if voice confirmation feature flag is enabled."""
        val = os.environ.get("BUJJI_VOICE_CONFIRMATION_ENABLED", "1").strip().lower()
        return val not in ("0", "false", "no", "off")

    def has_pending(self) -> bool:
        """Return True if there is an active pending confirmation (non-expired)."""
        return self._pending is not None and not self._pending.is_expired

    def get_pending(self) -> Optional[PendingConfirmation]:
        """Get the active pending confirmation, or None if expired/empty."""
        if self._pending is not None and not self._pending.is_expired:
            return self._pending
        return None

    def is_timed_out(self) -> bool:
        """Return True if a pending confirmation was present and has expired."""
        return self._pending is not None and self._pending.is_expired

    def request_confirmation(
        self,
        action: str,
        parameters: Optional[Dict[str, Any]] = None,
        question: str = "",
        task: Optional[Any] = None,
        timeout_seconds: Optional[float] = None,
        language: str = "en",
    ) -> PendingConfirmation:
        """Register a new action requiring user confirmation."""
        timeout = timeout_seconds if timeout_seconds is not None else self.default_timeout_seconds
        if not question:
            question = f"Are you sure you want to execute {action}?"

        pending = PendingConfirmation(
            action=action,
            parameters=parameters or {},
            question=question,
            language=language,
            task=task,
            created_at=time.monotonic(),
            timeout_seconds=timeout,
        )
        self._pending = pending
        logger.info(
            "[VoiceConfirmation] Awaiting confirmation: action=%r question=%r timeout=%.1fs",
            action, question, timeout,
        )
        return pending

    def is_affirmative(self, text: str, language: str = "en") -> bool:
        """Check if user utterance represents an affirmative confirmation."""
        cleaned = re.sub(r"[^\w\s]", "", text.strip().lower())
        words = set(cleaned.split())

        # Exact match or token intersection
        if cleaned in _AFFIRMATIVE_EN or cleaned in _AFFIRMATIVE_TE:
            return True
        if words & _AFFIRMATIVE_EN or words & _AFFIRMATIVE_TE:
            return True
        return False

    def is_negative(self, text: str, language: str = "en") -> bool:
        """Check if user utterance represents a rejection or cancellation."""
        cleaned = re.sub(r"[^\w\s]", "", text.strip().lower())
        words = set(cleaned.split())

        if cleaned in _NEGATIVE_EN or cleaned in _NEGATIVE_TE:
            return True
        if words & _NEGATIVE_EN or words & _NEGATIVE_TE:
            return True
        return False

    def confirm(self) -> Optional[PendingConfirmation]:
        """Confirm and retrieve the pending action, resetting the pending state."""
        pending = self.get_pending()
        self._pending = None
        return pending

    def cancel(self) -> Optional[PendingConfirmation]:
        """Cancel and retrieve the pending action, resetting the pending state."""
        pending = self._pending
        self._pending = None
        return pending

    def clear(self) -> None:
        """Clear any pending confirmation state."""
        self._pending = None


# Global singleton
voice_confirmation_manager = VoiceConfirmationManager()
