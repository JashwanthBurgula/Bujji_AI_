"""Replay approved skills through the exact same PolicyEngine + Outbox + Verifier (zero LLM)."""

from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from kernel.contracts.plan import Plan, PlanStep, Value
from kernel.contracts.task import TaskRequest, TaskState
from kernel.orchestrator.executor import KernelExecutor
from kernel.policy.engine import PolicyContext
from kernel.skills.store import SkillStatus, SkillStore


class SkillReplayResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    replayed: bool
    skill_id: str
    final_state: str = ""
    executed_tools: List[str] = Field(default_factory=list)
    used_llm: bool = False
    reason: str = ""


class SkillReplayer:
    """Executes ONLY approved skills, strictly through PolicyEngine and ActionVerifier."""

    def __init__(self, *, store: SkillStore, executor: KernelExecutor) -> None:
        self.store = store
        self.executor = executor

    def replay(
        self,
        *,
        skill_id: str,
        task_id: str,
        params: Optional[Dict[str, str]] = None,
        ctx: Optional[PolicyContext] = None,
    ) -> SkillReplayResult:
        skill = self.store.get(skill_id)
        if skill is None:
            return SkillReplayResult(replayed=False, skill_id=skill_id, reason="skill_not_found")
        if skill.status != SkillStatus.APPROVED:
            return SkillReplayResult(
                replayed=False,
                skill_id=skill_id,
                reason=f"skill_not_approved:{skill.status.value}",
            )

        param_map = params or {}
        steps: List[PlanStep] = []
        for idx, raw_step in enumerate(skill.steps, start=1):
            tool = str(raw_step.get("tool") or "").strip().lower()
            raw_args = dict(raw_step.get("args") or {})
            bound_args: Dict[str, Value] = {}
            for k, v in raw_args.items():
                text = str(v)
                for pk, pv in param_map.items():
                    text = text.replace("{" + pk + "}", pv)
                bound_args[str(k)] = Value(data=text, source="user")
            target = str(raw_step.get("target") or "")
            for pk, pv in param_map.items():
                target = target.replace("{" + pk + "}", pv)
            eff_risk, _r, _w = self.executor.policy.resolve_risk(tool, bound_args, target, ctx)
            steps.append(
                PlanStep(
                    step_id=f"{task_id}-sk{idx}",
                    tool=tool,
                    args=bound_args,
                    target=target,
                    risk=eff_risk,
                    verify=str(raw_step.get("verify") or ""),
                    idempotent=bool(raw_step.get("idempotent", False)),
                )
            )

        self.executor.board.submit(TaskRequest(task_id=task_id, utterance=f"skill:{skill.name}", owner_role="main"))
        plan = Plan(task_id=task_id, allowlisted_tools=skill.allowlisted_tools, steps=steps)
        res = self.executor.run_plan(plan, ctx=ctx)

        if res.final_state == TaskState.DONE:
            self.store.record_outcome(skill_id, success=True)
            return SkillReplayResult(
                replayed=True,
                skill_id=skill_id,
                final_state=res.final_state.value,
                executed_tools=res.executed_tools,
                used_llm=False,
                reason="ok",
            )
        if res.final_state == TaskState.FAILED:
            self.store.record_outcome(skill_id, success=False)
        return SkillReplayResult(
            replayed=res.final_state == TaskState.AWAITING_APPROVAL,
            skill_id=skill_id,
            final_state=res.final_state.value,
            executed_tools=res.executed_tools,
            used_llm=False,
            reason=res.error or res.final_state.value.lower(),
        )
