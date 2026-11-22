"""Call domain types."""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

BUJJI_INTRO = (
    "Hello, I am Bujji AI Assistant of Jashwanth. "
    "You can tell me anything, so I will share it with Jashwanth when he is free."
)


class CallState(str, Enum):
    IDLE = "IDLE"
    INCOMING = "INCOMING"
    RINGING = "RINGING"
    ANSWERING = "ANSWERING"
    ACTIVE = "ACTIVE"
    ENDING = "ENDING"
    ENDED = "ENDED"
    REJECTED = "REJECTED"
    FAILED = "FAILED"


@dataclass
class CallInfo:
    call_id: str
    state: CallState = CallState.IDLE
    caller_id: Optional[str] = None
    caller_name: Optional[str] = None
    platform: str = "unknown"
    extra: dict = field(default_factory=dict)
