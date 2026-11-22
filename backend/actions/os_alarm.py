"""
actions/os_alarm.py — Attach/detach OS-owned alarm tasks.

Bujji DB keeps metadata. Windows Task Scheduler owns the trigger.
"""
from __future__ import annotations

import logging
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from memory.reminders import ReminderStore, IST
from platform_adapters.task_scheduler import TaskSchedulerPort, get_task_scheduler

logger = logging.getLogger("bujji.os_alarm")


def task_name_for(alarm_id: int) -> str:
    return f"BujjiAlarm_{int(alarm_id)}"


def attach_native_alarm(
    store: ReminderStore,
    alarm_id: int,
    fire_at_ist: datetime,
    scheduler: Optional[TaskSchedulerPort] = None,
) -> Optional[str]:
    sched = scheduler or get_task_scheduler()
    name = task_name_for(alarm_id)
    if fire_at_ist.tzinfo is None:
        fire_at_ist = fire_at_ist.replace(tzinfo=IST)
    local = fire_at_ist.astimezone()
    # Task Scheduler is minute-resolution; never schedule in the past minute.
    now = datetime.now().astimezone()
    if local <= now:
        local = now + timedelta(minutes=1)
        local = local.replace(second=0, microsecond=0)

    handler = Path(__file__).resolve().parent.parent / "alarm_handler.py"
    py = sys.executable
    args = f'"{handler}" --alarm-id {int(alarm_id)} --db "{store._db_path}"'
    try:
        if sched.exists(name):
            sched.delete(name)
        native_id = sched.create_once(name, local, py, args)
        store.set_native_task_id(alarm_id, native_id)
        logger.info(
            "[ALARM] id=%s user_time=%s native_at=%s task=%s db=%s result=SUCCESS",
            alarm_id, fire_at_ist.isoformat(), local.isoformat(), native_id, store._db_path,
        )
        return native_id
    except Exception as e:
        logger.error("[ALARM] native attach failed id=%s: %s", alarm_id, e)
        return None


def detach_native_alarm(
    store: ReminderStore,
    alarm_id: int,
    native_task_id: Optional[str] = None,
    scheduler: Optional[TaskSchedulerPort] = None,
) -> None:
    sched = scheduler or get_task_scheduler()
    name = native_task_id or task_name_for(alarm_id)
    try:
        sched.delete(name)
    except Exception as e:
        logger.warning("[ALARM] native detach failed id=%s: %s", alarm_id, e)


def detach_alarms(store: ReminderStore, items: list, scheduler: Optional[TaskSchedulerPort] = None) -> None:
    for item in items:
        detach_native_alarm(store, item["id"], item.get("native_task_id"), scheduler=scheduler)
