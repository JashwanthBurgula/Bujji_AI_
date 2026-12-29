"""Sync loopback IPC client for Voice Core -> Agent Kernel (never crashes voice loop)."""

from __future__ import annotations

import json
import logging
import os
import socket
import uuid
from typing import Any, Dict, Optional

logger = logging.getLogger("bujji.kernel_bridge.client")


def is_kernel_enabled() -> bool:
    """Return True only when BUJJI_KERNEL is explicitly enabled."""
    return os.environ.get("BUJJI_KERNEL", "false").strip().lower() in {
        "1", "true", "yes", "on",
    }


class KernelClient:
    """Authenticated JSON-line TCP client talking strictly to 127.0.0.1."""

    def __init__(
        self,
        *,
        host: Optional[str] = None,
        port: Optional[int] = None,
        token: Optional[str] = None,
        timeout_s: float = 2.0,
    ) -> None:
        self.host = host or os.environ.get("BUJJI_KERNEL_HOST", "127.0.0.1")
        self.port = port if port is not None else int(os.environ.get("BUJJI_KERNEL_PORT", "8771"))
        self._token = token if token is not None else os.environ.get("BUJJI_KERNEL_TOKEN", "")
        self.timeout_s = timeout_s

    def request(self, op: str, payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Send one authenticated request. Returns {'ok': False, 'error': ...} if offline."""
        if not self._token:
            return {"ok": False, "error": "missing_kernel_token"}
        envelope = {
            "v": 1,
            "request_id": f"kr-{uuid.uuid4().hex[:12]}",
            "token": self._token,
            "op": op,
            "payload": dict(payload or {}),
        }
        raw = (json.dumps(envelope, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            with socket.create_connection((self.host, self.port), timeout=self.timeout_s) as sock:
                sock.settimeout(self.timeout_s)
                sock.sendall(raw)
                buf = bytearray()
                while True:
                    chunk = sock.recv(4096)
                    if not chunk:
                        break
                    buf.extend(chunk)
                    if b"\n" in chunk or len(buf) > 262_144:
                        break
            if not buf:
                return {"ok": False, "error": "empty_response"}
            return json.loads(buf.split(b"\n", 1)[0].decode("utf-8"))
        except OSError as exc:
            logger.debug("[KernelClient] Kernel unreachable (%s:%d): %s", self.host, self.port, exc)
            return {"ok": False, "error": "kernel_unreachable"}
        except Exception as exc:
            logger.warning("[KernelClient] IPC error op=%s: %s", op, exc)
            return {"ok": False, "error": "ipc_error"}

    def health(self) -> Dict[str, Any]:
        return self.request("health")

    def submit_task(self, utterance: str, origin: str = "voice") -> Dict[str, Any]:
        return self.request("submit_task", {"utterance": utterance, "origin": origin})

    def cancel(self, *, task_id: str = "", reason: str = "wake_pause") -> Dict[str, Any]:
        if task_id:
            return self.request("cancel_task", {"task_id": task_id, "reason": reason})
        return self.request("kill_all", {"reason": reason})

    def send_approval_decision(
        self,
        *,
        approval_id: str,
        action_hash: str,
        decision: str,
        method: str = "orb_click",
    ) -> Dict[str, Any]:
        return self.request(
            "approval_decision",
            {
                "approval_id": approval_id,
                "action_hash": action_hash,
                "decision": decision,
                "method": method,
            },
        )
