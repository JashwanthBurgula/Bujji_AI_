"""Pure-code PolicyEngine implementing Decision B + Dual-LLM provenance escalation."""

from __future__ import annotations

import os
import re
from enum import Enum
from pathlib import Path
from typing import Any, Mapping, Optional

from pydantic import BaseModel, ConfigDict

from kernel.contracts.approval import Approval, compute_action_hash
from kernel.contracts.plan import PlanStep, RiskTier
from kernel.policy.provenance import inspect_provenance, is_path_within_workspaces
from kernel.policy.tiers import ToolPolicyConfig, load_tool_policy


class PolicyVerdict(str, Enum):
    ALLOW = "ALLOW"
    ASK_VOICE = "ASK_VOICE"
    REQUIRE_ORB_CLICK = "REQUIRE_ORB_CLICK"
    DENY = "DENY"


class PolicyContext(BaseModel):
    model_config = ConfigDict(frozen=True)

    channel: str = "voice"  # voice | orb_text | schedule | remote_call | api
    recipient_verified: bool = False
    chat_header_verified: bool = False
    workspace_path: str = ""
    raw_text: str = ""
    confirm_comms: Optional[bool] = None
    untrusted_origin: bool = False


class PolicyDecision(BaseModel):
    model_config = ConfigDict(frozen=True)

    verdict: PolicyVerdict
    effective_risk: RiskTier
    action_hash: str
    reason: str
    provenance_warning: str = ""
    requires_click: bool = False


def _read_confirm_comms(override: Optional[bool]) -> bool:
    if override is not None:
        return override
    return os.environ.get("BUJJI_CONFIRM_COMMS", "true").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _keyword_hit(text: str, keywords: list[str]) -> Optional[str]:
    if not text:
        return None
    low = text.lower()
    for kw in keywords:
        kw_low = kw.strip().lower()
        if not kw_low:
            continue
        if " " in kw_low or "/" in kw_low or "-" in kw_low:
            if kw_low in low:
                return kw
        elif re.search(rf"\b{re.escape(kw_low)}\b", low):
            return kw
    return None


class PolicyEngine:
    """Deterministic allow / ask / require-Orb-click / deny evaluator."""

    def __init__(self, policy: Optional[ToolPolicyConfig] = None, policy_path: Optional[Path | str] = None) -> None:
        self.policy = policy if policy is not None else load_tool_policy(policy_path)

    def resolve_risk(
        self,
        tool: str,
        args: Mapping[str, Any],
        target: str = "",
        ctx: Optional[PolicyContext] = None,
    ) -> tuple[RiskTier, str, str]:
        """Compute effective RiskTier (LLM risk fields are completely ignored)."""
        context = ctx or PolicyContext()
        tool_key = (tool or "").strip().lower()
        entry = self.policy.tools.get(tool_key)
        if entry is None:
            return RiskTier.HIGH_IMPACT, f"unknown_tool:{tool_key}", ""

        risk = entry.risk
        reasons = [f"registry:{tool_key}={risk.value}"]
        prov_warning = ""

        # 1. Inspect raw utterance keywords for multi-purpose legacy ToolRouter handlers.
        text_to_scan = " ".join(p for p in (context.raw_text, target) if p).strip()
        if entry.inspect_keywords and text_to_scan:
            hi_kw = _keyword_hit(text_to_scan, self.policy.high_impact_keywords)
            if hi_kw:
                risk = RiskTier.HIGH_IMPACT
                reasons.append(f"high_impact_kw:{hi_kw}")
            elif risk == RiskTier.SAFE and _keyword_hit(text_to_scan, self.policy.comms_keywords):
                risk = RiskTier.VERIFIED_COMMS
                reasons.append("comms_kw")

        # 2. Shell / path outside trusted workspace -> HIGH_IMPACT.
        if context.workspace_path and not is_path_within_workspaces(
            context.workspace_path, self.policy.trusted_workspaces
        ):
            risk = RiskTier.HIGH_IMPACT
            reasons.append("outside_trusted_workspace")

        # 3. Provenance escalation (Dual LLM / CaMeL rule).
        prov = inspect_provenance(args)
        if context.untrusted_origin or prov.sensitive_untrusted_keys:
            risk = RiskTier.HIGH_IMPACT
            src_label = ", ".join(prov.sources) if prov.sources else "untrusted"
            keys_label = ", ".join(prov.sensitive_untrusted_keys) if prov.sensitive_untrusted_keys else "input"
            prov_warning = f"Derived from untrusted source ({src_label}): {keys_label}"
            reasons.append("untrusted_provenance_escalation")

        return risk, ";".join(reasons), prov_warning

    def evaluate(
        self,
        tool: str,
        args: Mapping[str, Any],
        target: str = "",
        *,
        ctx: Optional[PolicyContext] = None,
        approval: Optional[Approval] = None,
    ) -> PolicyDecision:
        """Evaluate tool call deterministically against policy, provenance, and approval hash."""
        context = ctx or PolicyContext()
        tool_key = (tool or "").strip().lower()
        action_hash = compute_action_hash(tool_key, args, target)

        # Unknown tools fail closed (DENY).
        if tool_key not in self.policy.tools:
            return PolicyDecision(
                verdict=PolicyVerdict.DENY,
                effective_risk=RiskTier.HIGH_IMPACT,
                action_hash=action_hash,
                reason=f"unknown_tool_denied:{tool_key}",
                requires_click=False,
            )

        effective_risk, reason, prov_warning = self.resolve_risk(tool_key, args, target, context)

        # Remote calls and unattended schedules are strictly read-only for writes.
        if context.channel in ("remote_call", "schedule"):
            if effective_risk != RiskTier.SAFE:
                return PolicyDecision(
                    verdict=PolicyVerdict.DENY,
                    effective_risk=effective_risk,
                    action_hash=action_hash,
                    reason=f"{context.channel}_write_denied;{reason}",
                    provenance_warning=prov_warning,
                    requires_click=False,
                )
            return PolicyDecision(
                verdict=PolicyVerdict.ALLOW,
                effective_risk=RiskTier.SAFE,
                action_hash=action_hash,
                reason=f"{context.channel}_safe_allowed;{reason}",
                provenance_warning=prov_warning,
            )

        if effective_risk == RiskTier.SAFE:
            return PolicyDecision(
                verdict=PolicyVerdict.ALLOW,
                effective_risk=RiskTier.SAFE,
                action_hash=action_hash,
                reason=reason,
                provenance_warning=prov_warning,
            )

        if effective_risk == RiskTier.MODERATE:
            return PolicyDecision(
                verdict=PolicyVerdict.ASK_VOICE,
                effective_risk=RiskTier.MODERATE,
                action_hash=action_hash,
                reason=reason,
                provenance_warning=prov_warning,
            )

        if effective_risk == RiskTier.VERIFIED_COMMS:
            # First-time / unverified recipients OR strict config -> escalate to HIGH_IMPACT Orb click.
            if self.policy.verified_comms_require_click or not context.recipient_verified:
                return self._check_click_approval(
                    action_hash=action_hash,
                    approval=approval,
                    effective_risk=RiskTier.HIGH_IMPACT,
                    reason=f"unverified_or_strict_comms;{reason}",
                    prov_warning=prov_warning,
                )
            # Decision B: previously verified canonical contact + Rule B check.
            if _read_confirm_comms(context.confirm_comms):
                return PolicyDecision(
                    verdict=PolicyVerdict.ASK_VOICE,
                    effective_risk=RiskTier.VERIFIED_COMMS,
                    action_hash=action_hash,
                    reason=f"verified_comms_confirm_flag_on;{reason}",
                    provenance_warning=prov_warning,
                )
            return PolicyDecision(
                verdict=PolicyVerdict.ALLOW,
                effective_risk=RiskTier.VERIFIED_COMMS,
                action_hash=action_hash,
                reason=f"decision_b_verified_comms_allowed;{reason}",
                provenance_warning=prov_warning,
            )

        # HIGH_IMPACT always requires unexpired, unconsumed Orb click/hotkey bound to exact action_hash.
        return self._check_click_approval(
            action_hash=action_hash,
            approval=approval,
            effective_risk=RiskTier.HIGH_IMPACT,
            reason=reason,
            prov_warning=prov_warning,
        )

    def evaluate_step(
        self,
        step: PlanStep,
        *,
        ctx: Optional[PolicyContext] = None,
        approval: Optional[Approval] = None,
    ) -> PolicyDecision:
        return self.evaluate(step.tool, step.args, step.target, ctx=ctx, approval=approval)

    @staticmethod
    def _check_click_approval(
        *,
        action_hash: str,
        approval: Optional[Approval],
        effective_risk: RiskTier,
        reason: str,
        prov_warning: str,
    ) -> PolicyDecision:
        if (
            approval is not None
            and not approval.consumed
            and not approval.is_expired()
            and approval.action_hash == action_hash
            and approval.method in ("orb_click", "hotkey")
        ):
            return PolicyDecision(
                verdict=PolicyVerdict.ALLOW,
                effective_risk=effective_risk,
                action_hash=action_hash,
                reason=f"approved:{approval.method};{reason}",
                provenance_warning=prov_warning,
                requires_click=False,
            )
        suffix = "missing_approval"
        if approval is not None:
            if approval.consumed:
                suffix = "approval_already_consumed"
            elif approval.is_expired():
                suffix = "approval_expired"
            elif approval.action_hash != action_hash:
                suffix = "approval_hash_mismatch"
        return PolicyDecision(
            verdict=PolicyVerdict.REQUIRE_ORB_CLICK,
            effective_risk=effective_risk,
            action_hash=action_hash,
            reason=f"{suffix};{reason}",
            provenance_warning=prov_warning,
            requires_click=True,
        )
