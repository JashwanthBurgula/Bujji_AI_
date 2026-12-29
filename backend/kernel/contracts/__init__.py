"""kernel/contracts/__init__.py -- Re-exports for typed kernel contracts."""

from kernel.contracts.approval import Approval, ApprovalDecision, ApprovalRequest, compute_action_hash
from kernel.contracts.errors import (
    ApprovalRequiredError,
    InvalidStateTransitionError,
    KernelAuthError,
    KernelError,
    PolicyDeniedError,
)
from kernel.contracts.events import KernelEvent, KernelEventKind
from kernel.contracts.plan import Plan, PlanStep, RiskTier, Value, ValueSource
from kernel.contracts.screen import ScreenLevel, ScreenSnapshot
from kernel.contracts.task import (
    ALLOWED_TRANSITIONS,
    JournalEntry,
    OutboxEntry,
    OutboxStatus,
    TaskRecord,
    TaskRequest,
    TaskState,
    validate_transition,
)

__all__ = [
    "ALLOWED_TRANSITIONS",
    "Approval",
    "ApprovalDecision",
    "ApprovalRequest",
    "ApprovalRequiredError",
    "InvalidStateTransitionError",
    "JournalEntry",
    "KernelAuthError",
    "KernelError",
    "KernelEvent",
    "KernelEventKind",
    "OutboxEntry",
    "OutboxStatus",
    "Plan",
    "PlanStep",
    "PolicyDeniedError",
    "RiskTier",
    "ScreenLevel",
    "ScreenSnapshot",
    "TaskRecord",
    "TaskRequest",
    "TaskState",
    "Value",
    "ValueSource",
    "compute_action_hash",
    "validate_transition",
]
