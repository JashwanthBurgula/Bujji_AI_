"""Named postcondition verifier ('receipt or it did not happen')."""

from __future__ import annotations

from typing import Any, Callable, Dict

from pydantic import BaseModel, ConfigDict, Field


class VerifyResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    passed: bool
    evidence: Dict[str, Any] = Field(default_factory=dict)
    reason: str = ""


PostconditionFn = Callable[[Dict[str, Any]], VerifyResult]


class ActionVerifier:
    """Registry of deterministic postcondition checkers executed after every step."""

    def __init__(self) -> None:
        self._checks: Dict[str, PostconditionFn] = {
            "draft_id_present": lambda out: VerifyResult(
                passed=bool(out.get("draft_id")),
                evidence={"draft_id": out.get("draft_id", "")},
                reason="draft_id_verified" if out.get("draft_id") else "missing_draft_id",
            ),
            "event_id_present": lambda out: VerifyResult(
                passed=bool(out.get("event_id")),
                evidence={"event_id": out.get("event_id", "")},
                reason="event_id_verified" if out.get("event_id") else "missing_event_id",
            ),
            "messages_returned": lambda out: VerifyResult(
                passed=isinstance(out.get("messages"), list),
                evidence={"count": len(out.get("messages", [])) if isinstance(out.get("messages"), list) else 0},
                reason="messages_list_verified" if isinstance(out.get("messages"), list) else "missing_messages_list",
            ),
            "events_returned": lambda out: VerifyResult(
                passed=isinstance(out.get("events"), list),
                evidence={"count": len(out.get("events", [])) if isinstance(out.get("events"), list) else 0},
                reason="events_list_verified" if isinstance(out.get("events"), list) else "missing_events_list",
            ),
            "message_id_in_sent": lambda out: VerifyResult(
                passed=bool(out.get("sent_verified") and out.get("message_id")),
                evidence={"message_id": out.get("message_id", ""), "sent_verified": bool(out.get("sent_verified"))},
                reason="sent_verified" if (out.get("sent_verified") and out.get("message_id")) else "sent_not_verified",
            ),
        }

    def register(self, name: str, fn: PostconditionFn) -> None:
        self._checks[name] = fn

    def verify(self, postcondition: str, output: Dict[str, Any]) -> VerifyResult:
        if not postcondition:
            return VerifyResult(passed=bool(output.get("ok", True)), evidence={"ok": bool(output.get("ok", True))}, reason="default_ok")
        fn = self._checks.get(postcondition)
        if fn is None:
            return VerifyResult(passed=False, reason=f"unknown_postcondition:{postcondition}")
        return fn(output)
