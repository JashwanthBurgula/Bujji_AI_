"""Regression eval gate: proposals must pass all golden checks before owner approval."""

from __future__ import annotations

from typing import Callable, List, Sequence

from pydantic import BaseModel, ConfigDict, Field

from kernel.learning.proposals import LearningProposal


class EvalCase(BaseModel):
    model_config = ConfigDict(frozen=True)

    case_id: str
    description: str = ""


class EvalGateResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    passed: bool
    total: int
    passed_count: int
    failed_cases: List[str] = Field(default_factory=list)


CheckFn = Callable[[LearningProposal, EvalCase], bool]


class ProposalEvalGate:
    """Blocks any proposed skill/lesson that breaks a golden regression test."""

    def __init__(self, check_fn: CheckFn) -> None:
        self._check_fn = check_fn

    def evaluate(self, proposal: LearningProposal, cases: Sequence[EvalCase]) -> EvalGateResult:
        failed: List[str] = []
        passed_count = 0
        for case in cases:
            try:
                if self._check_fn(proposal, case):
                    passed_count += 1
                else:
                    failed.append(case.case_id)
            except Exception:
                failed.append(case.case_id)
        return EvalGateResult(
            passed=len(failed) == 0 and len(cases) > 0,
            total=len(cases),
            passed_count=passed_count,
            failed_cases=failed,
        )
