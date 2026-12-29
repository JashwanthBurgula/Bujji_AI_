"""Base contract for kernel worker roles (desktop, comms, web_schedule) — no direct peer calls."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, FrozenSet, Optional

from pydantic import BaseModel, ConfigDict, Field

from kernel.contracts.task import AgentRole, TaskRecord


class WorkerOutcome(BaseModel):
    model_config = ConfigDict(frozen=True)

    verified: bool = False
    summary: str = ""
    evidence: Dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None
    needs_reconcile: bool = False


class KernelWorker(ABC):
    """Abstract worker scoped strictly to its own allowlisted tools."""

    role: AgentRole
    allowed_tools: FrozenSet[str] = frozenset()

    @abstractmethod
    async def run_task(self, task: TaskRecord) -> WorkerOutcome:
        """Execute one assigned task via PolicyEngine + Outbox + Verifier."""
