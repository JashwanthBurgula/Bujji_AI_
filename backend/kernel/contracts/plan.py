"""Typed planning contracts with strict provenance tracking (Dual LLM / CaMeL style)."""

from __future__ import annotations

from enum import Enum
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

ValueSource = Literal["user", "contacts", "reader", "screen", "web", "system"]
UNTRUSTED_SOURCES: frozenset[str] = frozenset({"reader", "screen", "web"})


class RiskTier(str, Enum):
    """Canonical risk tier assigned exclusively by deterministic policy code (never by an LLM)."""

    SAFE = "SAFE"
    MODERATE = "MODERATE"
    VERIFIED_COMMS = "VERIFIED_COMMS"
    HIGH_IMPACT = "HIGH_IMPACT"


class Value(BaseModel):
    """Every argument crossing the Planner/Policy/Executor boundary carries its provenance label."""

    model_config = ConfigDict(frozen=True)

    data: str
    source: ValueSource = "user"
    provenance_detail: str = ""

    @property
    def is_untrusted(self) -> bool:
        return self.source in UNTRUSTED_SOURCES


class PlanStep(BaseModel):
    """One atomic, verifiable action in a task plan."""

    model_config = ConfigDict(frozen=True)

    schema_version: int = 1
    step_id: str = Field(min_length=1)
    tool: str = Field(min_length=1)
    args: Dict[str, Value] = Field(default_factory=dict)
    target: str = ""
    risk: RiskTier = RiskTier.HIGH_IMPACT  # Fail-closed default; overwritten by PolicyEngine
    verify: str = ""
    undo: Optional[str] = None
    timeout_s: float = Field(default=30.0, gt=0.0, le=300.0)
    idempotent: bool = False


class Plan(BaseModel):
    """Immutable allowlisted plan produced for a task."""

    model_config = ConfigDict(frozen=True)

    schema_version: int = 1
    task_id: str = Field(min_length=1)
    allowlisted_tools: List[str] = Field(default_factory=list)
    steps: List[PlanStep] = Field(default_factory=list)
    replan_count: int = Field(default=0, ge=0, le=1)
