"""Versioned JSON-line IPC envelope contracts."""

from __future__ import annotations

from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

PROTOCOL_VERSION = 1
MAX_MESSAGE_BYTES = 262_144

IPCOp = Literal[
    "health",
    "submit_task",
    "task_status",
    "cancel_task",
    "kill_all",
    "approval_decision",
    "undo_task",
]


class IPCRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    v: int = PROTOCOL_VERSION
    request_id: str = Field(min_length=1, max_length=128)
    token: str = Field(min_length=1, max_length=512)
    op: IPCOp
    payload: Dict[str, Any] = Field(default_factory=dict)


class IPCResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    v: int = PROTOCOL_VERSION
    request_id: str = ""
    ok: bool
    data: Dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None
