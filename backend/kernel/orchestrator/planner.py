"""Planner (NO raw untrusted text): builds allowlisted Plans with policy-assigned RiskTiers."""

from __future__ import annotations

import json
import re
from typing import Dict, List, Optional, Sequence

from kernel.contracts.errors import PolicyDeniedError
from kernel.contracts.plan import Plan, PlanStep, Value
from kernel.models.gateway import ModelGateway, ModelRequest
from kernel.models.router import DataSensitivity
from kernel.policy.engine import PolicyEngine


class KernelPlanner:
    """Builds immutable allowlisted plans from trusted user intent ONLY."""

    def __init__(
        self,
        *,
        policy: Optional[PolicyEngine] = None,
        gateway: Optional[ModelGateway] = None,
    ) -> None:
        self.policy = policy or PolicyEngine()
        self._gateway = gateway

    def build_plan(
        self,
        *,
        task_id: str,
        user_intent: str,
        allowlisted_tools: Sequence[str],
        extracted_fields: Optional[Dict[str, Value]] = None,
    ) -> Plan:
        """Produce a Plan locked strictly to allowlisted_tools with deterministic policy risks."""
        allow_set = [t.strip().lower() for t in allowlisted_tools if t.strip()]
        allow_frozen = frozenset(allow_set)
        if not allow_set:
            raise PolicyDeniedError("Planner invoked with empty allowlisted_tools.")

        raw_steps = self._draft_steps(user_intent, allow_set, extracted_fields or {})
        validated: List[PlanStep] = []
        for idx, item in enumerate(raw_steps, start=1):
            tool = str(item.get("tool") or "").strip().lower()
            if tool not in allow_frozen:
                raise PolicyDeniedError(
                    f"Planner attempted non-allowlisted tool '{tool}'.",
                    details={"tool": tool, "allowlisted": allow_set},
                )
            args_dict: Dict[str, Value] = {}
            for k, v in dict(item.get("args") or {}).items():
                if isinstance(v, Value):
                    args_dict[str(k)] = v
                elif isinstance(v, dict) and "data" in v:
                    args_dict[str(k)] = Value(data=str(v["data"]), source=v.get("source", "user"))
                else:
                    args_dict[str(k)] = Value(data=str(v), source="user")
            target = str(item.get("target") or "")
            # PolicyEngine ALWAYS assigns risk; any LLM-supplied risk field is discarded.
            effective_risk, _reason, _warn = self.policy.resolve_risk(tool, args_dict, target)
            validated.append(
                PlanStep(
                    step_id=f"{task_id}-s{idx}",
                    tool=tool,
                    args=args_dict,
                    target=target,
                    risk=effective_risk,
                    verify=str(item.get("verify") or ""),
                    undo=item.get("undo"),
                    timeout_s=float(item.get("timeout_s") or 30.0),
                    idempotent=bool(item.get("idempotent", False)),
                )
            )

        return Plan(
            task_id=task_id,
            allowlisted_tools=allow_set,
            steps=validated,
        )

    def _draft_steps(
        self,
        user_intent: str,
        allowlisted_tools: List[str],
        extracted_fields: Dict[str, Value],
    ) -> List[dict]:
        # Deterministic fast planning avoids unnecessary LLM calls for common intents.
        low = (user_intent or "").lower()
        steps: List[dict] = []
        if ("mail" in low or "email" in low or "gmail" in low) and "gmail.search" in allowlisted_tools:
            steps.append({"tool": "gmail.search", "args": {"query": user_intent}, "verify": "messages_returned", "idempotent": True})
        if "draft" in low and "gmail.draft" in allowlisted_tools:
            args: dict = {"body": Value(data=user_intent, source="user")}
            if "sender" in extracted_fields:
                args["to"] = extracted_fields["sender"]
            steps.append({"tool": "gmail.draft", "args": args, "verify": "draft_id_present", "idempotent": False})
        if "calendar" in low or "meeting" in low:
            if any(w in low for w in ("add", "create", "schedule", "book")) and "calendar.create" in allowlisted_tools:
                ev_args: dict = {"title": Value(data=user_intent, source="user")}
                if "date" in extracted_fields:
                    ev_args["date"] = extracted_fields["date"]
                steps.append({"tool": "calendar.create", "args": ev_args, "verify": "event_id_present", "idempotent": False})
            elif "calendar.list" in allowlisted_tools:
                steps.append({"tool": "calendar.list", "args": {}, "verify": "events_returned", "idempotent": True})
        if steps:
            return steps

        if self._gateway is None:
            return []

        prompt = (
            f"User intent: {user_intent}\n"
            f"Allowed tools: {allowlisted_tools}\n"
            f"Return JSON array of step objects with keys: tool, args, target, verify."
        )
        resp = self._gateway.call(
            ModelRequest(
                purpose="planner",
                system_prompt="Produce strictly valid JSON array of plan steps using ONLY allowed tools.",
                user_prompt=prompt,
                sensitivity=DataSensitivity.PUBLIC,
            )
        )
        if resp.blocked_reason or not resp.text:
            return []
        try:
            m = re.search(r"\[.*\]", resp.text, flags=re.DOTALL)
            parsed = json.loads(m.group(0) if m else resp.text)
            return parsed if isinstance(parsed, list) else []
        except Exception:
            return []
