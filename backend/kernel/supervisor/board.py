"""Shared TaskBoard facade over KernelDB enforcing no direct worker-to-worker calls (§16.1)."""

from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from kernel.contracts.task import OutboxEntry, TaskRecord, TaskRequest, TaskState
from kernel.storage.db import KernelDB
from kernel.storage.journal import KernelJournal


class TaskBoard:
    """Central job board coordinating Main and typed worker roles + single input lock."""

    def __init__(self, db: KernelDB) -> None:
        self.db = db
        self.journal = KernelJournal(db)
        self._input_lock = threading.Lock()
        self._input_owner: Optional[str] = None

    def submit(self, req: TaskRequest, parent_task_id: Optional[str] = None) -> TaskRecord:
        record = self.db.create_task(req, parent_task_id=parent_task_id)
        self.journal.record(
            req.task_id,
            "task.submitted",
            summary=f"owner={req.owner_role} origin={req.origin}",
            data={"depends_on": req.depends_on},
        )
        return record

    def transition(
        self,
        task_id: str,
        to_state: TaskState,
        *,
        result_summary: Optional[str] = None,
        evidence: Optional[Dict[str, Any]] = None,
        error: Optional[str] = None,
        step_delta: int = 0,
        replan_delta: int = 0,
    ) -> TaskRecord:
        updated = self.db.transition_task(
            task_id,
            to_state,
            result_summary=result_summary,
            evidence=evidence,
            error=error,
            step_delta=step_delta,
            replan_delta=replan_delta,
        )
        self.journal.record(
            task_id,
            f"task.state.{to_state.value.lower()}",
            summary=result_summary or error or "",
        )
        return updated

    def dependencies_satisfied(self, task_id: str) -> bool:
        task = self.db.get_task(task_id)
        if task is None:
            return False
        for dep_id in task.depends_on:
            dep = self.db.get_task(dep_id)
            if dep is None or dep.state != TaskState.DONE:
                return False
        return True

    def ready_tasks(self, limit: int = 20) -> List[TaskRecord]:
        queued = self.db.list_tasks(state=TaskState.QUEUED, limit=limit)
        return [t for t in queued if self.dependencies_satisfied(t.task_id)]

    def record_outbox_write(self, entry: OutboxEntry) -> bool:
        inserted = self.db.record_outbox(entry)
        if inserted:
            self.journal.record(
                entry.task_id,
                "outbox.created",
                tool=entry.tool,
                action_hash=entry.action_hash,
                summary=f"key={entry.idempotency_key}",
            )
        return inserted

    def acquire_input_lock(self, task_id: str) -> bool:
        """Guarantee at most one worker owns mouse/keyboard at any moment (§16.3)."""
        if self._input_lock.acquire(blocking=False):
            self._input_owner = task_id
            return True
        return self._input_owner == task_id

    def release_input_lock(self, task_id: str) -> None:
        if self._input_owner == task_id:
            self._input_owner = None
            try:
                self._input_lock.release()
            except RuntimeError:
                pass
