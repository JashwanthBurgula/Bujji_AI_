"""Versioned IPC and Orb bridge event contracts."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict

from pydantic import BaseModel, ConfigDict, Field


class KernelEventKind(str, Enum):
    TASK_SUBMIT = "task.submit"
    TASK_UPDATE = "task.update"
    TASK_CANCEL = "task.cancel"
    TASK_KILL = "task.kill"
    TASK_UNDO = "task.undo"
    APPROVAL_REQUEST = "approval.request"
    APPROVAL_DECISION = "approval.decision"
    EYE_STATE = "eye.state"
    HEARTBEAT = "heartbeat"
    HEALTH = "health"
    ERROR = "error"


class KernelEvent(BaseModel):
    """Canonical versioned envelope exchanged over localhost IPC and authenticated Orb WS."""

    model_config = ConfigDict(frozen=True)

    v: int = 1
    kind: KernelEventKind
    task_id: str = ""
    payload: Dict[str, Any] = Field(default_factory=dict)
    ts: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
