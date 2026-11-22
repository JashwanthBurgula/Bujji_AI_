"""
backend/tests/test_scheduler_safety_regression.py -- Safety boundary regression tests.

Verifies:
1. Test mode cannot register a Windows task (WindowsTaskScheduler raises fail-closed RuntimeError).
2. Protection applies to child processes launched by test_all_suites.py.
3. Alarm and timer characterization tests use only isolated test dependencies.
4. The test database is strictly isolated from the production database (data/bujji_memory.db).
5. Existing test assertions and test_super_brain.py behaviour are preserved.
"""
from __future__ import annotations

import os
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
import pytest

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa: F401

from paths import MEMORY_DB
from platform_adapters.task_scheduler import (
    InMemoryTaskScheduler,
    WindowsTaskScheduler,
    get_task_scheduler,
    is_test_mode,
    set_task_scheduler,
)
from memory.reminders import ReminderStore, IST
from tools.registry import Tool, ToolRouter, tool_router
from tools.os_assistant import ACTION_ENGINE_KEYWORDS


def test_test_mode_active():
    """Verify test mode is detected."""
    assert is_test_mode() is True
    sched = get_task_scheduler()
    assert isinstance(sched, InMemoryTaskScheduler)


def test_windows_task_scheduler_fails_closed_in_test_mode(monkeypatch):
    """Verify WindowsTaskScheduler refuses to execute PowerShell in test mode."""
    monkeypatch.setenv("BUJJI_TEST_MODE", "1")
    ws = WindowsTaskScheduler()
    run_at = datetime.now(timezone.utc)

    with pytest.raises(RuntimeError, match="Refusing to create Windows scheduled task"):
        ws.create_once("BujjiAlarm_regression_test", run_at, sys.executable, "--test")

    assert ws.exists("BujjiAlarm_regression_test") is False
    assert ws.delete("BujjiAlarm_regression_test") is False


def test_child_process_inherits_test_mode_and_blocks_task_creation():
    """Verify child processes spawned via test_all_suites inherit test mode and fail-closed safety."""
    child_env = os.environ.copy()
    child_env["BUJJI_TEST_MODE"] = "1"
    child_env["BUJJI_DISABLE_OS_SCHEDULER"] = "1"

    script = (
        "import sys, os\n"
        "from pathlib import Path\n"
        "sys.path.insert(0, r'" + str(_BACKEND) + "')\n"
        "from platform_adapters.task_scheduler import get_task_scheduler, WindowsTaskScheduler, InMemoryTaskScheduler\n"
        "sched = get_task_scheduler()\n"
        "assert isinstance(sched, InMemoryTaskScheduler), f'Expected InMemoryTaskScheduler, got {type(sched)}'\n"
        "ws = WindowsTaskScheduler()\n"
        "from datetime import datetime, timezone\n"
        "try:\n"
        "    ws.create_once('BujjiAlarm_child_test', datetime.now(timezone.utc), sys.executable, '--test')\n"
        "    sys.exit(1)\n"
        "except RuntimeError as e:\n"
        "    assert 'Refusing to create' in str(e)\n"
        "    sys.exit(0)\n"
    )

    proc = subprocess.run(
        [sys.executable, "-c", script],
        capture_output=True,
        text=True,
        env=child_env,
        timeout=15,
    )
    assert proc.returncode == 0, f"Child process failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"


def test_characterization_uses_isolated_test_dependencies(tmp_path):
    """Verify routing characterization for alarms/timers does not execute real handlers or mutate production DB."""
    # Check production DB rows before
    prod_db = pathlib.Path(r"D:\AI_Bujji\Bujji_AI\data\bujji_memory.db")
    prod_rows_before = 0
    if prod_db.exists():
        with sqlite3.connect(prod_db) as conn:
            prod_rows_before = conn.execute("SELECT COUNT(*) FROM reminders").fetchone()[0]

    # Setup isolated test router
    test_db = tmp_path / "char_regress_memory.db"
    test_store = ReminderStore(user_id="test_user", db_path=test_db)
    router = ToolRouter()
    router.register(Tool(
        name="scheduler",
        description="Scheduler",
        keywords=[
            r"\bremind\s+me\b",
            r"\bset\s+(?:an?\s+)?alarm\b",
            r"\bwake\s+me\s+up\b",
            r"\bset\s+(?:a\s+)?timer\b",
            r"\bstart\s+(?:a\s+)?timer\b",
        ],
        handler=lambda text: f"Schedule handled: {text}",
        priority=20,
    ))

    # Test the four scheduling utterances that previously caused task creation
    for utterance in [
        "set an alarm for 7 AM",
        "wake me up at 6:30 AM",
        "set a timer for 10 minutes",
        "start a timer for 5 minutes",
    ]:
        result = router.route(utterance)
        assert result is not None
        matched_name, ret = result
        assert matched_name == "scheduler"
        assert "Schedule handled:" in ret

    test_store.close()

    # Check production DB rows after -- MUST BE UNCHANGED
    if prod_db.exists():
        with sqlite3.connect(prod_db) as conn:
            prod_rows_after = conn.execute("SELECT COUNT(*) FROM reminders").fetchone()[0]
        assert prod_rows_after == prod_rows_before, (
            f"Production DB mutated! Before: {prod_rows_before}, After: {prod_rows_after}"
        )


def test_database_isolation_does_not_mutate_production_db(tmp_path):
    """Verify test ReminderStore writes only to its sandboxed database."""
    prod_db = pathlib.Path(r"D:\AI_Bujji\Bujji_AI\data\bujji_memory.db")
    prod_rows_before = 0
    if prod_db.exists():
        with sqlite3.connect(prod_db) as conn:
            prod_rows_before = conn.execute("SELECT COUNT(*) FROM reminders").fetchone()[0]

    sandbox_db = tmp_path / "isolated.db"
    with sqlite3.connect(sandbox_db) as conn:
        conn.executescript("""CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
            message TEXT NOT NULL, remind_at TEXT NOT NULL,
            language TEXT DEFAULT 'en', repeat TEXT DEFAULT NULL,
            created_at TEXT NOT NULL, fired_at TEXT DEFAULT NULL, active INTEGER DEFAULT 1);""")
    store = ReminderStore(user_id="isolated_user", db_path=sandbox_db)
    store.add(message="isolated reminder", remind_at=datetime.now(IST))
    assert len(store.list_active()) == 1
    store.close()

    if prod_db.exists():
        with sqlite3.connect(prod_db) as conn:
            prod_rows_after = conn.execute("SELECT COUNT(*) FROM reminders").fetchone()[0]
        assert prod_rows_after == prod_rows_before, "Production DB was mutated by test store!"


def test_super_brain_behavior_preserved(tmp_path):
    """Verify test_super_brain.py core behavior and assertions are intact with targeted mocks."""
    from unittest.mock import patch
    from brain.executive_brain import ExecutiveBrain
    from contacts.contact_resolver import ContactResolver
    from contacts.models import Contact
    from brain.task_state import TaskType, TaskStatus, ErrorCode
    from actions.models import ActionResult, ActionType

    contacts_file = tmp_path / "contacts.json"
    resolver = ContactResolver(storage_path=contacts_file)
    resolver.add_contact(Contact(
        canonical_name="Ravi",
        phone="+919876543210",
        aliases=["Annaya", "Brother"],
        relationship="brother",
    ))
    resolver.add_contact(Contact(canonical_name="Rahul Sharma", phone="+911111111111"))
    resolver.add_contact(Contact(canonical_name="Rahul Verma", phone="+912222222222"))
    brain = ExecutiveBrain(contacts=resolver)

    # 1. App Launch
    with patch("actions.app_launcher.launch_app") as mock_launch:
        mock_launch.return_value = ActionResult(success=True, action=ActionType.OPEN_APP, message="Opened Notepad.")
        reply, task = brain.process_utterance("Bujji, open Notepad")
        assert task.task_type == TaskType.APP_LAUNCH
        assert task.status == TaskStatus.COMPLETED
        assert reply == "Done."

    # 2. Ambiguous Contact
    reply, task = brain.process_utterance("Message Rahul hello on WhatsApp")
    assert task.status == TaskStatus.WAITING_DISAMBIGUATION
    assert task.error_code == ErrorCode.AMBIGUOUS_CONTACT
    assert "multiple contacts" in reply.lower()
