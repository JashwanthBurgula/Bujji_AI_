"""Privacy router ensuring personal/email/screen content never touches an unpaid free tier."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict

TierKind = Literal["none", "local", "cloud_paid", "cloud_free"]


class DataSensitivity(str, Enum):
    PUBLIC = "public"
    PERSONAL = "personal"  # Email, calendar, contacts, screen text, local files


class RouteDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    target_tier: TierKind
    model_id: str
    reason: str


class PrivacyRouter:
    """Routes model calls based on sensitivity, cloud tier, offline state, and spend budget."""

    def __init__(
        self,
        *,
        primary_light: str = "gemini-3.1-flash-lite",
        primary_planner: str = "gemini-3.1-flash-lite",
        local_fallback: str = "qwen2.5:3b",
        cloud_is_paid_tier: bool = False,
        offline: bool = False,
    ) -> None:
        self.primary_light = primary_light
        self.primary_planner = primary_planner
        self.local_fallback = local_fallback
        self.cloud_is_paid_tier = cloud_is_paid_tier
        self.offline = offline

    def route(
        self,
        *,
        purpose: Literal["reader", "planner", "intent"],
        sensitivity: DataSensitivity = DataSensitivity.PUBLIC,
        budget_available: bool = True,
    ) -> RouteDecision:
        if self.offline:
            if purpose == "planner":
                # Small local models are weak at multi-step planning; restrict offline to deterministic/skills.
                return RouteDecision(target_tier="none", model_id="", reason="offline_no_cloud_planner")
            return RouteDecision(target_tier="local", model_id=self.local_fallback, reason="offline_local")

        if not budget_available:
            return RouteDecision(target_tier="local", model_id=self.local_fallback, reason="daily_budget_exhausted")

        # Hard privacy invariant: personal content (mail/screen/contacts) NEVER goes to unpaid free tier.
        if sensitivity == DataSensitivity.PERSONAL and not self.cloud_is_paid_tier:
            return RouteDecision(
                target_tier="local",
                model_id=self.local_fallback,
                reason="personal_data_blocked_from_free_tier",
            )

        tier: TierKind = "cloud_paid" if self.cloud_is_paid_tier else "cloud_free"
        model_id = self.primary_planner if purpose == "planner" else self.primary_light
        return RouteDecision(target_tier=tier, model_id=model_id, reason=f"{purpose}_{tier}")
