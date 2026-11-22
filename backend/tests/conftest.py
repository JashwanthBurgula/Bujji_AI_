"""
backend/tests/conftest.py -- Pytest configuration and safety guard fixtures.

TARGETED SAFETY GUARDS:
1. Environment-level safeguards: BUJJI_TEST_MODE=1, BUJJI_DISABLE_OS_SCHEDULER=1.
2. In-memory task scheduler enforcement: set_task_scheduler(InMemoryTaskScheduler()).
3. Targeted OS side-effect guards:
   - os.startfile (GUI app launch / protocol schemes)
   - webbrowser.open / open_new / open_new_tab
   - schtasks / powershell ScheduledTask commands (blocked fail-safe)
   - Known desktop GUI launchers (notepad, calc, chrome)
4. Normal subprocess pass-through for python and non-OS-modifying commands.
5. Database sandboxing: prevents accidental writes to production bujji_memory.db.
"""
from __future__ import annotations

import os
import pathlib
import sys
import tempfile
import sqlite3
import subprocess
import unittest.mock as mock
import pytest


_LIVE_CONTACTS_DB = (pathlib.Path(__file__).resolve().parent.parent.parent / "data" / "contacts.db").resolve()
_ORIG_SQLITE_CONNECT = sqlite3.connect


def _guarded_sqlite_connect(database, *args, **kwargs):
    try:
        db_path = pathlib.Path(str(database)).resolve()
        if db_path == _LIVE_CONTACTS_DB:
            raise PermissionError(
                f"Access to live contacts database ({_LIVE_CONTACTS_DB}) is strictly forbidden during tests! Use a temporary database."
            )
    except PermissionError:
        raise
    except Exception:
        pass
    return _ORIG_SQLITE_CONNECT(database, *args, **kwargs)


sqlite3.connect = _guarded_sqlite_connect

_SESSION_TEMP_DIR = tempfile.TemporaryDirectory()
_SESSION_SANDBOX_CONTACTS_DB = pathlib.Path(_SESSION_TEMP_DIR.name) / "sandbox_contacts.db"
os.environ.setdefault("BUJJI_CONTACTS_DB_PATH", str(_SESSION_SANDBOX_CONTACTS_DB))


_RAW_SUBPROCESS_RUN = subprocess.run


def get_bujji_scheduled_tasks() -> set[str]:
    """Return set of current Windows Scheduled Task names starting with Bujji."""
    if sys.platform != "win32":
        return set()
    try:
        proc = _RAW_SUBPROCESS_RUN(
            ["schtasks.exe", "/query", "/fo", "csv", "/nh"],
            capture_output=True,
            text=True,
            check=False,
            timeout=25,
        )
        if proc.returncode != 0:
            return set()
        tasks = set()
        for line in proc.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = [p.strip('"\t ') for p in line.split('","')]
            if parts:
                name = parts[0].strip('"').lstrip('\\')
                if name.startswith("Bujji"):
                    tasks.add(name)
        return tasks
    except Exception:
        return set()


@pytest.fixture(scope="session", autouse=True)
def scheduled_task_leak_guard():
    """
    Session-scoped safety guard that records Bujji scheduled tasks before and after
    the test session, failing the session if any new scheduled tasks leaked.
    """
    initial_tasks = get_bujji_scheduled_tasks()
    yield
    final_tasks = get_bujji_scheduled_tasks()
    live_allowed_prefixes = ("BujjiAI_AlwaysActive", "BujjiAlarm_")
    new_tasks = {
        t for t in (final_tasks - initial_tasks)
        if not any(t.startswith(prefix) for prefix in live_allowed_prefixes)
    }
    if new_tasks:
        pytest.fail(
            f"Scheduled task leak detected! New Bujji scheduled task(s) created during test session: {sorted(new_tasks)}"
        )


_KNOWN_DESKTOP_APPS = {
    "notepad.exe", "notepad", "calc.exe", "calculator", "calc",
    "chrome.exe", "chrome", "msedge.exe", "msedge", "mspaint.exe", "mspaint",
}


def _is_task_scheduler_cmd(cmd: str | list | tuple) -> bool:
    """Return True if command targets Windows Task Scheduler."""
    cmd_str = " ".join(str(c) for c in cmd) if isinstance(cmd, (list, tuple)) else str(cmd)
    lower = cmd_str.lower()
    return "schtasks" in lower or "scheduledtask" in lower or "register-scheduledtask" in lower


def _is_desktop_app_launch(cmd: str | list | tuple) -> bool:
    """Return True if command directly launches a desktop GUI application."""
    if isinstance(cmd, (list, tuple)) and len(cmd) > 0:
        base = pathlib.Path(str(cmd[0])).name.lower()
        return base in _KNOWN_DESKTOP_APPS
    if isinstance(cmd, str):
        parts = cmd.strip().split()
        if parts:
            base = pathlib.Path(parts[0]).name.lower()
            return base in _KNOWN_DESKTOP_APPS
    return False


@pytest.fixture(autouse=True, scope="function")
def test_safety_guard(monkeypatch, tmp_path):
    """
    Targeted autouse safety guard to prevent tests from executing real side effects
    on the host operating system while preserving meaningful subprocess assertions.
    """
    # 1. Enforce environment-level test mode
    monkeypatch.setenv("BUJJI_TEST_MODE", "1")
    monkeypatch.setenv("BUJJI_DISABLE_OS_SCHEDULER", "1")

    # 2. Database sandboxing -- isolate from production bujji_memory.db & contacts.db
    sandbox_db = tmp_path / "sandboxed_bujji_memory.db"
    monkeypatch.setenv("BUJJI_DB_PATH", str(sandbox_db))
    monkeypatch.setenv("BUJJI_MEMORY_DB", str(sandbox_db))
    sandbox_contacts_db = tmp_path / "sandboxed_contacts.db"
    monkeypatch.setenv("BUJJI_CONTACTS_DB_PATH", str(sandbox_contacts_db))

    # 3. Patch os.startfile (protocol handlers like ms-clock:alarm)
    if hasattr(os, "startfile"):
        monkeypatch.setattr(os, "startfile", lambda *a, **kw: None)

    # 4. Patch webbrowser
    import webbrowser
    monkeypatch.setattr(webbrowser, "open", lambda *a, **kw: True)
    monkeypatch.setattr(webbrowser, "open_new", lambda *a, **kw: True)
    monkeypatch.setattr(webbrowser, "open_new_tab", lambda *a, **kw: True)

    # 5. Patch platform task scheduler with InMemoryTaskScheduler
    try:
        from platform_adapters.task_scheduler import InMemoryTaskScheduler, set_task_scheduler
        set_task_scheduler(InMemoryTaskScheduler())
    except Exception:
        pass

    # 6. Targeted subprocess guards (scheduler & desktop apps) without blanket suppression
    import subprocess
    real_popen = subprocess.Popen
    real_run = subprocess.run

    def safe_popen(*args, **kwargs):
        cmd = args[0] if args else kwargs.get("args")
        # Block desktop app launches if unmocked
        if _is_desktop_app_launch(cmd):
            mock_proc = mock.MagicMock()
            mock_proc.pid = 99999
            mock_proc.poll.return_value = 0
            mock_proc.returncode = 0
            mock_proc.communicate.return_value = (b"", b"")
            return mock_proc

        return real_popen(*args, **kwargs)

    def safe_run(*args, **kwargs):
        cmd = args[0] if args else kwargs.get("args")
        # Intercept Windows Task Scheduler commands (schtasks, powershell ScheduledTask)
        if _is_task_scheduler_cmd(cmd):
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout="OK\nSUCCESS: Mocked task scheduler",
                stderr="",
            )

        # Intercept direct desktop app launches if unmocked
        if _is_desktop_app_launch(cmd):
            return subprocess.CompletedProcess(
                args=cmd,
                returncode=0,
                stdout="Mocked app launch",
                stderr="",
            )

        # Pass through all other subprocess executions (Python, git, tools)
        return real_run(*args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", safe_popen)
    monkeypatch.setattr(subprocess, "run", safe_run)
    yield
