"""KernelExecutor: runs validated Plans step-by-step through PolicyEngine, Outbox, Verifier, and TaskBoard."""

from __future__ import annotations

import threading
import uuid
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from kernel.contracts.approval import compute_action_hash
from kernel.contracts.plan import Plan, PlanStep
from kernel.contracts.task import OutboxEntry, OutboxStatus, TaskState
from kernel.orchestrator.verifier import ActionVerifier
from kernel.policy.engine import PolicyContext, PolicyEngine, PolicyVerdict
from kernel.supervisor.board import TaskBoard

ToolExecutorFn = Callable[[PlanStep], Dict[str, Any]]


class ExecutionResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    task_id: str
    final_state: TaskState
    executed_tools: List[str] = Field(default_factory=list)
    awaiting_action_hash: str = ""
    evidence: Dict[str, Any] = Field(default_factory=dict)
    error: str = ""


class KernelExecutor:
    """Executes immutable Plans strictly within allowlist, policy, outbox, and verification rules."""

    def __init__(
        self,
        *,
        board: TaskBoard,
        policy: PolicyEngine,
        verifier: Optional[ActionVerifier] = None,
        tools: Optional[Dict[str, ToolExecutorFn]] = None,
        max_steps: int = 10,
    ) -> None:
        self.board = board
        self.policy = policy
        self.verifier = verifier or ActionVerifier()
        self.tools: Dict[str, ToolExecutorFn] = dict(tools or {})
        self.max_steps = max_steps

    def run_plan(
        self,
        plan: Plan,
        *,
        ctx: Optional[PolicyContext] = None,
        cancel_event: Optional[threading.Event] = None,
    ) -> ExecutionResult:
        context = ctx or PolicyContext()
        allow_set = frozenset(t.lower() for t in plan.allowlisted_tools)
        executed: List[str] = []
        collected_evidence: Dict[str, Any] = {}

        if len(plan.steps) > self.max_steps:
            self.board.transition(plan.task_id, TaskState.FAILED, error="step_limit_exceeded")
            return ExecutionResult(task_id=plan.task_id, final_state=TaskState.FAILED, error="step_limit_exceeded")

        for step in plan.steps:
            if cancel_event is not None and cancel_event.is_set():
                self.board.transition(plan.task_id, TaskState.CANCELLED, error="cancelled_between_steps")
                return ExecutionResult(task_id=plan.task_id, final_state=TaskState.CANCELLED, executed_tools=executed)

            if step.tool.lower() not in allow_set:
                self.board.transition(plan.task_id, TaskState.FAILED, error=f"tool_not_allowlisted:{step.tool}")
                return ExecutionResult(
                    task_id=plan.task_id,
                    final_state=TaskState.FAILED,
                    executed_tools=executed,
                    error=f"tool_not_allowlisted:{step.tool}",
                )

            action_hash = compute_action_hash(step.tool, step.args, step.target)
            approval = self.board.db.consume_valid_approval(action_hash)
            decision = self.policy.evaluate_step(step, ctx=context, approval=approval)

            if decision.verdict == PolicyVerdict.REQUIRE_ORB_CLICK:
                self.board.transition(
                    plan.task_id,
                    TaskState.AWAITING_APPROVAL,
                    result_summary=f"Waiting for Orb approval: {step.tool}",
                )
                return ExecutionResult(
                    task_id=plan.task_id,
                    final_state=TaskState.AWAITING_APPROVAL,
                    executed_tools=executed,
                    awaiting_action_hash=decision.action_hash,
                )

            if decision.verdict == PolicyVerdict.DENY:
                self.board.transition(plan.task_id, TaskState.FAILED, error=decision.reason)
                return ExecutionResult(
                    task_id=plan.task_id,
                    final_state=TaskState.FAILED,
                    executed_tools=executed,
                    error=decision.reason,
                )

            handler = self.tools.get(step.tool)
            if handler is None:
                self.board.transition(plan.task_id, TaskState.FAILED, error=f"missing_adapter:{step.tool}")
                return ExecutionResult(
                    task_id=plan.task_id,
                    final_state=TaskState.FAILED,
                    executed_tools=executed,
                    error=f"missing_adapter:{step.tool}",
                )

            # Write-ahead outbox for non-idempotent external writes.
            idem_key = f"{plan.task_id}:{step.step_id}:{action_hash[:12]}"
            if not step.idempotent:
                inserted = self.board.record_outbox_write(
                    OutboxEntry(
                        idempotency_key=idem_key,
                        task_id=plan.task_id,
                        tool=step.tool,
                        action_hash=action_hash,
                        payload={"step_id": step.step_id},
                        status=OutboxStatus.PENDING,
                    )
                )
                if not inserted:
                    # Already written earlier — never blind-retry!
                    self.board.transition(plan.task_id, TaskState.NEEDS_RECONCILE, error="duplicate_outbox_key")
                    return ExecutionResult(
                        task_id=plan.task_id,
                        final_state=TaskState.NEEDS_RECONCILE,
                        executed_tools=executed,
                        error="duplicate_outbox_key",
                    )

            self.board.transition(plan.task_id, TaskState.EXECUTING, step_delta=1)
            try:
                out = handler(step)
            except Exception as exc:
                if not step.idempotent:
                    self.board.db.update_outbox_status(idem_key, OutboxStatus.NEEDS_RECONCILE)
                    self.board.transition(plan.task_id, TaskState.NEEDS_RECONCILE, error=f"adapter_error:{exc}")
                    return ExecutionResult(
                        task_id=plan.task_id,
                        final_state=TaskState.NEEDS_RECONCILE,
                        executed_tools=executed,
                        error=str(exc),
                    )
                self.board.transition(plan.task_id, TaskState.FAILED, error=f"adapter_error:{exc}")
                return ExecutionResult(
                    task_id=plan.task_id,
                    final_state=TaskState.FAILED,
                    executed_tools=executed,
                    error=str(exc),
                )

            executed.append(step.tool)
            self.board.transition(plan.task_id, TaskState.VERIFYING)
            v = self.verifier.verify(step.verify, out)
            if not v.passed:
                if not step.idempotent:
                    self.board.db.update_outbox_status(idem_key, OutboxStatus.FAILED)
                self.board.transition(plan.task_id, TaskState.FAILED, error=f"verify_failed:{v.reason}", evidence=v.evidence)
                return ExecutionResult(
                    task_id=plan.task_id,
                    final_state=TaskState.FAILED,
                    executed_tools=executed,
                    evidence=v.evidence,
                    error=v.reason,
                )

            if not step.idempotent:
                ext_ref = str(out.get("draft_id") or out.get("event_id") or out.get("message_id") or uuid.uuid4().hex[:8])
                self.board.db.update_outbox_status(idem_key, OutboxStatus.CONFIRMED, external_ref=ext_ref)
            collected_evidence[step.step_id] = v.evidence

        self.board.transition(plan.task_id, TaskState.DONE, result_summary=f"Completed {len(executed)} step(s).", evidence=collected_evidence)
        return ExecutionResult(
            task_id=plan.task_id,
            final_state=TaskState.DONE,
            executed_tools=executed,
            evidence=collected_evidence,
        )
