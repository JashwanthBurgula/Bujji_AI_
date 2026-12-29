"""Typed error hierarchy for Bujji Agent Kernel (inherits core.errors.BujjiError)."""

from __future__ import annotations

from typing import Any, Dict, Optional

from core.errors import BujjiError, ErrorCode


class KernelError(BujjiError):
    """Base error for kernel contracts, policy, storage, and IPC."""

    def __init__(
        self,
        message: str,
        *,
        code: ErrorCode = ErrorCode.UNEXPECTED_ERROR,
        recoverable: bool = True,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(
            code=code,
            message=message,
            recoverable=recoverable,
            details=details or {},
        )


class PolicyDeniedError(KernelError):
    """Raised when the deterministic policy engine blocks an action."""

    def __init__(self, message: str, *, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(
            message,
            code=ErrorCode.SECURITY_VIOLATION,
            recoverable=False,
            details=details,
        )


class ApprovalRequiredError(KernelError):
    """Raised when a HIGH_IMPACT action lacks a valid, unexpired Orb click/hotkey approval."""

    def __init__(
        self,
        message: str,
        *,
        action_hash: str,
        tool: str,
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        merged = dict(details or {})
        merged["action_hash"] = action_hash
        merged["tool"] = tool
        super().__init__(
            message,
            code=ErrorCode.CONFIRMATION_DENIED,
            recoverable=True,
            details=merged,
        )


class InvalidStateTransitionError(KernelError):
    """Raised when attempting an illegal TaskState transition."""

    def __init__(self, from_state: str, to_state: str) -> None:
        super().__init__(
            f"Illegal task state transition: {from_state} -> {to_state}",
            code=ErrorCode.INVALID_ARGUMENTS,
            recoverable=False,
            details={"from_state": from_state, "to_state": to_state},
        )


class KernelAuthError(KernelError):
    """Raised when IPC or Orb authentication / Origin check fails."""

    def __init__(self, message: str, *, details: Optional[Dict[str, Any]] = None) -> None:
        super().__init__(
            message,
            code=ErrorCode.SECURITY_VIOLATION,
            recoverable=False,
            details=details,
        )
