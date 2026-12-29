"""Report-only Remote Call Channel (K8): remote callers can NEVER trigger any write action."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from pydantic import BaseModel, ConfigDict

from kernel.policy.engine import PolicyContext, PolicyEngine, PolicyVerdict
from kernel.supervisor.board import TaskBoard
from kernel.supervisor.report import format_task_report


class RemoteCallResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    allowed: bool
    spoken_reply: str
    reason: str
    wrote_anything: bool = False


ReadHandlerFn = Callable[[str], str]


class RemoteReportChannel:
    """Strict read-and-report interface for inbound phone/WhatsApp remote calls."""

    def __init__(
        self,
        *,
        board: TaskBoard,
        policy: PolicyEngine,
        safe_handlers: Optional[Dict[str, ReadHandlerFn]] = None,
    ) -> None:
        self.board = board
        self.policy = policy
        self._safe_handlers: Dict[str, ReadHandlerFn] = dict(safe_handlers or {})

    def get_status_report(self, limit: int = 10) -> RemoteCallResponse:
        recent = self.board.db.list_tasks(limit=limit)
        report = format_task_report(recent)
        return RemoteCallResponse(allowed=True, spoken_reply=report, reason="status_report_safe", wrote_anything=False)

    def handle_request(self, *, tool: str, args: Optional[Dict[str, Any]] = None, raw_text: str = "") -> RemoteCallResponse:
        """Evaluate every remote request under channel='remote_call'; DENY all non-SAFE tools."""
        clean_args = dict(args or {})
        ctx = PolicyContext(channel="remote_call", raw_text=raw_text)
        decision = self.policy.evaluate(tool, clean_args, raw_text[:120], ctx=ctx, approval=None)
        if decision.verdict != PolicyVerdict.ALLOW:
            return RemoteCallResponse(
                allowed=False,
                spoken_reply="Remote calls are read-only. I queued nothing and made no changes.",
                reason=decision.reason,
                wrote_anything=False,
            )

        handler = self._safe_handlers.get(tool.strip().lower())
        if handler is None:
            return RemoteCallResponse(
                allowed=True,
                spoken_reply=self.get_status_report().spoken_reply,
                reason="safe_status_fallback",
                wrote_anything=False,
            )
        return RemoteCallResponse(
            allowed=True,
            spoken_reply=str(handler(raw_text)),
            reason="safe_read_allowed",
            wrote_anything=False,
        )
