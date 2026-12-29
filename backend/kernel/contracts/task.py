"""Task board, outbox, and journal contracts (unified §7 + §16 state machine)."""

from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

from kernel.contracts.errors import InvalidStateTransitionError


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TaskState(str, Enum):
    QUEUED = "QUEUED"
    PLANNING = "PLANNING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    DONE = "DONE"
    PAUSED = "PAUSED"
    CANCELLED = "CANCELLED"
    FAILED = "FAILED"
    NEEDS_RECONCILE = "NEEDS_RECONCILE"


TERMINAL_STATES: frozenset[TaskState] = frozenset({
    TaskState.DONE,
    TaskState.CANCELLED,
    TaskState.FAILED,
})

ALLOWED_TRANSITIONS: Dict[TaskState, frozenset[TaskState]] = {
    TaskState.QUEUED: frozenset({
        TaskState.PLANNING, TaskState.AWAITING_APPROVAL, TaskState.EXECUTING,
        TaskState.PAUSED, TaskState.CANCELLED, TaskState.FAILED,
    }),
    TaskState.PLANNING: frozenset({
        TaskState.AWAITING_APPROVAL, TaskState.EXECUTING, TaskState.DONE,
        TaskState.PAUSED, TaskState.CANCELLED, TaskState.FAILED,
    }),
    TaskState.AWAITING_APPROVAL: frozenset({
        TaskState.EXECUTING, TaskState.PAUSED, TaskState.CANCELLED, TaskState.FAILED,
    }),
    TaskState.EXECUTING: frozenset({
        TaskState.VERIFYING, TaskState.AWAITING_APPROVAL, TaskState.DONE,
        TaskState.PAUSED, TaskState.CANCELLED, TaskState.FAILED, TaskState.NEEDS_RECONCILE,
    }),
    TaskState.VERIFYING: frozenset({
        TaskState.DONE, TaskState.EXECUTING, TaskState.PLANNING,
        TaskState.PAUSED, TaskState.CANCELLED, TaskState.FAILED, TaskState.NEEDS_RECONCILE,
    }),
    TaskState.PAUSED: frozenset({
        TaskState.PLANNING, TaskState.AWAITING_APPROVAL, TaskState.EXECUTING,
        TaskState.VERIFYING, TaskState.CANCELLED, TaskState.FAILED, TaskState.NEEDS_RECONCILE,
    }),
    TaskState.NEEDS_RECONCILE: frozenset({
        TaskState.VERIFYING, TaskState.DONE, TaskState.CANCELLED, TaskState.FAILED,
    }),
    TaskState.DONE: frozenset(),
    TaskState.CANCELLED: frozenset(),
    TaskState.FAILED: frozenset(),
}


def validate_transition(from_state: TaskState, to_state: TaskState) -> None:
    """Enforce legal transitions; raise InvalidStateTransitionError otherwise."""
    if to_state not in ALLOWED_TRANSITIONS.get(from_state, frozenset()):
        raise InvalidStateTransitionError(from_state.value, to_state.value)


class OutboxStatus(str, Enum):
    PENDING = "PENDING"
    DISPATCHED = "DISPATCHED"
    CONFIRMED = "CONFIRMED"
    FAILED = "FAILED"
    NEEDS_RECONCILE = "NEEDS_RECONCILE"


AgentRole = Literal["main", "desktop", "comms", "web_schedule"]
OriginChannel = Literal["voice", "orb_text", "schedule", "remote_call", "api"]


class TaskRequest(BaseModel):
    """Unified request submitted by voice core, Orb text input, scheduler, or remote channel."""

    model_config = ConfigDict(frozen=True)

    task_id: str = Field(min_length=1)
    utterance: str = Field(min_length=1)
    origin: OriginChannel = "voice"
    owner_role: AgentRole = "main"
    depends_on: List[str] = Field(default_factory=list)
    metadata: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_utcnow)


class TaskRecord(BaseModel):
    """Persisted row in SQLite task_board."""

    task_id: str
    parent_task_id: Optional[str] = None
    owner_role: AgentRole = "main"
    origin: OriginChannel = "voice"
    utterance: str
    state: TaskState = TaskState.QUEUED
    depends_on: List[str] = Field(default_factory=list)
    step_count: int = 0
    replan_count: int = 0
    result_summary: str = ""
    evidence: Dict[str, Any] = Field(default_factory=dict)
    error: str = ""
    heartbeat_at: datetime = Field(default_factory=_utcnow)
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)


class OutboxEntry(BaseModel):
    """Write-ahead outbox entry preventing duplicate external side effects on crash."""

    idempotency_key: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    tool: str = Field(min_length=1)
    action_hash: str = Field(min_length=64, max_length=64)
    payload: Dict[str, Any] = Field(default_factory=dict)
    status: OutboxStatus = OutboxStatus.PENDING
    external_ref: str = ""
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)


class JournalEntry(BaseModel):
    """Append-only audit and undo metadata record."""

    entry_id: Optional[int] = None
    task_id: str
    event_type: str
    tool: str = ""
    action_hash: str = ""
    summary: str = ""
    undo_ref: Optional[str] = None
    data: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=_utcnow)
