"""Unit tests for unified WAL SQLite task_board, outbox idempotency, approvals, and crash recovery."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from kernel.contracts import (
    OutboxEntry,
    OutboxStatus,
    RiskTier,
    TaskRequest,
    TaskState,
    compute_action_hash,
)
from kernel.storage import KernelDB, KernelJournal
from kernel.storage.db import make_approval_request
from kernel.supervisor import HeartbeatMonitor, MonitorConfig, TaskBoard, format_task_report


def test_outbox_prevents_duplicate_external_writes(tmp_path: Path):
    db = KernelDB(tmp_path / "kernel.db")
    try:
        db.create_task(TaskRequest(task_id="t1", utterance="send email", owner_role="comms"))
        h = compute_action_hash("gmail.send", {"to": "a@example.com"}, "a@example.com")
        entry = OutboxEntry(idempotency_key="idem-001", task_id="t1", tool="gmail.send", action_hash=h)
        assert db.record_outbox(entry) is True
        assert db.record_outbox(entry) is False  # Duplicate blocked by PRIMARY KEY
        db.update_outbox_status("idem-001", OutboxStatus.CONFIRMED, external_ref="msg-123")
        loaded = db.get_outbox("idem-001")
        assert loaded is not None and loaded.status == OutboxStatus.CONFIRMED and loaded.external_ref == "msg-123"
    finally:
        db.close()


def test_crash_recovery_moves_executing_to_needs_reconcile(tmp_path: Path):
    db_file = tmp_path / "kernel.db"
    db = KernelDB(db_file)
    db.create_task(TaskRequest(task_id="t-crash", utterance="send reply", owner_role="comms"))
    db.transition_task("t-crash", TaskState.EXECUTING)
    h = compute_action_hash("gmail.send", {"to": "b@example.com"}, "b@example.com")
    db.record_outbox(OutboxEntry(idempotency_key="k-crash", task_id="t-crash", tool="gmail.send", action_hash=h))
    db.close()

    # Simulate restart
    db2 = KernelDB(db_file)
    try:
        recovered = db2.recover_inflight_tasks()
        assert recovered == ["t-crash"]
        task = db2.get_task("t-crash")
        assert task is not None and task.state == TaskState.NEEDS_RECONCILE
        outbox = db2.get_outbox("k-crash")
        assert outbox is not None and outbox.status == OutboxStatus.NEEDS_RECONCILE
        assert "Needs check" in format_task_report([task])
    finally:
        db2.close()


def test_single_use_approval_lifecycle_and_journal(tmp_path: Path):
    db = KernelDB(tmp_path / "kernel.db")
    try:
        journal = KernelJournal(db)
        db.create_task(TaskRequest(task_id="t-app", utterance="delete file"))
        h = compute_action_hash("file.delete", {"path": "x.tmp"}, "x.tmp")
        req = make_approval_request(
            approval_id="ap-1",
            task_id="t-app",
            tool="file.delete",
            risk_tier=RiskTier.HIGH_IMPACT,
            summary="Delete x.tmp",
            target="x.tmp",
            action_hash=h,
            ttl_seconds=60,
        )
        db.create_approval_request(req)
        approved = db.record_approval_decision("ap-1", h, "approve", method="orb_click")
        assert approved is not None

        consumed = db.consume_valid_approval(h)
        assert consumed is not None and consumed.action_hash == h
        # Replay must fail (single-use)
        assert db.consume_valid_approval(h) is None

        journal.record("t-app", "undo.checkpoint", tool="code_copilot", undo_ref="git:abc123")
        assert journal.recent("t-app")[0].undo_ref == "git:abc123"
    finally:
        db.close()


def test_supervisor_heartbeat_and_input_lock(tmp_path: Path):
    db = KernelDB(tmp_path / "kernel.db")
    try:
        board = TaskBoard(db)
        t1 = board.submit(TaskRequest(task_id="t1", utterance="type in notepad", owner_role="desktop"))
        board.transition(t1.task_id, TaskState.EXECUTING)
        assert board.acquire_input_lock("t1") is True
        assert board.acquire_input_lock("t2") is False

        mon = HeartbeatMonitor(board, MonitorConfig(heartbeat_interval_s=5.0, max_missed_heartbeats=3))
        future = datetime.now(timezone.utc) + timedelta(seconds=20)
        stopped = mon.sweep(now=future)
        assert stopped == ["t1"]
        assert board.db.get_task("t1").state == TaskState.NEEDS_RECONCILE  # type: ignore[union-attr]
        assert board.acquire_input_lock("t2") is True
    finally:
        db.close()
