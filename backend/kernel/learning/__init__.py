"""Eval-gated self-learning: reward journal, mistake lessons, and safe skill proposals (K7)."""

from kernel.learning.eval_gate import EvalCase, EvalGateResult, ProposalEvalGate
from kernel.learning.proposals import (
    LearningProposal,
    ProposalKind,
    RewardAndProposalEngine,
    RewardEntry,
)

__all__ = [
    "EvalCase",
    "EvalGateResult",
    "LearningProposal",
    "ProposalEvalGate",
    "ProposalKind",
    "RewardAndProposalEngine",
    "RewardEntry",
]
