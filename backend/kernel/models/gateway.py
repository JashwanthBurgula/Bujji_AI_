"""Single config-driven ModelGateway interface unifying local + cloud LLM backends."""

from __future__ import annotations

from typing import Literal, Optional, Protocol

from pydantic import BaseModel, ConfigDict

from kernel.models.budget import SpendBudget
from kernel.models.router import DataSensitivity, PrivacyRouter, TierKind


class ModelRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    purpose: Literal["reader", "planner", "intent"]
    system_prompt: str
    user_prompt: str
    sensitivity: DataSensitivity = DataSensitivity.PUBLIC
    estimated_cost_usd: float = 0.001


class ModelResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str
    tier: TierKind
    model_id: str
    tokens_used: int = 0
    cost_usd: float = 0.0
    blocked_reason: str = ""


class ModelBackend(Protocol):
    def generate(self, *, model_id: str, system_prompt: str, user_prompt: str) -> tuple[str, int, float]:
        """Return (text, tokens_used, cost_usd)."""
        ...


class ModelGateway:
    """Enforces PrivacyRouter + SpendBudget on every kernel LLM call."""

    def __init__(
        self,
        *,
        router: Optional[PrivacyRouter] = None,
        budget: Optional[SpendBudget] = None,
        cloud_backend: Optional[ModelBackend] = None,
        local_backend: Optional[ModelBackend] = None,
    ) -> None:
        self.router = router or PrivacyRouter()
        self.budget = budget or SpendBudget()
        self._cloud = cloud_backend
        self._local = local_backend

    def call(self, req: ModelRequest) -> ModelResponse:
        decision = self.router.route(
            purpose=req.purpose,
            sensitivity=req.sensitivity,
            budget_available=self.budget.can_spend(req.estimated_cost_usd),
        )
        if decision.target_tier == "none":
            return ModelResponse(
                text="",
                tier="none",
                model_id="",
                blocked_reason=decision.reason,
            )

        backend = self._local if decision.target_tier == "local" else self._cloud
        if backend is None:
            return ModelResponse(
                text="",
                tier=decision.target_tier,
                model_id=decision.model_id,
                blocked_reason="backend_unavailable",
            )

        text, tokens, cost = backend.generate(
            model_id=decision.model_id,
            system_prompt=req.system_prompt,
            user_prompt=req.user_prompt,
        )
        self.budget.record(tokens=tokens, cost_usd=cost)
        return ModelResponse(
            text=text,
            tier=decision.target_tier,
            model_id=decision.model_id,
            tokens_used=tokens,
            cost_usd=cost,
        )
