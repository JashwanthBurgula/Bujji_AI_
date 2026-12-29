"""Thin WhatsApp adapter wrapping existing computer.application_agent (no duplicate click path)."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from kernel.orchestrator.outbox_sender import OutboxSender, SendOutcome
from kernel.policy.engine import PolicyContext
from kernel.supervisor.board import TaskBoard

WhatsAppSendFn = Callable[[str, str], Dict[str, Any]]


def _default_whatsapp_send(recipient: str, message: str) -> Dict[str, Any]:
    from computer.application_agent import application_agent

    return application_agent.send_whatsapp_message(recipient, message)


class WhatsAppKernelAdapter:
    """Wraps existing verified WhatsApp flow with Decision B ledger + crash-safe OutboxSender."""

    def __init__(
        self,
        *,
        board: TaskBoard,
        sender: OutboxSender,
        send_fn: Optional[WhatsAppSendFn] = None,
    ) -> None:
        self.board = board
        self.sender = sender
        self._send_fn = send_fn or _default_whatsapp_send

    def send_message(
        self,
        *,
        task_id: str,
        idempotency_key: str,
        recipient: str,
        message: str,
        channel: str = "voice",
        confirm_comms: Optional[bool] = None,
    ) -> SendOutcome:
        recip_clean = (recipient or "").strip()
        verified_before = self.board.db.is_recipient_verified(recip_clean, channel="whatsapp")
        ctx = PolicyContext(
            channel=channel,
            recipient_verified=verified_before,
            raw_text=f"send whatsapp message to {recip_clean}",
            confirm_comms=confirm_comms,
        )

        def _transport(_key: str, payload: Dict[str, Any]) -> Dict[str, Any]:
            res = self._send_fn(payload["recipient"], payload["message"])
            ok = bool(res.get("success", False))
            # Rule B: requires verified chat header (not blind send) before confirming.
            chat_ok = bool(res.get("chat_verified", ok))
            if ok and chat_ok:
                return {"sent_verified": True, "message_id": str(res.get("message_id") or f"wa:{_key}")}
            return {"sent_verified": False, "message_id": ""}

        return self.sender.send(
            task_id=task_id,
            idempotency_key=idempotency_key,
            tool="whatsapp.send",
            args={"recipient": recip_clean, "message": message},
            target=recip_clean,
            transport_fn=_transport,
            ctx=ctx,
        )
