"""Unified KernelScheduler: scheduled & event-triggered jobs submitted strictly as SAFE-only TaskRequests."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from kernel.contracts.plan import Plan, PlanStep, Value
from kernel.contracts.task import TaskRequest, TaskState
from kernel.orchestrator.executor import KernelExecutor
from kernel.policy.engine import PolicyContext, PolicyEngine, PolicyVerdict
from kernel.supervisor.assign import assign_role
from kernel.supervisor.board import TaskBoard


class ScheduledJob(BaseModel):
    model_config = ConfigDict(frozen=True)

    job_id: str
    trigger: str  # cron / interval / event:<name>
    utterance: str
    tool: str
    args: Dict[str, str] = Field(default_factory=dict)
    target: str = ""
    verify: str = ""
    idempotent: bool = True


class ScheduleRunOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    job_id: str
    task_id: str
    status: str  # executed_safe | queued_for_owner | failed
    final_state: str
    reason: str = ""
    executed_tools: List[str] = Field(default_factory=list)


class KernelScheduler:
    """Runs unattended scheduled/event jobs under channel='schedule' (strictly SAFE-only)."""

    def __init__(
        self,
        *,
        board: TaskBoard,
        policy: PolicyEngine,
        executor: KernelExecutor,
    ) -> None:
        self.board = board
        self.policy = policy
        self.executor = executor
        self._jobs: Dict[str, ScheduledJob] = {}
        self._event_hooks: Dict[str, List[str]] = {}

    def register_job(self, job: ScheduledJob) -> None:
        self._jobs[job.job_id] = job
        if job.trigger.startswith("event:"):
            ev_name = job.trigger.split(":", 1)[1].strip().lower()
            self._event_hooks.setdefault(ev_name, []).append(job.job_id)

    def run_job(self, job_id: str, *, now: Optional[datetime] = None) -> ScheduleRunOutcome:
        job = self._jobs.get(job_id)
        if job is None:
            return ScheduleRunOutcome(
                job_id=job_id,
                task_id="",
                status="failed",
                final_state=TaskState.FAILED.value,
                reason="unknown_job",
            )
        _ = now or datetime.now(timezone.utc)
        task_id = f"sch-{uuid.uuid4().hex[:10]}"
        req = TaskRequest(
            task_id=task_id,
            utterance=job.utterance,
            origin="schedule",
            owner_role=assign_role(job.utterance),
            metadata={"job_id": job.job_id, "trigger": job.trigger},
        )
        self.board.submit(req)

        args_val = {k: Value(data=v, source="system") for k, v in job.args.items()}
        ctx = PolicyContext(channel="schedule", raw_text=job.utterance)
        preview = self.policy.evaluate(job.tool, args_val, job.target, ctx=ctx)

        if preview.verdict != PolicyVerdict.ALLOW:
            # Unattended jobs NEVER execute writes or non-SAFE actions; queue cleanly for owner.
            self.board.transition(
                task_id,
                TaskState.PAUSED,
                result_summary=f"Queued for owner approval ({preview.effective_risk.value}): {job.tool}",
                error=preview.reason,
            )
            return ScheduleRunOutcome(
                job_id=job.job_id,
                task_id=task_id,
                status="queued_for_owner",
                final_state=TaskState.PAUSED.value,
                reason=preview.reason,
            )

        plan = Plan(
            task_id=task_id,
            allowlisted_tools=[job.tool],
            steps=[
                PlanStep(
                    step_id=f"{task_id}-s1",
                    tool=job.tool,
                    args=args_val,
                    target=job.target,
                    risk=preview.effective_risk,
                    verify=job.verify,
                    idempotent=job.idempotent,
                )
            ],
        )
        res = self.executor.run_plan(plan, ctx=ctx)
        return ScheduleRunOutcome(
            job_id=job.job_id,
            task_id=task_id,
            status="executed_safe" if res.final_state == TaskState.DONE else "failed",
            final_state=res.final_state.value,
            executed_tools=res.executed_tools,
            reason=res.error,
        )

    def fire_event(self, event_name: str, *, payload_filter: Optional[Callable[[ScheduledJob], bool]] = None) -> List[ScheduleRunOutcome]:
        """Trigger every job subscribed to event:<event_name> under strict SAFE-only rules."""
        job_ids = list(self._event_hooks.get((event_name or "").strip().lower(), ()))
        outcomes: List[ScheduleRunOutcome] = []
        for jid in job_ids:
            job = self._jobs[jid]
            if payload_filter is not None and not payload_filter(job):
                continue
            outcomes.append(self.run_job(jid))
        return outcomes
