"""Standalone fail-closed pre-dispatch guard imported by Voice Core seams.

CRITICAL: This module NEVER requires the Agent Kernel process to be running.
It loads config/tool_policy.json directly and checks SQLite approvals read/consume
when present. With BUJJI_KERNEL_GUARD=false (default), check_tool_guard() is a no-op.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Optional

logger = logging.getLogger("bujji.kernel_bridge.guard")


def is_guard_enabled() -> bool:
    """Return True only when BUJJI_KERNEL_GUARD is explicitly enabled."""
    return os.environ.get("BUJJI_KERNEL_GUARD", "false").strip().lower() in {
        "1", "true", "yes", "on",
    }


@dataclass(frozen=True)
class GuardResult:
    allowed: bool
    verdict: str
    effective_risk: str
    action_hash: str
    reason: str
    spoken_message: str = ""
    provenance_warning: str = ""


class KernelGuard:
    """Standalone deterministic guard backed by config/tool_policy.json + optional KernelDB."""

    def __init__(
        self,
        *,
        policy_path: Optional[Path | str] = None,
        db_path: Optional[Path | str] = None,
    ) -> None:
        from kernel.policy.engine import PolicyEngine

        self._policy = PolicyEngine(policy_path=policy_path)
        self._db_path = Path(db_path) if db_path else None

    def _consume_approval_if_db_present(self, action_hash: str):
        try:
            from kernel.storage.db import KernelDB, default_kernel_db_path

            target_db = self._db_path or default_kernel_db_path()
            if not target_db.exists():
                return None
            db = KernelDB(db_path=target_db)
            try:
                return db.consume_valid_approval(action_hash)
            finally:
                db.close()
        except Exception as exc:
            logger.error("[KernelGuard] Approval DB read failed (%s); failing closed.", exc)
            return None

    def _peek_approval_if_db_present(self, action_hash: str):
        try:
            from kernel.storage.db import KernelDB, default_kernel_db_path

            target_db = self._db_path or default_kernel_db_path()
            if not target_db.exists():
                return None
            db = KernelDB(db_path=target_db)
            try:
                return db.peek_valid_approval(action_hash)
            finally:
                db.close()
        except Exception as exc:
            logger.error("[KernelGuard] Approval DB peek failed (%s); failing closed.", exc)
            return None

    def _is_recipient_verified(self, recipient: str, channel: str = "whatsapp") -> bool:
        if not recipient:
            return False
        try:
            from kernel.storage.db import KernelDB, default_kernel_db_path

            target_db = self._db_path or default_kernel_db_path()
            if not target_db.exists():
                return False
            db = KernelDB(db_path=target_db)
            try:
                return db.is_recipient_verified(recipient, channel=channel)
            finally:
                db.close()
        except Exception:
            return False

    def check(
        self,
        tool: str,
        args: Optional[Mapping[str, Any]] = None,
        *,
        target: str = "",
        raw_text: str = "",
        channel: str = "voice",
        recipient: str = "",
        recipient_verified: Optional[bool] = None,
        workspace_path: str = "",
        untrusted_origin: bool = False,
        consume_approval: bool = True,
    ) -> GuardResult:
        """Evaluate whether a tool invocation may proceed. Fails closed on any error."""
        try:
            from kernel.contracts.approval import compute_action_hash
            from kernel.policy.engine import PolicyContext, PolicyVerdict

            clean_args = dict(args or {})
            verified = (
                recipient_verified
                if recipient_verified is not None
                else self._is_recipient_verified(recipient or target)
            )
            ctx = PolicyContext(
                channel=channel,
                recipient_verified=verified,
                workspace_path=workspace_path,
                raw_text=raw_text,
                untrusted_origin=untrusted_origin,
            )
            action_hash = compute_action_hash(tool, clean_args, target)
            # First evaluate without consuming so SAFE/ALLOW paths never touch SQLite.
            preview = self._policy.evaluate(tool, clean_args, target, ctx=ctx, approval=None)
            if preview.verdict == PolicyVerdict.ALLOW:
                return GuardResult(
                    allowed=True,
                    verdict=preview.verdict.value,
                    effective_risk=preview.effective_risk.value,
                    action_hash=action_hash,
                    reason=preview.reason,
                    provenance_warning=preview.provenance_warning,
                )

            if preview.verdict == PolicyVerdict.REQUIRE_ORB_CLICK:
                approval = (
                    self._consume_approval_if_db_present(action_hash)
                    if consume_approval
                    else self._peek_approval_if_db_present(action_hash)
                )
                decision = self._policy.evaluate(tool, clean_args, target, ctx=ctx, approval=approval)
                if decision.verdict == PolicyVerdict.ALLOW:
                    return GuardResult(
                        allowed=True,
                        verdict=decision.verdict.value,
                        effective_risk=decision.effective_risk.value,
                        action_hash=action_hash,
                        reason=decision.reason,
                        provenance_warning=decision.provenance_warning,
                    )
                msg = (
                    f"Blocked by safety policy: please click Approve on the Orb to run {tool}."
                )
                logger.warning(
                    "[KernelGuard] BLOCKED tool=%s risk=%s reason=%s hash=%s",
                    tool,
                    decision.effective_risk.value,
                    decision.reason,
                    action_hash[:12],
                )
                return GuardResult(
                    allowed=False,
                    verdict=decision.verdict.value,
                    effective_risk=decision.effective_risk.value,
                    action_hash=action_hash,
                    reason=decision.reason,
                    spoken_message=msg,
                    provenance_warning=decision.provenance_warning,
                )

            if preview.verdict == PolicyVerdict.DENY:
                msg = f"Blocked by safety policy: {tool} is not permitted on this channel."
                logger.warning(
                    "[KernelGuard] DENIED tool=%s channel=%s reason=%s",
                    tool,
                    channel,
                    preview.reason,
                )
                return GuardResult(
                    allowed=False,
                    verdict=preview.verdict.value,
                    effective_risk=preview.effective_risk.value,
                    action_hash=action_hash,
                    reason=preview.reason,
                    spoken_message=msg,
                    provenance_warning=preview.provenance_warning,
                )

            # ASK_VOICE: allowed through to existing voice confirmation flow.
            return GuardResult(
                allowed=True,
                verdict=preview.verdict.value,
                effective_risk=preview.effective_risk.value,
                action_hash=action_hash,
                reason=preview.reason,
                provenance_warning=preview.provenance_warning,
            )
        except Exception as exc:
            logger.error("[KernelGuard] Exception evaluating tool=%s (%s); failing closed.", tool, exc)
            return GuardResult(
                allowed=False,
                verdict="DENY",
                effective_risk="HIGH_IMPACT",
                action_hash="",
                reason=f"guard_exception:{exc}",
                spoken_message="Blocked by safety policy due to a guard error.",
            )


_DEFAULT_GUARD: Optional[KernelGuard] = None


def get_default_guard() -> KernelGuard:
    global _DEFAULT_GUARD
    if _DEFAULT_GUARD is None:
        _DEFAULT_GUARD = KernelGuard()
    return _DEFAULT_GUARD


def check_tool_guard(
    tool: str,
    args: Optional[Mapping[str, Any]] = None,
    *,
    target: str = "",
    raw_text: str = "",
    channel: str = "voice",
    recipient: str = "",
    recipient_verified: Optional[bool] = None,
    workspace_path: str = "",
    untrusted_origin: bool = False,
) -> Optional[GuardResult]:
    """Returns None when BUJJI_KERNEL_GUARD=false (zero change), else a GuardResult."""
    if not is_guard_enabled():
        return None
    return get_default_guard().check(
        tool,
        args,
        target=target,
        raw_text=raw_text,
        channel=channel,
        recipient=recipient,
        recipient_verified=recipient_verified,
        workspace_path=workspace_path,
        untrusted_origin=untrusted_origin,
    )
