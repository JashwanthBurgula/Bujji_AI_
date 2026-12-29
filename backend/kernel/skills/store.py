"""SQLite SkillStore holding proposed / approved / rejected / paused replayable playbooks."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from kernel.storage.db import default_kernel_db_path

_SKILL_SCHEMA = """
CREATE TABLE IF NOT EXISTS skills (
    skill_id TEXT PRIMARY KEY,
    signature TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    trigger_pattern TEXT NOT NULL,
    steps_json TEXT NOT NULL,
    allowlisted_tools_json TEXT NOT NULL,
    status TEXT NOT NULL,
    success_count INTEGER NOT NULL DEFAULT 0,
    consecutive_failures INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class SkillStatus(str, Enum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    PAUSED = "paused"


class SkillRecord(BaseModel):
    model_config = ConfigDict(frozen=True)

    skill_id: str
    signature: str
    name: str
    trigger_pattern: str
    steps: List[Dict[str, Any]] = Field(default_factory=list)
    allowlisted_tools: List[str] = Field(default_factory=list)
    status: SkillStatus = SkillStatus.PROPOSED
    success_count: int = 0
    consecutive_failures: int = 0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SkillStore:
    """Durable store enforcing owner approval before any skill can ever activate."""

    def __init__(self, db_path: Optional[Path | str] = None) -> None:
        self.db_path = Path(db_path) if db_path else default_kernel_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.executescript(_SKILL_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def propose(
        self,
        *,
        skill_id: str,
        signature: str,
        name: str,
        trigger_pattern: str,
        steps: List[Dict[str, Any]],
        allowlisted_tools: List[str],
    ) -> Optional[SkillRecord]:
        """Insert a proposed skill. Refuses to overwrite a previously rejected signature."""
        now = _now_iso()
        with self._lock:
            existing = self._conn.execute("SELECT * FROM skills WHERE signature = ?", (signature,)).fetchone()
            if existing is not None:
                if existing["status"] == SkillStatus.REJECTED.value:
                    return None  # Never resurrect or nag about a rejected rule!
                return self._row_to_skill(existing)
            self._conn.execute(
                """
                INSERT INTO skills (
                    skill_id, signature, name, trigger_pattern, steps_json,
                    allowlisted_tools_json, status, success_count, consecutive_failures,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)
                """,
                (
                    skill_id,
                    signature,
                    name,
                    trigger_pattern,
                    json.dumps(steps),
                    json.dumps(allowlisted_tools),
                    SkillStatus.PROPOSED.value,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get(skill_id)

    def decide(self, skill_id: str, *, approve: bool) -> Optional[SkillRecord]:
        status = SkillStatus.APPROVED if approve else SkillStatus.REJECTED
        with self._lock:
            self._conn.execute(
                "UPDATE skills SET status = ?, consecutive_failures = 0, updated_at = ? WHERE skill_id = ?",
                (status.value, _now_iso(), skill_id),
            )
            self._conn.commit()
        return self.get(skill_id)

    def get(self, skill_id: str) -> Optional[SkillRecord]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM skills WHERE skill_id = ?", (skill_id,)).fetchone()
        return self._row_to_skill(row) if row else None

    def get_by_signature(self, signature: str) -> Optional[SkillRecord]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM skills WHERE signature = ?", (signature,)).fetchone()
        return self._row_to_skill(row) if row else None

    def list_approved(self) -> List[SkillRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM skills WHERE status = ? ORDER BY updated_at DESC",
                (SkillStatus.APPROVED.value,),
            ).fetchall()
        return [self._row_to_skill(r) for r in rows]

    def record_outcome(self, skill_id: str, *, success: bool, auto_pause_after: int = 2) -> Optional[SkillRecord]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM skills WHERE skill_id = ?", (skill_id,)).fetchone()
            if row is None:
                return None
            if success:
                self._conn.execute(
                    "UPDATE skills SET success_count = success_count + 1, consecutive_failures = 0, updated_at = ? WHERE skill_id = ?",
                    (_now_iso(), skill_id),
                )
            else:
                fails = int(row["consecutive_failures"]) + 1
                new_status = SkillStatus.PAUSED.value if fails >= auto_pause_after else row["status"]
                self._conn.execute(
                    "UPDATE skills SET consecutive_failures = ?, status = ?, updated_at = ? WHERE skill_id = ?",
                    (fails, new_status, _now_iso(), skill_id),
                )
            self._conn.commit()
        return self.get(skill_id)

    @staticmethod
    def _row_to_skill(row: sqlite3.Row) -> SkillRecord:
        return SkillRecord(
            skill_id=row["skill_id"],
            signature=row["signature"],
            name=row["name"],
            trigger_pattern=row["trigger_pattern"],
            steps=json.loads(row["steps_json"] or "[]"),
            allowlisted_tools=json.loads(row["allowlisted_tools_json"] or "[]"),
            status=SkillStatus(row["status"]),
            success_count=int(row["success_count"]),
            consecutive_failures=int(row["consecutive_failures"]),
        )
