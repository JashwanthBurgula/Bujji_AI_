"""
test_all_suites.py — Standard pytest discovery adapter for Bujji test suites.
Runs each test suite in an isolated Python process to preserve clean state.
"""
from __future__ import annotations
import os
import subprocess
import sys
from pathlib import Path
import pytest

_TESTS_DIR = Path(__file__).resolve().parent
_BACKEND_DIR = _TESTS_DIR.parent

_STANDALONE_SCRIPTS = {
    "test_actions.py",
    "test_integration.py",
    "test_music_intent.py",
    "test_notifications.py",
    "test_os_alarms.py",
    "test_scheduler.py",
}

@pytest.mark.parametrize("suite_name", [
    "test_actions.py",
    "test_integration.py",
    "test_music_intent.py",
    "test_notifications.py",
    "test_os_alarms.py",
    "test_scheduler.py",
    "test_contact_resolver.py",
    "test_super_brain.py",
    "test_device_actions_fastpath.py",
    "test_phase4_superpower.py",
    "test_copilot.py",
    "test_codeforge_orchestrator.py",
])
def test_suite_passes(suite_name: str) -> None:
    target = _TESTS_DIR / suite_name
    child_env = os.environ.copy()
    child_env["BUJJI_TEST_MODE"] = "1"
    child_env["BUJJI_DISABLE_OS_SCHEDULER"] = "1"
    child_env["PYTHONPATH"] = str(_BACKEND_DIR) + (os.pathsep + child_env["PYTHONPATH"] if "PYTHONPATH" in child_env else "")

    if suite_name in _STANDALONE_SCRIPTS:
        cmd = [sys.executable, str(target)]
    else:
        cmd = [sys.executable, "-m", "pytest", str(target), "-o", "python_files=test_*.py"]

    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        cwd=str(_BACKEND_DIR),
        env=child_env,
        timeout=60,
    )
    assert proc.returncode == 0, (
        f"{suite_name} exited with {proc.returncode}\n"
        f"--- STDOUT ---\n{proc.stdout}\n"
        f"--- STDERR ---\n{proc.stderr}"
    )
