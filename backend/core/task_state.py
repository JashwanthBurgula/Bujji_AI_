"""
backend/core/task_state.py -- Adapter and re-export for unified TaskState.

Single Source of Truth is backend/brain/task_state.py.
This module re-exports all task state symbols for backwards compatibility
with Phase 1 core modules and tests.
"""
from __future__ import annotations

from brain.task_state import (
    TaskStatus,
    TaskType,
    ErrorCode,
    RiskLevel,
    TaskStep,
    TaskState,
    PHONE_PATTERN,
    QUOTED_TEXT_PATTERN,
    sanitize_for_storage,
    TaskOutcomeStore,
)

__all__ = [
    "TaskStatus",
    "TaskType",
    "ErrorCode",
    "RiskLevel",
    "TaskStep",
    "TaskState",
    "PHONE_PATTERN",
    "QUOTED_TEXT_PATTERN",
    "sanitize_for_storage",
    "TaskOutcomeStore",
]
