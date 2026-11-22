"""
memory/reminders.py — Phase 6B.1: Unified Scheduling Engine.

Supports three event types stored in the same 'reminders' SQLite table:
  reminder  - "Remind me at 7 PM to call mom"
  alarm     - "Set an alarm for 6 AM"
  timer     - "Set a timer for 10 minutes"

All fire times stored as UTC ISO-8601 strings in SQLite.
User-facing times interpreted in Asia/Kolkata (IST = UTC+5:30).

Scheduler polls every 5 seconds for accuracy on short timers.
FireCallback signature: (message: str, language: str, event_type: str) -> None
"""
from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

logger = logging.getLogger("bujji.reminders")

# ── Asia/Kolkata offset (UTC+5:30) ─────────────────────────────────────────────
IST = timezone(timedelta(hours=5, minutes=30), name="IST")

# ── Repeat deltas ──────────────────────────────────────────────────────────────
_REPEAT_DELTA: Dict[str, timedelta] = {
    "hourly": timedelta(hours=1),
    "daily":  timedelta(days=1),
    "weekly": timedelta(weeks=1),
}

VALID_EVENT_TYPES = frozenset({"reminder", "alarm", "timer"})
VALID_REPEAT      = frozenset({"hourly", "daily", "weekly", None})


# ── UTC / IST helpers ──────────────────────────────────────────────────────────

def utc_now() -> datetime:
    """Return current UTC datetime (timezone-aware)."""
    return datetime.now(timezone.utc)


def utc_now_iso() -> str:
    """Return current UTC as naive ISO-8601 string for SQLite storage."""
    return datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")


def to_utc_iso(dt: datetime) -> str:
    """
    Convert datetime to UTC ISO-8601 string for storage.
    If aware: converts to UTC. If naive: treats as already UTC.
    """
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.isoformat(timespec="seconds")


def parse_utc_iso(s: str) -> datetime:
    """Parse naive UTC ISO-8601 string back to naive UTC datetime."""
    return datetime.fromisoformat(s)


def to_ist(dt_utc_naive: datetime) -> datetime:
    """Convert naive UTC datetime to IST-aware datetime."""
    return dt_utc_naive.replace(tzinfo=timezone.utc).astimezone(IST)


def format_ist(dt_utc_naive: datetime) -> str:
    """Format a naive UTC datetime as human-readable IST string."""
    ist = to_ist(dt_utc_naive)
    formatted = ist.strftime("%I:%M %p IST").lstrip("0")
    return formatted if formatted else "12:00 AM IST"


def ist_now() -> datetime:
    """Current time as IST-aware datetime."""
    return datetime.now(IST)



class ReminderStore:
    """
    Thread-safe CRUD store for the reminders table (Phase 6B.1).
    Supports event_type: 'reminder' | 'alarm' | 'timer'.
    Backward-compatible: existing rows without event_type treated as 'reminder'.
    Uses the same SQLite file as LongTermMemory.
    """

    def __init__(self, user_id: str, db_path: Path):
        self.user_id  = str(user_id)
        self._db_path = Path(db_path)
        self._lock    = threading.Lock()
        self._conn    = sqlite3.connect(
            str(self._db_path),
            check_same_thread=False,
            isolation_level=None,   # autocommit
        )
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=NORMAL")
        self._ensure_event_type_column()
        self._ensure_native_task_column()
        logger.info(
            "ReminderStore ready | user=%s | db=%s",
            self.user_id[:8], self._db_path.name,
        )

    def _ensure_event_type_column(self) -> None:
        """Add event_type column if not present — idempotent, never crashes startup."""
        with self._lock:
            cols = {row[1] for row in self._conn.execute("PRAGMA table_info(reminders)")}
            if "event_type" not in cols:
                try:
                    self._conn.execute(
                        "ALTER TABLE reminders ADD COLUMN event_type TEXT DEFAULT 'reminder'"
                    )
                    self._conn.execute(
                        "UPDATE reminders SET event_type='reminder' WHERE event_type IS NULL"
                    )
                    logger.info("ReminderStore: added event_type column to reminders table")
                except Exception as e:
                    logger.warning("ReminderStore: could not add event_type column: %s", e)

    def _ensure_native_task_column(self) -> None:
        with self._lock:
            cols = {row[1] for row in self._conn.execute("PRAGMA table_info(reminders)")}
            if "native_task_id" not in cols:
                try:
                    self._conn.execute("ALTER TABLE reminders ADD COLUMN native_task_id TEXT")
                    logger.info("ReminderStore: added native_task_id column")
                except Exception as e:
                    logger.warning("ReminderStore: could not add native_task_id: %s", e)

    def set_native_task_id(self, reminder_id: int, task_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE reminders SET native_task_id=? WHERE id=? AND user_id=?",
                (task_id, reminder_id, self.user_id),
            )

    def get(self, reminder_id: int) -> Optional[Dict]:
        with self._lock:
            row = self._conn.execute(
                "SELECT id, message, remind_at, language, repeat, created_at, "
                "COALESCE(event_type,'reminder'), native_task_id, active "
                "FROM reminders WHERE id=? AND user_id=?",
                (reminder_id, self.user_id),
            ).fetchone()
        if not row:
            return None
        return {
            "id": row[0], "message": row[1], "remind_at": row[2], "language": row[3],
            "repeat": row[4], "created_at": row[5], "event_type": row[6],
            "native_task_id": row[7], "active": row[8],
        }

    def find_duplicate_alarm(self, fire_iso: str) -> Optional[Dict]:
        """Prevent two OS tasks for the same UTC minute."""
        prefix = fire_iso[:16]  # YYYY-MM-DDTHH:MM
        with self._lock:
            row = self._conn.execute(
                "SELECT id, message, remind_at, native_task_id "
                "FROM reminders WHERE user_id=? AND active=1 "
                "AND COALESCE(event_type,'reminder')='alarm' "
                "AND remind_at LIKE ?",
                (self.user_id, prefix + "%"),
            ).fetchone()
        if not row:
            return None
        return {"id": row[0], "message": row[1], "remind_at": row[2], "native_task_id": row[3]}

    def add(
        self,
        message:    str,
        remind_at:  datetime,
        event_type: str  = "reminder",
        language:   str  = "en",
        repeat:     Optional[str] = None,
    ) -> int:
        """
        Insert a new scheduled event. Returns the new row id.

        remind_at may be UTC-aware, IST-aware, or naive UTC — all converted correctly.
        Raises ValueError for invalid event_type or repeat values.
        """
        if event_type not in VALID_EVENT_TYPES:
            raise ValueError(f"event_type must be one of {set(VALID_EVENT_TYPES)}, got {event_type!r}")
        if repeat not in VALID_REPEAT:
            raise ValueError(f"repeat must be one of {set(VALID_REPEAT)}, got {repeat!r}")

        now_iso  = utc_now_iso()
        fire_iso = to_utc_iso(remind_at)
        msg      = message.strip()[:512]

        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO reminders "
                "(user_id, message, remind_at, language, repeat, created_at, active, event_type) "
                "VALUES (?, ?, ?, ?, ?, ?, 1, ?)",
                (self.user_id, msg, fire_iso, language, repeat, now_iso, event_type),
            )
            row_id = cur.lastrowid

        logger.info(
            "[%s] #%d saved: %r -> fires %s UTC (repeat=%s lang=%s)",
            event_type, row_id, msg[:60], fire_iso, repeat, language,
        )
        return row_id

    def _get_due(
        self,
        event_type_filter: Optional[str] = None,
        repeating: bool = False,
    ) -> List[Dict]:
        """Internal: fetch due events optionally filtered by type."""
        now_iso = utc_now_iso()
        conditions = ["user_id=?", "active=1", "remind_at<=?"]
        params: list = [self.user_id, now_iso]

        if repeating:
            conditions.append("repeat IS NOT NULL")
        else:
            conditions.append("repeat IS NULL")

        if event_type_filter:
            conditions.append("COALESCE(event_type,'reminder')=?")
            params.append(event_type_filter)

        sql = (
            "SELECT id, message, remind_at, language, repeat, "
            "COALESCE(event_type,'reminder'), native_task_id "
            "FROM reminders WHERE " + " AND ".join(conditions) +
            " ORDER BY remind_at ASC"
        )
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            {"id": r[0], "message": r[1], "remind_at": r[2],
             "language": r[3], "repeat": r[4], "event_type": r[5],
             "native_task_id": r[6] if len(r) > 6 else None}
            for r in rows
        ]

    def get_due(self) -> List[Dict]:
        """Return all active due one-shot events (any type)."""
        return self._get_due(repeating=False)

    def get_due_repeating(self) -> List[Dict]:
        """Return all active due repeating events (any type)."""
        return self._get_due(repeating=True)

    def get_due_by_type(self, event_type: str) -> List[Dict]:
        """Return one-shot due events of a specific type."""
        return self._get_due(event_type_filter=event_type, repeating=False)

    def mark_fired(self, reminder_id: int, reschedule_to: Optional[datetime] = None) -> None:
        """Mark event as fired. Repeating: reschedule. One-shot: deactivate."""
        now_iso = utc_now_iso()
        with self._lock:
            if reschedule_to is not None:
                self._conn.execute(
                    "UPDATE reminders SET fired_at=?, remind_at=? WHERE id=?",
                    (now_iso, to_utc_iso(reschedule_to), reminder_id),
                )
            else:
                self._conn.execute(
                    "UPDATE reminders SET fired_at=?, active=0 WHERE id=?",
                    (now_iso, reminder_id),
                )

    def list_active(self, event_type: Optional[str] = None) -> List[Dict]:
        """Return all active events, optionally filtered by type."""
        conditions = ["user_id=?", "active=1"]
        params: list = [self.user_id]
        if event_type:
            conditions.append("COALESCE(event_type,'reminder')=?")
            params.append(event_type)
        sql = (
            "SELECT id, message, remind_at, language, repeat, created_at, "
            "COALESCE(event_type,'reminder'), native_task_id "
            "FROM reminders WHERE " + " AND ".join(conditions) +
            " ORDER BY remind_at ASC"
        )
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            {"id": r[0], "message": r[1], "remind_at": r[2], "language": r[3],
             "repeat": r[4], "created_at": r[5], "event_type": r[6],
             "native_task_id": r[7] if len(r) > 7 else None}
            for r in rows
        ]

    def cancel(self, reminder_id: int) -> bool:
        """Cancel (deactivate) a specific event by id. Returns True if found."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE reminders SET active=0 WHERE id=? AND user_id=?",
                (reminder_id, self.user_id),
            )
            return cur.rowcount > 0

    def cancel_by_keyword(self, keyword: str, event_type: Optional[str] = None) -> int:
        """Cancel active events whose message contains keyword."""
        conditions = ["user_id=?", "active=1", "LOWER(message) LIKE ?"]
        params: list = [self.user_id, f"%{keyword.lower()}%"]
        if event_type:
            conditions.append("COALESCE(event_type,'reminder')=?")
            params.append(event_type)
        sql = "UPDATE reminders SET active=0 WHERE " + " AND ".join(conditions)
        with self._lock:
            cur = self._conn.execute(sql, params)
            count = cur.rowcount
        if count:
            logger.info("Cancelled %d event(s) matching %r (type=%s)", count, keyword, event_type)
        return count

    def cancel_all_by_type(self, event_type: str) -> int:
        """Cancel all active events of a specific type."""
        with self._lock:
            cur = self._conn.execute(
                "UPDATE reminders SET active=0 "
                "WHERE user_id=? AND active=1 AND COALESCE(event_type,'reminder')=?",
                (self.user_id, event_type),
            )
            count = cur.rowcount
        logger.info("Cancelled all %d active %s(s)", count, event_type)
        return count

    def get_next(self, event_type: Optional[str] = None) -> Optional[Dict]:
        """Return the soonest upcoming active event (for 'how long until...')."""
        conditions = ["user_id=?", "active=1"]
        params: list = [self.user_id]
        if event_type:
            conditions.append("COALESCE(event_type,'reminder')=?")
            params.append(event_type)
        sql = (
            "SELECT id, message, remind_at, COALESCE(event_type,'reminder') "
            "FROM reminders WHERE " + " AND ".join(conditions) +
            " ORDER BY remind_at ASC LIMIT 1"
        )
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        if row is None:
            return None
        return {"id": row[0], "message": row[1], "remind_at": row[2], "event_type": row[3]}

    def close(self) -> None:
        try:
            self._conn.close()
        except Exception:
            pass


# ── FireCallback ───────────────────────────────────────────────────────────────

# Signature: fire_callback(message: str, language: str, event_type: str) -> None
FireCallback = Callable[[str, str, str], None]


# ── ReminderScheduler ──────────────────────────────────────────────────────────

class ReminderScheduler:
    """
    Background daemon thread. Polls every POLL_INTERVAL_SECONDS and fires
    due events via fire_callback(message, language, event_type).

    5s poll gives <5s latency on short timers with negligible CPU overhead.
    """

    POLL_INTERVAL_SECONDS = 5   # Reduced from 30 for timer accuracy

    def __init__(self, store: ReminderStore, fire_callback: FireCallback):
        self._store    = store
        self._callback = fire_callback
        self._stop     = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            logger.warning("ReminderScheduler already running")
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="bujji-scheduler",
            daemon=True,
        )
        self._thread.start()
        logger.info(
            "ReminderScheduler started (poll every %ds)",
            self.POLL_INTERVAL_SECONDS,
        )

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        logger.info("ReminderScheduler stopped")

    def _loop(self) -> None:
        logger.debug("Scheduler loop started")
        while not self._stop.is_set():
            try:
                self._check_and_fire()
            except Exception as e:
                logger.error("ReminderScheduler._check_and_fire error: %s", e, exc_info=True)
            self._stop.wait(timeout=self.POLL_INTERVAL_SECONDS)
        logger.debug("Scheduler loop exited")

    def _check_and_fire(self) -> None:
        # One-shot events
        for event in self._store.get_due():
            self._fire(event, reschedule_to=None)
        # Repeating events
        for event in self._store.get_due_repeating():
            delta     = _REPEAT_DELTA.get(event.get("repeat") or "", timedelta(days=1))
            next_time = parse_utc_iso(event["remind_at"]) + delta
            self._fire(event, reschedule_to=next_time)

    def _fire(self, event: Dict, reschedule_to: Optional[datetime]) -> None:
        eid   = event["id"]
        msg   = event["message"]
        lang  = event.get("language", "en")
        etype = event.get("event_type", "reminder")
        # OS-owned alarms must not also fire from the in-process poller.
        if etype == "alarm" and event.get("native_task_id"):
            logger.debug("Skipping in-process fire for OS alarm #%s task=%s", event["id"], event.get("native_task_id"))
            return

        try:
            print(f"\n  +== [{etype.upper()}] BUJJI #{eid} ==+")
            print(f"  |  {msg}")
            print(f"  +{'='*30}+\n")
        except Exception:
            pass

        logger.info(
            "Firing %s #%d: %r (lang=%s repeat=%s)",
            etype, eid, msg[:60], lang, event.get("repeat"),
        )

        # ── Windows toast notification + sound ────────────────────────────────
        # Shows a native Windows notification even if Bujji is in the background.
        # Runs in a separate thread so it never blocks the scheduler loop.
        def _show_toast():
            try:
                import platform as _plat
                if _plat.system() != "Windows":
                    return
                _titles = {
                    "alarm":    "⏰ Alarm!",
                    "timer":    "⏱ Timer Done!",
                    "reminder": "🔔 Reminder",
                }
                _sounds = {
                    "alarm":    "ms-winsoundevent:Notification.Looping.Alarm",
                    "timer":    "ms-winsoundevent:Notification.Looping.Alarm2",
                    "reminder": "ms-winsoundevent:Notification.Default",
                }
                title  = _titles.get(etype, "🔔 Bujji")
                sound  = _sounds.get(etype, "ms-winsoundevent:Notification.Default")
                try:
                    from winotify import Notification, audio as _audio
                    toast = Notification(
                        app_id="Bujji AI Assistant",
                        title=title,
                        msg=msg,
                        duration="long",
                    )
                    # Map our sound string to winotify audio attribute
                    _sound_map = {
                        "ms-winsoundevent:Notification.Looping.Alarm":  "LoopingAlarm",
                        "ms-winsoundevent:Notification.Looping.Alarm2": "LoopingAlarm2",
                        "ms-winsoundevent:Notification.Default":        "Default",
                    }
                    _attr = _sound_map.get(sound, "Default")
                    toast.set_audio(_audio.__dict__.get(_attr, _audio.Default), loop=False)
                    toast.show()
                    logger.info("Toast notification shown for %s #%d", etype, eid)
                except Exception as e1:
                    logger.warning("winotify failed: %s — trying winsound", e1)
                    # Fallback: play Windows system alarm sound
                    try:
                        import winsound, ctypes
                        if etype in ("alarm", "timer"):
                            # MB_ICONEXCLAMATION sound
                            ctypes.windll.user32.MessageBeep(0x30)
                        else:
                            ctypes.windll.user32.MessageBeep(0)
                    except Exception:
                        pass
            except Exception as e:
                logger.warning("Toast notification failed: %s", e)

        threading.Thread(target=_show_toast, daemon=True, name="bujji-toast").start()

        # ── Call voice TTS callback ────────────────────────────────────────────
        try:
            self._callback(msg, lang, etype)
        except Exception as e:
            logger.error("fire_callback failed for %s #%d: %s", etype, eid, e)

        self._store.mark_fired(eid, reschedule_to=reschedule_to)



