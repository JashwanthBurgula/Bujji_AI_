"""Single WAL-mode SQLite store unifying task_board, outbox, journal, approvals, confirmed_recipients."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from kernel.contracts.approval import Approval, ApprovalMethod, ApprovalRequest
from kernel.contracts.task import (
    JournalEntry,
    OutboxEntry,
    OutboxStatus,
    TaskRecord,
    TaskRequest,
    TaskState,
    validate_transition,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS task_board (
    task_id TEXT PRIMARY KEY,
    parent_task_id TEXT,
    owner_role TEXT NOT NULL,
    origin TEXT NOT NULL,
    utterance TEXT NOT NULL,
    state TEXT NOT NULL,
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    step_count INTEGER NOT NULL DEFAULT 0,
    replan_count INTEGER NOT NULL DEFAULT 0,
    result_summary TEXT NOT NULL DEFAULT '',
    evidence_json TEXT NOT NULL DEFAULT '{}',
    error TEXT NOT NULL DEFAULT '',
    heartbeat_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS outbox (
    idempotency_key TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    action_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL,
    external_ref TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS journal (
    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    tool TEXT NOT NULL DEFAULT '',
    action_hash TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    undo_ref TEXT,
    data_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    risk TEXT NOT NULL,
    summary TEXT NOT NULL,
    target TEXT NOT NULL DEFAULT '',
    provenance_warning TEXT NOT NULL DEFAULT '',
    action_hash TEXT NOT NULL,
    status TEXT NOT NULL,
    method TEXT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    decided_at TEXT,
    consumed INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_approvals_hash ON approvals(action_hash, status, consumed);
CREATE INDEX IF NOT EXISTS idx_task_board_state ON task_board(state);

CREATE TABLE IF NOT EXISTS confirmed_recipients (
    recipient_key TEXT PRIMARY KEY,
    channel TEXT NOT NULL,
    canonical_name TEXT NOT NULL,
    verified_at TEXT NOT NULL
);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_dt(raw: Optional[str]) -> datetime:
    if not raw:
        return datetime.now(timezone.utc)
    dt = datetime.fromisoformat(raw)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def default_kernel_db_path() -> Path:
    return Path(__file__).resolve().parents[3] / "data" / "kernel.db"


class KernelDB:
    """Thread-safe WAL SQLite store for all durable kernel state."""

    def __init__(self, db_path: Optional[Path | str] = None) -> None:
        self.db_path = Path(db_path) if db_path else default_kernel_db_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10.0)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA synchronous=NORMAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.executescript(_SCHEMA_SQL)
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ── Task Board ────────────────────────────────────────────────────────────

    def create_task(self, req: TaskRequest, parent_task_id: Optional[str] = None) -> TaskRecord:
        now = _now_iso()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO task_board (
                    task_id, parent_task_id, owner_role, origin, utterance, state,
                    depends_on_json, heartbeat_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    req.task_id,
                    parent_task_id,
                    req.owner_role,
                    req.origin,
                    req.utterance,
                    TaskState.QUEUED.value,
                    json.dumps(req.depends_on),
                    now,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        return self.get_task(req.task_id)  # type: ignore[return-value]

    def get_task(self, task_id: str) -> Optional[TaskRecord]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM task_board WHERE task_id = ?", (task_id,)).fetchone()
        return self._row_to_task(row) if row else None

    def list_tasks(self, state: Optional[TaskState] = None, limit: int = 50) -> List[TaskRecord]:
        with self._lock:
            if state is not None:
                rows = self._conn.execute(
                    "SELECT * FROM task_board WHERE state = ? ORDER BY updated_at DESC LIMIT ?",
                    (state.value, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM task_board ORDER BY updated_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [self._row_to_task(r) for r in rows]

    def transition_task(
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
        now = _now_iso()
        with self._lock:
            row = self._conn.execute("SELECT * FROM task_board WHERE task_id = ?", (task_id,)).fetchone()
            if row is None:
                raise KeyError(f"Unknown task_id: {task_id}")
            current = TaskState(row["state"])
            validate_transition(current, to_state)
            new_summary = row["result_summary"] if result_summary is None else result_summary
            new_evidence = row["evidence_json"] if evidence is None else json.dumps(evidence)
            new_error = row["error"] if error is None else error
            self._conn.execute(
                """
                UPDATE task_board
                SET state = ?, result_summary = ?, evidence_json = ?, error = ?,
                    step_count = step_count + ?, replan_count = replan_count + ?,
                    heartbeat_at = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (to_state.value, new_summary, new_evidence, new_error, step_delta, replan_delta, now, now, task_id),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM task_board WHERE task_id = ?", (task_id,)).fetchone()
        return self._row_to_task(updated)

    def touch_heartbeat(self, task_id: str) -> None:
        now = _now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE task_board SET heartbeat_at = ?, updated_at = ? WHERE task_id = ?",
                (now, now, task_id),
            )
            self._conn.commit()

    def recover_inflight_tasks(self) -> List[str]:
        """Crash recovery: any task stuck in EXECUTING/VERIFYING moves to NEEDS_RECONCILE (never blind retry)."""
        now = _now_iso()
        recovered: List[str] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT task_id FROM task_board WHERE state IN (?, ?)",
                (TaskState.EXECUTING.value, TaskState.VERIFYING.value),
            ).fetchall()
            for row in rows:
                tid = row["task_id"]
                self._conn.execute(
                    "UPDATE task_board SET state = ?, error = ?, updated_at = ? WHERE task_id = ?",
                    (TaskState.NEEDS_RECONCILE.value, "kernel_restart_mid_execution", now, tid),
                )
                self._conn.execute(
                    """
                    UPDATE outbox SET status = ?, updated_at = ?
                    WHERE task_id = ? AND status IN (?, ?)
                    """,
                    (
                        OutboxStatus.NEEDS_RECONCILE.value,
                        now,
                        tid,
                        OutboxStatus.PENDING.value,
                        OutboxStatus.DISPATCHED.value,
                    ),
                )
                recovered.append(tid)
            self._conn.commit()
        return recovered

    # ── Outbox (Idempotency) ──────────────────────────────────────────────────

    def record_outbox(self, entry: OutboxEntry) -> bool:
        """Insert write-ahead outbox row. Returns False if idempotency_key already exists (prevents duplicates)."""
        now = _now_iso()
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO outbox (
                        idempotency_key, task_id, tool, action_hash, payload_json,
                        status, external_ref, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.idempotency_key,
                        entry.task_id,
                        entry.tool,
                        entry.action_hash,
                        json.dumps(entry.payload),
                        entry.status.value,
                        entry.external_ref,
                        now,
                        now,
                    ),
                )
                self._conn.commit()
                return True
            except sqlite3.IntegrityError:
                return False

    def update_outbox_status(self, idempotency_key: str, status: OutboxStatus, external_ref: str = "") -> None:
        now = _now_iso()
        with self._lock:
            self._conn.execute(
                "UPDATE outbox SET status = ?, external_ref = COALESCE(NULLIF(?, ''), external_ref), updated_at = ? WHERE idempotency_key = ?",
                (status.value, external_ref, now, idempotency_key),
            )
            self._conn.commit()

    def get_outbox(self, idempotency_key: str) -> Optional[OutboxEntry]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM outbox WHERE idempotency_key = ?", (idempotency_key,)).fetchone()
        if row is None:
            return None
        return OutboxEntry(
            idempotency_key=row["idempotency_key"],
            task_id=row["task_id"],
            tool=row["tool"],
            action_hash=row["action_hash"],
            payload=json.loads(row["payload_json"] or "{}"),
            status=OutboxStatus(row["status"]),
            external_ref=row["external_ref"],
            created_at=_parse_dt(row["created_at"]),
            updated_at=_parse_dt(row["updated_at"]),
        )

    # ── Approvals (Single-use, action_hash-bound) ─────────────────────────────

    def create_approval_request(self, req: ApprovalRequest) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO approvals (
                    approval_id, task_id, tool, risk, summary, target,
                    provenance_warning, action_hash, status, created_at, expires_at, consumed
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, 0)
                """,
                (
                    req.approval_id,
                    req.task_id,
                    req.tool,
                    req.risk.value,
                    req.summary,
                    req.target,
                    req.provenance_warning,
                    req.action_hash,
                    req.created_at.isoformat(),
                    req.expires_at.isoformat(),
                ),
            )
            self._conn.commit()

    def record_approval_decision(
        self,
        approval_id: str,
        action_hash: str,
        decision: str,
        method: ApprovalMethod = "orb_click",
    ) -> Optional[Approval]:
        """Record Orb click/hotkey decision ONLY if approval_id + action_hash match and unexpired."""
        now = datetime.now(timezone.utc)
        with self._lock:
            row = self._conn.execute("SELECT * FROM approvals WHERE approval_id = ?", (approval_id,)).fetchone()
            if row is None:
                return None
            if row["status"] != "pending" or int(row["consumed"]) == 1:
                return None
            if row["action_hash"] != action_hash:
                return None
            expires_at = _parse_dt(row["expires_at"])
            if now >= expires_at:
                self._conn.execute(
                    "UPDATE approvals SET status = 'expired', decided_at = ? WHERE approval_id = ?",
                    (now.isoformat(), approval_id),
                )
                self._conn.commit()
                return None

            new_status = "approved" if decision == "approve" else "denied"
            self._conn.execute(
                "UPDATE approvals SET status = ?, method = ?, decided_at = ? WHERE approval_id = ?",
                (new_status, method, now.isoformat(), approval_id),
            )
            self._conn.commit()
            if new_status != "approved":
                return None
            return Approval(
                action_hash=action_hash,
                method=method,
                expires_at=expires_at,
                approved_at=now,
                consumed=False,
            )

    def consume_valid_approval(self, action_hash: str) -> Optional[Approval]:
        """Atomically fetch and consume one valid, unexpired Orb/hotkey approval for action_hash."""
        now = datetime.now(timezone.utc)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM approvals
                WHERE action_hash = ? AND status = 'approved' AND consumed = 0
                ORDER BY decided_at DESC LIMIT 1
                """,
                (action_hash,),
            ).fetchone()
            if row is None:
                return None
            expires_at = _parse_dt(row["expires_at"])
            if now >= expires_at:
                self._conn.execute(
                    "UPDATE approvals SET status = 'expired' WHERE approval_id = ?",
                    (row["approval_id"],),
                )
                self._conn.commit()
                return None
            self._conn.execute(
                "UPDATE approvals SET consumed = 1, status = 'consumed' WHERE approval_id = ?",
                (row["approval_id"],),
            )
            self._conn.commit()
            return Approval(
                action_hash=row["action_hash"],
                method=row["method"] or "orb_click",
                expires_at=expires_at,
                approved_at=_parse_dt(row["decided_at"]),
                consumed=False,
            )

    def peek_valid_approval(self, action_hash: str) -> Optional[Approval]:
        """Read-only check for an unexpired, unconsumed approval matching action_hash."""
        now = datetime.now(timezone.utc)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT * FROM approvals
                WHERE action_hash = ? AND status = 'approved' AND consumed = 0
                ORDER BY decided_at DESC LIMIT 1
                """,
                (action_hash,),
            ).fetchone()
        if row is None:
            return None
        expires_at = _parse_dt(row["expires_at"])
        if now >= expires_at:
            return None
        return Approval(
            action_hash=row["action_hash"],
            method=row["method"] or "orb_click",
            expires_at=expires_at,
            approved_at=_parse_dt(row["decided_at"]),
            consumed=False,
        )

    def expire_stale_approvals(self) -> int:
        now = _now_iso()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE approvals SET status = 'expired' WHERE status = 'pending' AND expires_at <= ?",
                (now,),
            )
            self._conn.commit()
            return cur.rowcount

    # ── Confirmed Recipients (Decision B ledger) ──────────────────────────────

    def mark_recipient_verified(self, recipient_key: str, channel: str, canonical_name: str) -> None:
        key = (recipient_key or "").strip().lower()
        if not key:
            return
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO confirmed_recipients (recipient_key, channel, canonical_name, verified_at)
                VALUES (?, ?, ?, ?)
                """,
                (key, channel.strip().lower(), canonical_name.strip(), _now_iso()),
            )
            self._conn.commit()

    def is_recipient_verified(self, recipient_key: str, channel: str = "whatsapp") -> bool:
        key = (recipient_key or "").strip().lower()
        if not key:
            return False
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM confirmed_recipients WHERE recipient_key = ? AND channel = ?",
                (key, channel.strip().lower()),
            ).fetchone()
        return row is not None

    # ── Journal ───────────────────────────────────────────────────────────────

    def append_journal(self, entry: JournalEntry) -> int:
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO journal (task_id, event_type, tool, action_hash, summary, undo_ref, data_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry.task_id,
                    entry.event_type,
                    entry.tool,
                    entry.action_hash,
                    entry.summary,
                    entry.undo_ref,
                    json.dumps(entry.data),
                    entry.created_at.isoformat(),
                ),
            )
            self._conn.commit()
            return int(cur.lastrowid or 0)

    def get_journal(self, task_id: Optional[str] = None, limit: int = 100) -> List[JournalEntry]:
        with self._lock:
            if task_id:
                rows = self._conn.execute(
                    "SELECT * FROM journal WHERE task_id = ? ORDER BY entry_id DESC LIMIT ?",
                    (task_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM journal ORDER BY entry_id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
        return [
            JournalEntry(
                entry_id=r["entry_id"],
                task_id=r["task_id"],
                event_type=r["event_type"],
                tool=r["tool"],
                action_hash=r["action_hash"],
                summary=r["summary"],
                undo_ref=r["undo_ref"],
                data=json.loads(r["data_json"] or "{}"),
                created_at=_parse_dt(r["created_at"]),
            )
            for r in rows
        ]

    @staticmethod
    def _row_to_task(row: sqlite3.Row) -> TaskRecord:
        return TaskRecord(
            task_id=row["task_id"],
            parent_task_id=row["parent_task_id"],
            owner_role=row["owner_role"],
            origin=row["origin"],
            utterance=row["utterance"],
            state=TaskState(row["state"]),
            depends_on=json.loads(row["depends_on_json"] or "[]"),
            step_count=int(row["step_count"]),
            replan_count=int(row["replan_count"]),
            result_summary=row["result_summary"],
            evidence=json.loads(row["evidence_json"] or "{}"),
            error=row["error"],
            heartbeat_at=_parse_dt(row["heartbeat_at"]),
            created_at=_parse_dt(row["created_at"]),
            updated_at=_parse_dt(row["updated_at"]),
        )


def make_approval_request(
    *,
    approval_id: str,
    task_id: str,
    tool: str,
    risk_tier: Any,
    summary: str,
    target: str,
    action_hash: str,
    ttl_seconds: int = 60,
    provenance_warning: str = "",
) -> ApprovalRequest:
    now = datetime.now(timezone.utc)
    return ApprovalRequest(
        approval_id=approval_id,
        task_id=task_id,
        tool=tool,
        risk=risk_tier,
        summary=summary[:280],
        target=target[:200],
        provenance_warning=provenance_warning[:240],
        action_hash=action_hash,
        created_at=now,
        expires_at=now + timedelta(seconds=max(5, int(ttl_seconds))),
    )
