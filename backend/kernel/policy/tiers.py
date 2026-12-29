"""Load canonical tool policy from config/tool_policy.json (single source of truth)."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from kernel.contracts.plan import RiskTier

logger = logging.getLogger("bujji.kernel.policy.tiers")


class ToolPolicyEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    risk: RiskTier
    network: List[str] = Field(default_factory=list)
    idempotent: bool = False
    inspect_keywords: bool = False


class ToolPolicyConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: int = 1
    profile: str = "decision_b_balanced"
    approval_ttl_seconds: int = Field(default=60, ge=5, le=300)
    verified_comms_require_click: bool = False
    trusted_workspaces: List[str] = Field(default_factory=list)
    high_impact_keywords: List[str] = Field(default_factory=list)
    comms_keywords: List[str] = Field(default_factory=list)
    tools: Dict[str, ToolPolicyEntry] = Field(default_factory=dict)
    unknown_tool_default: str = "DENY"


def default_policy_path() -> Path:
    return Path(__file__).resolve().parents[3] / "config" / "tool_policy.json"


def load_tool_policy(path: Optional[Path | str] = None) -> ToolPolicyConfig:
    """Load and validate config/tool_policy.json. Fail-closed minimal config if unreadable."""
    p = Path(path) if path else default_policy_path()
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
        return ToolPolicyConfig.model_validate(raw)
    except Exception as exc:
        logger.error("[Policy] Failed to load %s (%s); failing closed to DENY-unknown.", p, exc)
        return ToolPolicyConfig(
            profile="fail_closed_fallback",
            verified_comms_require_click=True,
            unknown_tool_default="DENY",
        )
