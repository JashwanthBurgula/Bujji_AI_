"""Append-only audit journal helper wrapping KernelDB."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from kernel.contracts.task import JournalEntry
from kernel.storage.db import KernelDB


class KernelJournal:
    """Ergonomic facade over KernelDB's append-only journal table."""

    def __init__(self, db: KernelDB) -> None:
        self._db = db

    def record(
        self,
        task_id: str,
        event_type: str,
        *,
        tool: str = "",
        action_hash: str = "",
        summary: str = "",
        undo_ref: Optional[str] = None,
        data: Optional[Dict[str, Any]] = None,
    ) -> int:
        return self._db.append_journal(
            JournalEntry(
                task_id=task_id,
                event_type=event_type,
                tool=tool,
                action_hash=action_hash,
                summary=summary,
                undo_ref=undo_ref,
                data=data or {},
            )
        )

    def recent(self, task_id: Optional[str] = None, limit: int = 100) -> List[JournalEntry]:
        return self._db.get_journal(task_id=task_id, limit=limit)
