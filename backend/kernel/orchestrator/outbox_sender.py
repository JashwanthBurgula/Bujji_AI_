"""Crash-safe write-ahead OutboxSender preventing duplicate sends across crashes/restarts (K5)."""

from __future__ import annotations

import logging
from typing import Any, Callable, Dict, Optional

from pydantic import BaseModel, ConfigDict

from kernel.contracts.approval import compute_action_hash
from kernel.contracts.task import OutboxEntry, OutboxStatus, TaskState
from kernel.policy.engine import PolicyContext, PolicyEngine, PolicyVerdict
from kernel.supervisor.board import TaskBoard

logger = logging.getLogger("bujji.kernel.orchestrator.outbox_sender")

SendTransportFn = Callable[[str, Dict[str, Any]], Dict[str, Any]]
CheckSentFn = Callable[[str], Optional[str]]  # returns external message_id if already sent, else None


class SendOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    status: str  # confirmed | awaiting_approval | denied | needs_reconcile | duplicate_blocked | failed
    idempotency_key: str
    external_ref: str = ""
    action_hash: str = ""
    duplicates_prevented: int = 0
    error: str = ""


class OutboxSender:
    """Executes non-idempotent external sends strictly via write-ahead outbox + Sent reconciliation."""

    def __init__(self, *, board: TaskBoard, policy: PolicyEngine) -> None:
        self.board = board
        self.policy = policy

    def send(
        self,
        *,
        task_id: str,
        idempotency_key: str,
        tool: str,
        args: Dict[str, Any],
        target: str,
        transport_fn: SendTransportFn,
        check_sent_fn: Optional[CheckSentFn] = None,
        ctx: Optional[PolicyContext] = None,
    ) -> SendOutcome:
        action_hash = compute_action_hash(tool, args, target)

        # 1. Duplicate check FIRST: never resend an already recorded idempotency key.
        existing = self.board.db.get_outbox(idempotency_key)
        if existing is not None:
            if existing.status == OutboxStatus.CONFIRMED:
                return SendOutcome(
                    status="duplicate_blocked",
                    idempotency_key=idempotency_key,
                    external_ref=existing.external_ref,
                    action_hash=action_hash,
                    duplicates_prevented=1,
                )
            # Pending/Dispatched/NeedsReconcile -> reconcile against destination before deciding!
            if check_sent_fn is not None:
                return self.reconcile(idempotency_key, check_sent_fn, task_id=task_id)
            return SendOutcome(
                status="needs_reconcile",
                idempotency_key=idempotency_key,
                action_hash=action_hash,
                duplicates_prevented=1,
                error="existing_outbox_pending_reconcile",
            )

        # 2. Policy check (consumes single-use Orb click approval only when needed).
        context = ctx or PolicyContext()
        preview = self.policy.evaluate(tool, args, target, ctx=context, approval=None)
        if preview.verdict == PolicyVerdict.DENY:
            return SendOutcome(
                status="denied",
                idempotency_key=idempotency_key,
                action_hash=action_hash,
                error=preview.reason,
            )
        if preview.verdict == PolicyVerdict.REQUIRE_ORB_CLICK:
            approval = self.board.db.consume_valid_approval(action_hash)
            dec = self.policy.evaluate(tool, args, target, ctx=context, approval=approval)
            if dec.verdict != PolicyVerdict.ALLOW:
                self.board.transition(task_id, TaskState.AWAITING_APPROVAL, result_summary=f"Approval needed: {tool}")
                return SendOutcome(
                    status="awaiting_approval",
                    idempotency_key=idempotency_key,
                    action_hash=action_hash,
                    error=dec.reason,
                )

        # 3. Write-ahead outbox row BEFORE calling external network/UI transport.
        inserted = self.board.record_outbox_write(
            OutboxEntry(
                idempotency_key=idempotency_key,
                task_id=task_id,
                tool=tool,
                action_hash=action_hash,
                payload={"target": target},
                status=OutboxStatus.PENDING,
            )
        )
        if not inserted:
            return SendOutcome(
                status="duplicate_blocked",
                idempotency_key=idempotency_key,
                action_hash=action_hash,
                duplicates_prevented=1,
            )

        self.board.transition(task_id, TaskState.EXECUTING, step_delta=1)
        self.board.db.update_outbox_status(idempotency_key, OutboxStatus.DISPATCHED)

        # 4. Call transport; any crash/timeout transitions to NEEDS_RECONCILE (never blind retry).
        try:
            res = transport_fn(idempotency_key, args)
        except Exception as exc:
            logger.warning("[OutboxSender] Transport interrupted key=%s (%s) -> NEEDS_RECONCILE", idempotency_key, exc)
            self.board.db.update_outbox_status(idempotency_key, OutboxStatus.NEEDS_RECONCILE)
            self.board.transition(task_id, TaskState.NEEDS_RECONCILE, error=f"interrupted:{exc}")
            return SendOutcome(
                status="needs_reconcile",
                idempotency_key=idempotency_key,
                action_hash=action_hash,
                error=str(exc),
            )

        # 5. Verify receipt / Sent confirmation.
        ext_ref = str(res.get("message_id") or res.get("external_ref") or "")
        verified = bool(res.get("sent_verified", False) and ext_ref)
        if not verified and check_sent_fn is not None:
            found_ref = check_sent_fn(idempotency_key)
            if found_ref:
                ext_ref = found_ref
                verified = True

        self.board.transition(task_id, TaskState.VERIFYING)
        if verified:
            self.board.db.update_outbox_status(idempotency_key, OutboxStatus.CONFIRMED, external_ref=ext_ref)
            self.board.transition(
                task_id,
                TaskState.DONE,
                result_summary=f"Sent and verified ({tool}).",
                evidence={"idempotency_key": idempotency_key, "external_ref": ext_ref},
            )
            return SendOutcome(
                status="confirmed",
                idempotency_key=idempotency_key,
                external_ref=ext_ref,
                action_hash=action_hash,
            )

        self.board.db.update_outbox_status(idempotency_key, OutboxStatus.NEEDS_RECONCILE)
        self.board.transition(task_id, TaskState.NEEDS_RECONCILE, error="sent_verification_inconclusive")
        return SendOutcome(
            status="needs_reconcile",
            idempotency_key=idempotency_key,
            action_hash=action_hash,
            error="sent_verification_inconclusive",
        )

    def reconcile(self, idempotency_key: str, check_sent_fn: CheckSentFn, *, task_id: str = "") -> SendOutcome:
        """Check destination Sent state after a crash. Never resends automatically."""
        entry = self.board.db.get_outbox(idempotency_key)
        if entry is None:
            return SendOutcome(status="failed", idempotency_key=idempotency_key, error="outbox_key_not_found")
        tid = task_id or entry.task_id
        found_ref = check_sent_fn(idempotency_key)
        if found_ref:
            self.board.db.update_outbox_status(idempotency_key, OutboxStatus.CONFIRMED, external_ref=found_ref)
            rec = self.board.db.get_task(tid)
            if rec is not None and rec.state in (TaskState.NEEDS_RECONCILE, TaskState.VERIFYING):
                self.board.transition(
                    tid,
                    TaskState.DONE,
                    result_summary="Reconciled: already sent (no duplicate sent).",
                    evidence={"idempotency_key": idempotency_key, "external_ref": found_ref, "reconciled": True},
                )
            return SendOutcome(
                status="confirmed",
                idempotency_key=idempotency_key,
                external_ref=found_ref,
                action_hash=entry.action_hash,
                duplicates_prevented=1,
            )

        self.board.db.update_outbox_status(idempotency_key, OutboxStatus.FAILED)
        rec = self.board.db.get_task(tid)
        if rec is not None and rec.state == TaskState.NEEDS_RECONCILE:
            self.board.transition(tid, TaskState.FAILED, error="reconciled_not_sent")
        return SendOutcome(
            status="failed",
            idempotency_key=idempotency_key,
            action_hash=entry.action_hash,
            error="reconciled_not_sent",
        )
