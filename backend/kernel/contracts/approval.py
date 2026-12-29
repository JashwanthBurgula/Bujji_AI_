"""Cryptographically bound Approval contracts (sha256 of exact tool + canonical args + target)."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, Literal, Mapping, Optional

from pydantic import BaseModel, ConfigDict, Field

from kernel.contracts.plan import RiskTier, Value

ApprovalMethod = Literal["orb_click", "hotkey"]
ApprovalStatus = Literal["pending", "approved", "denied", "expired", "consumed"]


def _canonicalize(obj: Any) -> Any:
    if isinstance(obj, Value):
        return {"data": obj.data.strip(), "source": obj.source}
    # Preserve taint boundary: never unwrap UntrustedText to raw string in logs/payloads;
    # bind its exact SHA-256 digest + provenance into the action hash instead.
    try:
        from security.untrusted_text import UntrustedText

        if isinstance(obj, UntrustedText):
            digest = hashlib.sha256(obj.value.encode("utf-8")).hexdigest()
            return {"untrusted": True, "provenance": obj.provenance, "sha256": digest}
    except ImportError:
        pass
    if isinstance(obj, BaseModel):
        return _canonicalize(obj.model_dump())
    if isinstance(obj, Mapping):
        return {str(k): _canonicalize(v) for k, v in sorted(obj.items(), key=lambda kv: str(kv[0]))}
    if isinstance(obj, (list, tuple)):
        return [_canonicalize(v) for v in obj]
    if isinstance(obj, str):
        return obj.strip()
    return obj


def compute_action_hash(tool: str, args: Mapping[str, Any], target: str = "") -> str:
    """Compute deterministic SHA-256 hex digest binding approval to exact action payload."""
    payload = {
        "tool": (tool or "").strip().lower(),
        "args": _canonicalize(dict(args or {})),
        "target": (target or "").strip(),
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ApprovalRequest(BaseModel):
    """Sent to the Orb Approval Card for operator sign-off."""

    model_config = ConfigDict(frozen=True)

    approval_id: str = Field(min_length=1)
    task_id: str = Field(min_length=1)
    tool: str = Field(min_length=1)
    risk: RiskTier
    summary: str = Field(min_length=1, max_length=280)
    target: str = ""
    provenance_warning: str = ""
    action_hash: str = Field(min_length=64, max_length=64)
    created_at: datetime = Field(default_factory=_utcnow)
    expires_at: datetime


class Approval(BaseModel):
    """Verified single-use approval record stored in SQLite."""

    model_config = ConfigDict(frozen=True)

    action_hash: str = Field(min_length=64, max_length=64)
    method: ApprovalMethod
    expires_at: datetime
    approved_at: datetime = Field(default_factory=_utcnow)
    consumed: bool = False

    def is_expired(self, now: Optional[datetime] = None) -> bool:
        ref = now or _utcnow()
        exp = self.expires_at if self.expires_at.tzinfo else self.expires_at.replace(tzinfo=timezone.utc)
        ref_utc = ref if ref.tzinfo else ref.replace(tzinfo=timezone.utc)
        return ref_utc >= exp


class ApprovalDecision(BaseModel):
    """Inbound signed-in Orb click / hotkey decision message."""

    model_config = ConfigDict(frozen=True)

    approval_id: str = Field(min_length=1)
    action_hash: str = Field(min_length=64, max_length=64)
    decision: Literal["approve", "deny"]
    method: ApprovalMethod = "orb_click"
    decided_at: datetime = Field(default_factory=_utcnow)
