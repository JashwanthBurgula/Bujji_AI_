"""
actions/alarm_manager.py -- Alarms: ReminderStore metadata + OS Task Scheduler trigger.
"""
from __future__ import annotations
import logging
from typing import Optional

from memory.reminders import ReminderStore, parse_utc_iso, format_ist, to_utc_iso
from actions.models import ActionResult, ActionType
from actions.os_alarm import attach_native_alarm, detach_alarms
from platform_adapters.task_scheduler import TaskSchedulerPort, get_task_scheduler

logger = logging.getLogger("bujji.actions.alarm_manager")


class AlarmManager:
    def __init__(self, store: ReminderStore, scheduler: Optional[TaskSchedulerPort] = None):
        self._store = store
        self._sched = scheduler or get_task_scheduler()

    def set_alarm(self, time_str: str, language: str = "en") -> ActionResult:
        from tools.schedule_tool import _parse_fire_time
        fire_ist = _parse_fire_time(time_str, "alarm")
        if fire_ist is None:
            return ActionResult(success=False, action=ActionType.SET_ALARM,
                                message=f"I couldn't understand the alarm time: '{time_str}'. "
                                        "Try: 'set alarm for 7 AM' or 'set alarm at 6:30 AM tomorrow'.",
                                data={"status": "INVALID_REQUEST"})
        fire_iso = to_utc_iso(fire_ist)
        dup = self._store.find_duplicate_alarm(fire_iso)
        if dup:
            logger.info("[ALARM] duplicate prevented existing_id=%s at=%s", dup["id"], fire_iso)
            fire_str = format_ist(parse_utc_iso(dup["remind_at"]))
            return ActionResult(
                success=True, action=ActionType.SET_ALARM,
                message=f"You already have an alarm for {fire_str}. (#{dup['id']})",
                data={"status": "SUCCESS", "id": dup["id"], "duplicate": True,
                      "native_task_id": dup.get("native_task_id")},
            )
        try:
            rid = self._store.add(message="Alarm", remind_at=fire_ist,
                                  event_type="alarm", language=language)
        except Exception as e:
            logger.error("AlarmManager.set_alarm failed: %s", e)
            return ActionResult(success=False, action=ActionType.SET_ALARM,
                                message=f"Sorry, I couldn't save the alarm: {e}",
                                data={"status": "RUNTIME_ERROR"})
        native = attach_native_alarm(self._store, rid, fire_ist, scheduler=self._sched)
        try:
            import os
            os.startfile("ms-clock:alarm")
        except Exception:
            pass
        fire_utc_naive = parse_utc_iso(to_utc_iso(fire_ist))
        fire_str = format_ist(fire_utc_naive)
        if not native:
            return ActionResult(
                success=True, action=ActionType.SET_ALARM,
                message=(
                    f"Alarm saved for {fire_str} (#{rid}), but I couldn't register a Windows "
                    "scheduled task. It will only ring while Bujji is running."
                ),
                data={"status": "PARTIAL_SUCCESS", "id": rid, "native_task_id": None,
                      "timezone": "Asia/Kolkata"},
            )
        return ActionResult(
            success=True, action=ActionType.SET_ALARM,
            message=f"Alarm set for {fire_str}.",
            data={"status": "SUCCESS", "id": rid, "native_task_id": native,
                  "timezone": "Asia/Kolkata", "scheduled_time": fire_ist.isoformat()},
        )

    def cancel_alarm(self, keyword: Optional[str] = None) -> ActionResult:
        items = self._store.list_active(event_type="alarm")
        if keyword:
            kw = keyword.lower()
            items = [i for i in items if kw in (i.get("message") or "").lower()
                     or kw in (i.get("remind_at") or "")]
        if not items:
            return ActionResult(success=False, action=ActionType.CANCEL_ALARM,
                                message="You have no active alarms to cancel.",
                                data={"status": "NOT_FOUND"})
        detach_alarms(self._store, items, scheduler=self._sched)
        if keyword:
            count = self._store.cancel_by_keyword(keyword, event_type="alarm")
        else:
            count = self._store.cancel_all_by_type("alarm")
        return ActionResult(success=True, action=ActionType.CANCEL_ALARM,
                            message="Alarm cancelled." if count == 1 else f"Cancelled {count} alarms.",
                            data={"status": "SUCCESS", "deleted": count})

    def list_alarms(self) -> ActionResult:
        items = self._store.list_active(event_type="alarm")
        if not items:
            return ActionResult(success=True, action=ActionType.LIST_ALARMS,
                                message="You have no active alarms.")
        lines = ["Your active alarms:"]
        for r in items:
            fire_str = format_ist(parse_utc_iso(r["remind_at"]))
            line = f"  #{r['id']}: {fire_str}"
            if r.get("native_task_id"):
                line += " (Windows)"
            if r.get("repeat"):
                line += f" (repeats {r['repeat']})"
            lines.append(line)
        return ActionResult(success=True, action=ActionType.LIST_ALARMS,
                            message="\n".join(lines), data={"count": len(items)})
