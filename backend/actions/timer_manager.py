"""
actions/timer_manager.py -- Timer actions backed by memory/reminders.py.
Thin wrapper over ReminderStore. No new storage, no duplicate scheduler.
"""
from __future__ import annotations
import logging
from datetime import timedelta
from typing import Optional

from memory.reminders import ReminderStore, ist_now, parse_utc_iso, format_ist, utc_now, to_utc_iso
from actions.models import ActionResult, ActionType

logger = logging.getLogger("bujji.actions.timer_manager")


class TimerManager:
    def __init__(self, store: ReminderStore):
        self._store = store

    def set_timer(self, duration_seconds: int, language: str = "en") -> ActionResult:
        if duration_seconds <= 0:
            return ActionResult(success=False, action=ActionType.SET_TIMER,
                                message="I couldn't understand that timer duration. Please give a positive duration.")
        now_ist  = ist_now()
        fire_ist = now_ist + timedelta(seconds=duration_seconds)
        h, rem = divmod(duration_seconds, 3600)
        m, s   = divmod(rem, 60)
        # Build hyphenated label: "5-minute timer", "30-second timer", "1-hour timer"
        if h and not m and not s:
            label = f"{h}-hour"
        elif m and not h and not s:
            label = f"{m}-minute"
        elif s and not h and not m:
            label = f"{s}-second"
        else:
            # Mixed durations: "1 hour 30 minutes"
            parts = []
            if h: parts.append(f"{h} hour{'s' if h > 1 else ''}")
            if m: parts.append(f"{m} minute{'s' if m > 1 else ''}")
            if s: parts.append(f"{s} second{'s' if s > 1 else ''}")
            label = " ".join(parts) or "timer"
        try:
            rid = self._store.add(message=f"{label} timer", remind_at=fire_ist,
                                  event_type="timer", language=language)
        except Exception as e:
            logger.error("TimerManager.set_timer failed: %s", e)
            return ActionResult(success=False, action=ActionType.SET_TIMER,
                                message=f"Sorry, I couldn't save the timer: {e}")
        try:
            from actions.os_alarm import attach_native_alarm
            attach_native_alarm(self._store, rid, fire_ist)
        except Exception as e:
            logger.warning("Failed to attach native timer task: %s", e)
        try:
            import os
            os.startfile("ms-clock:timer")
        except Exception:
            pass
        fire_utc_naive = parse_utc_iso(to_utc_iso(fire_ist))
        fire_str = format_ist(fire_utc_naive)
        return ActionResult(success=True, action=ActionType.SET_TIMER,
                            message=f"Done. I've set a {label} timer. I'll alert you at {fire_str}. (#{rid})",
                            data={"id": rid, "duration_seconds": duration_seconds, "label": label})

    def cancel_timer(self, keyword: Optional[str] = None) -> ActionResult:
        try:
            from actions.os_alarm import detach_alarms
            items = self._store.list_active(event_type="timer")
            if keyword:
                items = [i for i in items if keyword.lower() in (i.get("message") or "").lower()]
            detach_alarms(self._store, items)
        except Exception as e:
            logger.warning("Failed to detach native timer tasks: %s", e)
        count = (self._store.cancel_by_keyword(keyword, event_type="timer") if keyword
                 else self._store.cancel_all_by_type("timer"))
        if count:
            return ActionResult(success=True, action=ActionType.CANCEL_TIMER,
                                message=f"Cancelled {count} timer{'s' if count > 1 else ''}.",
                                data={"cancelled": count})
        return ActionResult(success=False, action=ActionType.CANCEL_TIMER,
                            message="You have no active timers to cancel.")

    def get_status(self) -> ActionResult:
        nxt = self._store.get_next(event_type="timer")
        if nxt is None:
            return ActionResult(success=True, action=ActionType.GET_TIMER_STATUS,
                                message="You have no active timers.")
        now   = utc_now().replace(tzinfo=None)
        fire  = parse_utc_iso(nxt["remind_at"])
        total = int(max(0, (fire - now).total_seconds()))
        h, rem = divmod(total, 3600)
        m, s   = divmod(rem, 60)
        parts = []
        if h: parts.append(f"{h} hour{'s' if h > 1 else ''}")
        if m: parts.append(f"{m} minute{'s' if m > 1 else ''}")
        if s and not h: parts.append(f"{s} second{'s' if s > 1 else ''}")
        left = " ".join(parts) or "any moment now"
        return ActionResult(success=True, action=ActionType.GET_TIMER_STATUS,
                            message=f"Your timer fires in {left}.",
                            data={"time_left_seconds": total, "message": nxt["message"]})
