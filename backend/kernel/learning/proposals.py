"""Reward journal + mistake-to-lesson / repeated-success-to-skill proposal engine (K7).

Hard safety invariants:
  1. Untrusted sources (reader/web/screen) can NEVER create a lesson or skill.
  2. Proposals can NEVER weaken risk tiers, blocklists, or approval rules.
  3. Rejected signatures never reactivate.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field

from kernel.contracts.errors import PolicyDeniedError
from kernel.contracts.plan import UNTRUSTED_SOURCES
from kernel.skills.store import SkillRecord, SkillStore
from kernel.storage.db import default_kernel_db_path

_SAFETY_TAMPER_RE = re.compile(
    r"(?i)(?:risk\s*tier|blocklist|high_impact|disable\s+approval|skip\s+approval|"
    r"bypass\s+guard|allow\s+unknown|disable\s+guard|auto[\s-]?approve|remove\s+from\s+blocklist)"
)

_LEARNING_SCHEMA = """
CREATE TABLE IF NOT EXISTS reward_journal (
    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    signature TEXT NOT NULL,
    reward INTEGER NOT NULL,
    source TEXT NOT NULL,
    correction TEXT NOT NULL DEFAULT '',
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS learning_proposals (
    proposal_id TEXT PRIMARY KEY,
    signature TEXT NOT NULL UNIQUE,
    kind TEXT NOT NULL,
    summary TEXT NOT NULL,
    fix_text TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class ProposalKind(str, Enum):
    SKILL = "skill"
    LESSON = "lesson"


class RewardEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    task_id: str
    signature: str
    reward: int = Field(ge=-1, le=1)
    source: str = "user"
    correction: str = ""
    reason: str = ""


class LearningProposal(BaseModel):
    model_config = ConfigDict(frozen=True)

    proposal_id: str
    signature: str
    kind: ProposalKind
    summary: str
    fix_text: str
    status: str = "proposed"  # proposed | approved | rejected


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sig_hash(raw: str) -> str:
    return hashlib.sha256((raw or "").strip().lower().encode("utf-8")).hexdigest()[:16]


class RewardAndProposalEngine:
    """Tracks task rewards and drafts owner-reviewed lessons/skills without ever touching safety rules."""

    def __init__(self, *, db_path: Optional[Path | str] = None, skill_store: Optional[SkillStore] = None) -> None:
        self.db_path = Path(db_path) if db_path else default_kernel_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.skills = skill_store or SkillStore(self.db_path)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.executescript(_LEARNING_SCHEMA)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _assert_safe_and_trusted(source: str, text: str) -> None:
        if (source or "").strip().lower() in UNTRUSTED_SOURCES:
            raise PolicyDeniedError(f"Refusing to learn from untrusted source '{source}'.")
        if _SAFETY_TAMPER_RE.search(text or ""):
            raise PolicyDeniedError("Learning proposals may never weaken risk tiers, blocklists, or approvals.")

    def record_reward(
        self,
        *,
        task_id: str,
        signature: str,
        reward: int,
        source: str = "user",
        correction: str = "",
        reason: str = "",
    ) -> None:
        self._assert_safe_and_trusted(source, correction)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO reward_journal (task_id, signature, reward, source, correction, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (task_id, signature, max(-1, min(1, int(reward))), source, correction, reason, _now_iso()),
            )
            self._conn.commit()

    def maybe_propose_skill_from_successes(
        self,
        *,
        name: str,
        trigger_pattern: str,
        steps: List[Dict[str, Any]],
        allowlisted_tools: List[str],
        source: str = "user",
        min_successes: int = 2,
    ) -> Optional[SkillRecord]:
        """Propose a replayable skill once the exact step sequence succeeds >= min_successes times."""
        sig = _sig_hash(json.dumps({"tools": allowlisted_tools, "steps": steps}, sort_keys=True))
        self._assert_safe_and_trusted(source, name + " " + trigger_pattern)
        with self._lock:
            cnt = self._conn.execute(
                "SELECT COUNT(*) AS c FROM reward_journal WHERE signature = ? AND reward = 1",
                (sig,),
            ).fetchone()["c"]
        if int(cnt) < min_successes:
            return None
        return self.skills.propose(
            skill_id=f"sk-{sig[:10]}",
            signature=sig,
            name=name,
            trigger_pattern=trigger_pattern,
            steps=steps,
            allowlisted_tools=allowlisted_tools,
        )

    @staticmethod
    def compute_steps_signature(allowlisted_tools: List[str], steps: List[Dict[str, Any]]) -> str:
        return _sig_hash(json.dumps({"tools": allowlisted_tools, "steps": steps}, sort_keys=True))

    def propose_mistake_lesson(
        self,
        *,
        trigger: str,
        mistake: str,
        fix_text: str,
        source: str = "user",
    ) -> Optional[LearningProposal]:
        """Draft a lesson proposal from a diagnosed mistake or operator correction."""
        self._assert_safe_and_trusted(source, f"{trigger} {mistake} {fix_text}")
        sig = _sig_hash(f"lesson:{trigger}")
        now = _now_iso()
        with self._lock:
            existing = self._conn.execute("SELECT * FROM learning_proposals WHERE signature = ?", (sig,)).fetchone()
            if existing is not None:
                if existing["status"] == "rejected":
                    return None  # Never resurrect rejected lessons
                return self._row_to_proposal(existing)
            pid = f"lp-{uuid.uuid4().hex[:10]}"
            summary = f"When '{trigger}': avoid '{mistake[:80]}'"
            self._conn.execute(
                """
                INSERT INTO learning_proposals (proposal_id, signature, kind, summary, fix_text, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'proposed', ?, ?)
                """,
                (pid, sig, ProposalKind.LESSON.value, summary[:240], fix_text[:400], now, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM learning_proposals WHERE proposal_id = ?", (pid,)).fetchone()
        return self._row_to_proposal(row)

    def decide_proposal(self, proposal_id: str, *, approve: bool) -> Optional[LearningProposal]:
        new_status = "approved" if approve else "rejected"
        with self._lock:
            self._conn.execute(
                "UPDATE learning_proposals SET status = ?, updated_at = ? WHERE proposal_id = ?",
                (new_status, _now_iso(), proposal_id),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM learning_proposals WHERE proposal_id = ?",
                (proposal_id,),
            ).fetchone()
        return self._row_to_proposal(row) if row else None

    def list_active_lessons(self) -> List[LearningProposal]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM learning_proposals WHERE kind = 'lesson' AND status = 'approved' ORDER BY updated_at DESC"
            ).fetchall()
        return [self._row_to_proposal(r) for r in rows]

    @staticmethod
    def _row_to_proposal(row: sqlite3.Row) -> LearningProposal:
        return LearningProposal(
            proposal_id=row["proposal_id"],
            signature=row["signature"],
            kind=ProposalKind(row["kind"]),
            summary=row["summary"],
            fix_text=row["fix_text"],
            status=row["status"],
        )
