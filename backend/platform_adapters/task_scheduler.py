"""
platform_adapters/task_scheduler.py — Windows Task Scheduler allowlisted wrapper.

Never interpolates free-form user text into a shell. Only integer alarm ids
and known executable/script paths.
"""
from __future__ import annotations

import logging
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional, Protocol

logger = logging.getLogger("bujji.tasks")

_SAFE_NAME = re.compile(r"^BujjiAlarm_[A-Za-z0-9_]+$")


def is_test_mode() -> bool:
    """Return True if running under automated test conditions."""
    import os
    return (
        os.environ.get("BUJJI_TEST_MODE") == "1"
        or os.environ.get("BUJJI_DISABLE_OS_SCHEDULER") == "1"
        or "PYTEST_CURRENT_TEST" in os.environ
        or "pytest" in sys.modules
    )


class TaskSchedulerPort(Protocol):
    def create_once(self, task_name: str, run_at: datetime, execute: str, arguments: str) -> str: ...
    def delete(self, task_name: str) -> bool: ...
    def exists(self, task_name: str) -> bool: ...


class InMemoryTaskScheduler:
    """Test double — no OS side effects."""
    def __init__(self):
        self.tasks: dict[str, dict] = {}

    def create_once(self, task_name: str, run_at: datetime, execute: str, arguments: str) -> str:
        self.tasks[task_name] = {"run_at": run_at.isoformat(), "execute": execute, "arguments": arguments}
        return task_name

    def delete(self, task_name: str) -> bool:
        return self.tasks.pop(task_name, None) is not None

    def exists(self, task_name: str) -> bool:
        return task_name in self.tasks


class WindowsTaskScheduler:
    def create_once(self, task_name: str, run_at: datetime, execute: str, arguments: str) -> str:
        if is_test_mode():
            logger.warning("[ALARM] Blocked WindowsTaskScheduler.create_once in test mode name=%s", task_name)
            raise RuntimeError(
                f"Refusing to create Windows scheduled task {task_name!r} in test mode. "
                "Automated tests must use InMemoryTaskScheduler."
            )
        if not _SAFE_NAME.match(task_name):
            raise ValueError(f"refusing unsafe task name {task_name!r}")
        if ".." in execute or not Path(execute).is_file():
            raise ValueError(f"refusing missing executable {execute!r}")
        at = run_at.strftime("%Y-%m-%dT%H:%M:%S")
        # PowerShell Register-ScheduledTask — locale-safe local time
        ps = (
            f"$action = New-ScheduledTaskAction -Execute {self._ps_quote(execute)} "
            f"-Argument {self._ps_quote(arguments)}; "
            f"$trigger = New-ScheduledTaskTrigger -Once -At ([datetime]{self._ps_quote(at)}); "
            f"$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
            f"-StartWhenAvailable; "
            f"Register-ScheduledTask -TaskName {self._ps_quote(task_name)} "
            f"-Action $action -Trigger $trigger -Settings $settings -Force | Out-Null; "
            f"'OK'"
        )
        r = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
            capture_output=True, text=True, timeout=20,
        )
        if r.returncode != 0 or "OK" not in (r.stdout or ""):
            err = (r.stderr or r.stdout or "schtasks failed").strip()
            logger.error("[ALARM] native create failed name=%s err=%s", task_name, err)
            raise RuntimeError(err)
        logger.info("[ALARM] native task created name=%s at=%s", task_name, at)
        return task_name

    def delete(self, task_name: str) -> bool:
        if is_test_mode():
            logger.warning("[ALARM] Blocked WindowsTaskScheduler.delete in test mode name=%s", task_name)
            return False
        if not _SAFE_NAME.match(task_name):
            return False
        r = subprocess.run(
            ["schtasks", "/Delete", "/TN", task_name, "/F"],
            capture_output=True, text=True, timeout=15,
        )
        ok = r.returncode == 0
        logger.info("[ALARM] native task delete name=%s ok=%s", task_name, ok)
        return ok

    def exists(self, task_name: str) -> bool:
        if is_test_mode():
            logger.warning("[ALARM] Blocked WindowsTaskScheduler.exists in test mode name=%s", task_name)
            return False
        if not _SAFE_NAME.match(task_name):
            return False
        r = subprocess.run(
            ["schtasks", "/Query", "/TN", task_name],
            capture_output=True, text=True, timeout=15,
        )
        return r.returncode == 0

    @staticmethod
    def _ps_quote(s: str) -> str:
        return "'" + s.replace("'", "''") + "'"


_default: Optional[TaskSchedulerPort] = None


def get_task_scheduler() -> TaskSchedulerPort:
    global _default
    if is_test_mode():
        if _default is None or isinstance(_default, WindowsTaskScheduler):
            _default = InMemoryTaskScheduler()
        return _default

    if _default is None:
        _default = WindowsTaskScheduler()
    return _default


def set_task_scheduler(sched: TaskSchedulerPort) -> None:
    global _default
    _default = sched
