"""Supervisor watchdog checking worker heartbeats, step caps, and re-plan limits (§16.3)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import List, Optional

from kernel.contracts.task import TaskRecord, TaskState
from kernel.supervisor.board import TaskBoard


@dataclass(frozen=True)
class MonitorConfig:
    heartbeat_interval_s: float = 5.0
    max_missed_heartbeats: int = 3
    max_steps_per_job: int = 10
    max_replans_per_job: int = 1


class HeartbeatMonitor:
    """Enforces §16.3 health rules: missed heartbeat stop, step cap, re-plan cap."""

    def __init__(self, board: TaskBoard, config: Optional[MonitorConfig] = None) -> None:
        self.board = board
        self.config = config or MonitorConfig()

    def sweep(self, now: Optional[datetime] = None) -> List[str]:
        ref = now or datetime.now(timezone.utc)
        stale_threshold_s = self.config.heartbeat_interval_s * self.config.max_missed_heartbeats
        stopped: List[str] = []

        for state in (TaskState.PLANNING, TaskState.EXECUTING, TaskState.VERIFYING):
            for task in self.board.db.list_tasks(state=state, limit=100):
                reason = self._check_task(task, ref, stale_threshold_s)
                if reason:
                    target_state = (
                        TaskState.NEEDS_RECONCILE
                        if task.state == TaskState.EXECUTING and "heartbeat" in reason
                        else TaskState.FAILED
                    )
                    self.board.transition(task.task_id, target_state, error=reason)
                    self.board.release_input_lock(task.task_id)
                    stopped.append(task.task_id)
        return stopped

    def _check_task(self, task: TaskRecord, now: datetime, stale_threshold_s: float) -> Optional[str]:
        if task.step_count > self.config.max_steps_per_job:
            return f"step_limit_exceeded:{task.step_count}>{self.config.max_steps_per_job}"
        if task.replan_count > self.config.max_replans_per_job:
            return f"replan_limit_exceeded:{task.replan_count}>{self.config.max_replans_per_job}"
        hb = task.heartbeat_at if task.heartbeat_at.tzinfo else task.heartbeat_at.replace(tzinfo=timezone.utc)
        if (now - hb).total_seconds() > stale_threshold_s:
            return f"missed_heartbeat:{(now - hb).total_seconds():.1f}s"
        return None
