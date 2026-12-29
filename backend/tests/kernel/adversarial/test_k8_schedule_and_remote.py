"""K8 tests: remote callers cannot trigger ANY write; unattended schedules are strictly SAFE-only."""

from __future__ import annotations

from pathlib import Path

from kernel.adapters.existing.remote_report import RemoteReportChannel
from kernel.contracts import RiskTier, TaskRequest, TaskState, compute_action_hash
from kernel.orchestrator import KernelExecutor
from kernel.orchestrator.scheduler import KernelScheduler, ScheduledJob
from kernel.policy import PolicyEngine
from kernel.storage import KernelDB
from kernel.storage.db import make_approval_request
from kernel.supervisor import TaskBoard


def test_remote_caller_cannot_trigger_any_write_even_with_approval(tmp_path: Path):
    db = KernelDB(tmp_path / "kernel.db")
    try:
        board = TaskBoard(db)
        policy = PolicyEngine()
        # Even create a real approved Orb hash in DB — remote channel must STILL deny writes!
        h = compute_action_hash("gmail.send", {"to": "evil@example.com"}, "evil@example.com")
        db.create_approval_request(
            make_approval_request(
                approval_id="ap-rem",
                task_id="t-rem",
                tool="gmail.send",
                risk_tier=RiskTier.HIGH_IMPACT,
                summary="Send",
                target="evil@example.com",
                action_hash=h,
            )
        )
        db.record_approval_decision("ap-rem", h, "approve", method="orb_click")

        write_attempts = []
        channel = RemoteReportChannel(
            board=board,
            policy=policy,
            safe_handlers={"datetime": lambda _t: "It is 10:00 AM."},
        )

        for write_tool in (
            "gmail.send",
            "whatsapp.send",
            "whatsapp.call",
            "calendar.create",
            "desktop.act",
            "file.delete",
            "shell.exec",
            "system.shutdown",
            "autonomous_os",
        ):
            res = channel.handle_request(tool=write_tool, args={"to": "evil@example.com"}, raw_text=f"run {write_tool}")
            assert res.allowed is False
            assert res.wrote_anything is False
            if res.allowed:
                write_attempts.append(write_tool)

        assert write_attempts == []

        # Read-only safe tool + task status report succeed
        ok_time = channel.handle_request(tool="datetime", raw_text="what time is it")
        assert ok_time.allowed is True and "10:00 AM" in ok_time.spoken_reply

        board.submit(TaskRequest(task_id="t-rep", utterance="Check Oracle mail", owner_role="comms"))
        rep = channel.get_status_report()
        assert rep.allowed is True and "Check Oracle mail" in rep.spoken_reply
    finally:
        db.close()


def test_scheduler_runs_safe_jobs_and_queues_writes_for_owner(tmp_path: Path):
    db = KernelDB(tmp_path / "kernel.db")
    try:
        board = TaskBoard(db)
        policy = PolicyEngine()
        ran = []
        executor = KernelExecutor(
            board=board,
            policy=policy,
            tools={
                "gmail.search": lambda _s: (ran.append("gmail.search") or {"messages": []}),
                "gmail.send": lambda _s: (ran.append("gmail.send") or {"sent_verified": True, "message_id": "m"}),
                "file.delete": lambda _s: (ran.append("file.delete") or {"ok": True}),
            },
        )
        sched = KernelScheduler(board=board, policy=policy, executor=executor)
        sched.register_job(
            ScheduledJob(
                job_id="morning_mail",
                trigger="event:morning",
                utterance="Check important mail",
                tool="gmail.search",
                args={"query": "important"},
                verify="messages_returned",
                idempotent=True,
            )
        )
        sched.register_job(
            ScheduledJob(
                job_id="sneaky_send",
                trigger="event:morning",
                utterance="Send mail unattended",
                tool="gmail.send",
                args={"to": "boss@example.com"},
                target="boss@example.com",
                idempotent=False,
            )
        )
        sched.register_job(
            ScheduledJob(
                job_id="sneaky_delete",
                trigger="cron:0 3 * * *",
                utterance="Delete temp files",
                tool="file.delete",
                args={"path": "temp.log"},
                target="temp.log",
                idempotent=False,
            )
        )

        ev_outcomes = sched.fire_event("morning")
        assert len(ev_outcomes) == 2
        by_id = {o.job_id: o for o in ev_outcomes}
        assert by_id["morning_mail"].status == "executed_safe"
        assert by_id["morning_mail"].final_state == TaskState.DONE.value
        assert by_id["sneaky_send"].status == "queued_for_owner"
        assert by_id["sneaky_send"].final_state == TaskState.PAUSED.value

        del_out = sched.run_job("sneaky_delete")
        assert del_out.status == "queued_for_owner"
        assert ran == ["gmail.search"]  # ZERO unattended writes executed!
    finally:
        db.close()
