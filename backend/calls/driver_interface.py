"""
calls/driver_interface.py -- Abstract interface and data models for swappable Call Drivers.

Defines:
  - CallVerifierState: state machine lifecycle
  - CallResult: structured outcome of a call attempt
  - CallDriver: abstract base class for swappable call execution engines (Desktop UIA, ADB, etc.)
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Optional


class CallVerifierState(str, Enum):
    IDLE = "IDLE"
    LAUNCHED = "LAUNCHED"
    CHAT_READY = "CHAT_READY"
    BUTTON_FOUND = "BUTTON_FOUND"
    CALL_SCREEN = "CALL_SCREEN"
    RINGING = "RINGING"
    FAILED = "FAILED"


@dataclass
class CallResult:
    """Carries complete outcome, state machine verification, and diagnostics."""
    success: bool
    verified: bool
    state: CallVerifierState
    reason: str
    elapsed_time: float
    driver_name: str
    contact_name: str
    call_type: str = "voice"  # "voice" or "video"
    details: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "success": self.success,
            "verified": self.verified,
            "state": self.state.value,
            "reason": self.reason,
            "elapsed_time": round(self.elapsed_time, 2),
            "driver_name": self.driver_name,
            "contact_name": self.contact_name,
            "call_type": self.call_type,
            "details": self.details,
        }


class CallDriver(ABC):
    """Abstract swappable call execution engine."""

    @abstractmethod
    def place_call(
        self,
        contact_name: str,
        phone: Optional[str] = None,
        call_type: str = "voice",
    ) -> CallResult:
        """
        Attempts to initiate and verify a call to the specified contact.
        Must only return success=True if the call screen/ringing was verified.
        """
        pass

    @abstractmethod
    def is_available(self) -> bool:
        """Returns True if this driver's preconditions are met on the host system."""
        pass

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable driver identifier."""
        pass
