"""Separate-process entry point for Bujji Agent Kernel (K1+)."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import uuid
from typing import Any, Dict, Optional

from kernel.contracts.task import TaskRequest, TaskState
from kernel.ipc.auth import load_or_create_token
from kernel.ipc.protocol import IPCRequest
from kernel.ipc.server import KernelIPCServer
from kernel.policy.engine import PolicyEngine
from kernel.storage.db import KernelDB
from kernel.supervisor.assign import assign_role
from kernel.supervisor.board import TaskBoard
from kernel.supervisor.monitor import HeartbeatMonitor
from kernel.supervisor.report import format_task_report

logger = logging.getLogger("bujji.kernel.main")


class AgentKernelService:
    """In-process kernel service hosted by main.py (or directly in contract tests)."""

    def __init__(
        self,
        *,
        db: Optional[KernelDB] = None,
        policy: Optional[PolicyEngine] = None,
        host: str = "127.0.0.1",
        port: int = 8771,
        token: Optional[str] = None,
    ) -> None:
        self.db = db or KernelDB()
        self.policy = policy or PolicyEngine()
        self.board = TaskBoard(self.db)
        self.monitor = HeartbeatMonitor(self.board)
        self._token = token or load_or_create_token()
        self.server = KernelIPCServer(
            host=host,
            port=port,
            token=self._token,
            handlers={
                "health": self._op_health,
                "submit_task": self._op_submit_task,
                "task_status": self._op_task_status,
                "cancel_task": self._op_cancel_task,
                "kill_all": self._op_kill_all,
                "approval_decision": self._op_approval_decision,
                "undo_task": self._op_undo_task,
            },
        )
        self.recovered_on_boot: list[str] = []

    def startup_recover(self) -> list[str]:
        self.recovered_on_boot = self.db.recover_inflight_tasks()
        self.db.expire_stale_approvals()
        if self.recovered_on_boot:
            logger.warning("[Kernel] Recovered %d inflight task(s) -> NEEDS_RECONCILE", len(self.recovered_on_boot))
        return self.recovered_on_boot

    def _op_health(self, _req: IPCRequest) -> Dict[str, Any]:
        return {
            "status": "ok",
            "profile": self.policy.policy.profile,
            "recovered_on_boot": len(self.recovered_on_boot),
            "queued": len(self.db.list_tasks(state=TaskState.QUEUED, limit=100)),
            "awaiting_approval": len(self.db.list_tasks(state=TaskState.AWAITING_APPROVAL, limit=100)),
        }

    def _op_submit_task(self, req: IPCRequest) -> Dict[str, Any]:
        utterance = str(req.payload.get("utterance") or "").strip()
        if not utterance:
            raise ValueError("empty utterance")
        origin = str(req.payload.get("origin") or "voice")
        if origin not in ("voice", "orb_text", "schedule", "remote_call", "api"):
            origin = "api"
        task_id = str(req.payload.get("task_id") or f"kt-{uuid.uuid4().hex[:12]}")
        role = assign_role(utterance)
        treq = TaskRequest(
            task_id=task_id,
            utterance=utterance,
            origin=origin,  # type: ignore[arg-type]
            owner_role=role,
            metadata=dict(req.payload.get("metadata") or {}),
        )
        rec = self.board.submit(treq)
        return {"task_id": rec.task_id, "owner_role": rec.owner_role, "state": rec.state.value}

    def _op_task_status(self, req: IPCRequest) -> Dict[str, Any]:
        task_id = str(req.payload.get("task_id") or "").strip()
        if task_id:
            rec = self.db.get_task(task_id)
            if rec is None:
                return {"found": False}
            return {
                "found": True,
                "task_id": rec.task_id,
                "state": rec.state.value,
                "owner_role": rec.owner_role,
                "report": format_task_report([rec]),
            }
        recent = self.db.list_tasks(limit=10)
        return {
            "count": len(recent),
            "report": format_task_report(recent),
        }

    def _op_cancel_task(self, req: IPCRequest) -> Dict[str, Any]:
        task_id = str(req.payload.get("task_id") or "").strip()
        if not task_id:
            return self._op_kill_all(req)
        rec = self.db.get_task(task_id)
        if rec is None:
            return {"cancelled": False, "reason": "not_found"}
        if rec.state in (TaskState.DONE, TaskState.CANCELLED, TaskState.FAILED):
            return {"cancelled": False, "reason": f"already_{rec.state.value.lower()}"}
        self.board.transition(task_id, TaskState.CANCELLED, error=str(req.payload.get("reason") or "cancelled"))
        self.board.release_input_lock(task_id)
        return {"cancelled": True, "task_id": task_id}

    def _op_kill_all(self, req: IPCRequest) -> Dict[str, Any]:
        reason = str(req.payload.get("reason") or "operator_kill")
        cancelled: list[str] = []
        for state in (
            TaskState.QUEUED,
            TaskState.PLANNING,
            TaskState.AWAITING_APPROVAL,
            TaskState.EXECUTING,
            TaskState.VERIFYING,
            TaskState.PAUSED,
        ):
            for rec in self.db.list_tasks(state=state, limit=100):
                self.board.transition(rec.task_id, TaskState.CANCELLED, error=reason)
                self.board.release_input_lock(rec.task_id)
                cancelled.append(rec.task_id)
        return {"cancelled_count": len(cancelled), "task_ids": cancelled}

    def _op_approval_decision(self, req: IPCRequest) -> Dict[str, Any]:
        approval_id = str(req.payload.get("approval_id") or "")
        action_hash = str(req.payload.get("action_hash") or "")
        decision = str(req.payload.get("decision") or "")
        method = str(req.payload.get("method") or "orb_click")
        if decision not in ("approve", "deny") or method not in ("orb_click", "hotkey"):
            return {"accepted": False, "reason": "invalid_decision_payload"}
        approved = self.db.record_approval_decision(
            approval_id=approval_id,
            action_hash=action_hash,
            decision=decision,
            method=method,  # type: ignore[arg-type]
        )
        return {
            "accepted": approved is not None if decision == "approve" else True,
            "decision": decision,
            "action_hash": action_hash,
        }

    def _op_undo_task(self, req: IPCRequest) -> Dict[str, Any]:
        task_id = str(req.payload.get("task_id") or "").strip()
        entries = self.db.get_journal(task_id=task_id or None, limit=25)
        undoable = next((e for e in entries if e.undo_ref), None)
        if undoable is None:
            return {"ok": False, "reason": "no_undo_checkpoint"}
        return {"ok": True, "task_id": undoable.task_id, "undo_ref": undoable.undo_ref}

    def approve_latest_pending(self) -> bool:
        """Approve the most recent unexpired pending approval via physical hotkey."""
        row = self.db._conn.execute(
            "SELECT approval_id, action_hash FROM approvals WHERE status = 'pending' AND consumed = 0 ORDER BY created_at DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return False
        res = self.db.record_approval_decision(
            approval_id=str(row["approval_id"]),
            action_hash=str(row["action_hash"]),
            decision="approve",
            method="hotkey",
        )
        return res is not None

    def _start_hotkeys_if_enabled(self) -> None:
        self._hotkeys = None
        if os.environ.get("BUJJI_TEST_MODE", "").strip() == "1":
            return
        if os.environ.get("BUJJI_GLOBAL_HOTKEYS", "false").strip().lower() not in {"1", "true", "yes", "on"}:
            return
        from kernel.hotkeys import GlobalHotkeyManager

        self._hotkeys = GlobalHotkeyManager(
            on_approve=lambda: self.approve_latest_pending(),
            on_kill=lambda: self._op_kill_all(
                IPCRequest(request_id="hotkey-kill", token="local", op="kill_all", payload={"reason": "hotkey_kill"})
            ),
        )
        self._hotkeys.start()

    async def start(self) -> None:
        self.startup_recover()
        await self.server.start()
        self._start_hotkeys_if_enabled()

    async def stop(self) -> None:
        hotkeys = getattr(self, "_hotkeys", None)
        if hotkeys is not None:
            hotkeys.stop()
            self._hotkeys = None
        await self.server.stop()
        self.db.close()


async def _run_forever() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    host = os.environ.get("BUJJI_KERNEL_HOST", "127.0.0.1")
    port = int(os.environ.get("BUJJI_KERNEL_PORT", "8771"))
    service = AgentKernelService(host=host, port=port)
    stop_event = asyncio.Event()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await service.start()
    logger.info("[Kernel] Bujji Agent Kernel running (pid=%d).", os.getpid())
    try:
        await stop_event.wait()
    finally:
        await service.stop()


if __name__ == "__main__":
    asyncio.run(_run_forever())
