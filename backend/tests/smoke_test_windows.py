"""
smoke_test_windows.py -- Real Windows smoke tests for OS Action Engine V1.

Tests that apps actually launch, URLs actually open, camera actually opens.
Run from D:\Bujji_AI\backend:
    python tests\smoke_test_windows.py

Each test:
  1. Parses the command via parse_intent
  2. Routes through ActionRouter (real execution, not mocked)
  3. Reports [ACTION] result: SUCCESS or FAILED (with reason)
  4. Waits 1-2s to give the OS time to show the window
"""
from __future__ import annotations
import os, pathlib, sqlite3, sys, tempfile, time

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import env_setup  # noqa

from actions.models import ActionType
from memory.reminders import ReminderStore
from tools.action_tool import make_action_handler
from intent.parser import parse_intent

_PASS = _FAIL = 0
_ERRS = []

def result_line(tid, cmd, intent, target, success, msg):
    global _PASS, _FAIL
    status = "PASS" if success else "FAIL"
    if success:
        _PASS += 1
    else:
        _FAIL += 1
        _ERRS.append(f"[{tid}] {cmd!r} -> {msg}")
    print(f"  {status} [{tid}] {cmd!r}")
    print(f"         intent={intent}  target={target!r}")
    print(f"         result={msg[:80]}")
    print()


def make_store():
    tmp = tempfile.mktemp(suffix=".db", prefix="bjsmoke_")
    c = sqlite3.connect(tmp)
    c.executescript("""CREATE TABLE IF NOT EXISTS reminders(
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
        message TEXT NOT NULL, remind_at TEXT NOT NULL,
        language TEXT DEFAULT 'en', repeat TEXT DEFAULT NULL,
        created_at TEXT NOT NULL, fired_at TEXT DEFAULT NULL, active INTEGER DEFAULT 1);""")
    c.commit(); c.close()
    return ReminderStore("smoke", pathlib.Path(tmp)), tmp


if __name__ == "__main__":
    print()
    print("=" * 70)
    print("  BUJJI OS ACTION ENGINE — Windows Smoke Tests")
    print("  Each test performs REAL execution on this Windows machine.")
    print("=" * 70)
    print()

    store, tmp = make_store()
    handler = make_action_handler(store)


def smoke(tid, cmd, expected_intent=None, wait=1.0):
    """Run a single smoke test: parse -> route -> check result."""
    intent = parse_intent(cmd)
    result_str = handler(cmd)
    success = (
        "couldn't" not in result_str.lower()
        and "error" not in result_str.lower()
        and "not found" not in result_str.lower()
        and "[action_tool]" not in result_str.lower()
    )
    if expected_intent:
        intent_ok = intent.intent == expected_intent
        success = success and intent_ok
    result_line(tid, cmd, intent.intent, intent.target, success, result_str)
    if wait > 0:
        time.sleep(wait)


print("--- OPEN_APP tests ---")
smoke("S1",  "Open WhatsApp",              ActionType.OPEN_APP, wait=2.0)
smoke("S2",  "Open Chrome",                ActionType.OPEN_APP, wait=2.0)
smoke("S3",  "Open Notepad",               ActionType.OPEN_APP, wait=1.5)
smoke("S4",  "Open Calculator",            ActionType.OPEN_APP, wait=1.5)
smoke("S5",  "Open the camera",            ActionType.OPEN_CAMERA, wait=2.0)

print("--- OPEN_URL tests ---")
smoke("S6",  "Open YouTube",               ActionType.OPEN_URL, wait=2.0)
smoke("S7",  "Open Google",                ActionType.OPEN_URL, wait=2.0)
smoke("S8",  "Go to GitHub",               ActionType.OPEN_URL, wait=2.0)

print("--- Natural language / phrasing variants ---")
smoke("S9",  "Bujji, could you please open WhatsApp for me", ActionType.OPEN_APP, wait=1.5)
smoke("S10", "Launch Chrome now",          ActionType.OPEN_APP, wait=1.5)
smoke("S11", "Can you open the camera please?", ActionType.OPEN_CAMERA, wait=1.5)

print("--- Scheduler tests (not action_engine) ---")
# These should go through the scheduler (not action_engine)
# so we just check parse_intent returns the right type
for tid, cmd, exp in [
    ("S12", "Set a timer for 30 seconds",     ActionType.SET_TIMER),
    ("S13", "Set an alarm after one minute",  ActionType.SET_ALARM),
    ("S14", "Show my alarms",                 ActionType.LIST_ALARMS),
    ("S15", "Cancel my alarm",                ActionType.CANCEL_ALARM),
]:
    intent = parse_intent(cmd)
    ok = intent.intent == exp
    status = "PASS" if ok else "FAIL"
    if ok: _PASS += 1
    else:
        _FAIL += 1
        _ERRS.append(f"[{tid}] {cmd!r} -> {intent.intent} (expected {exp})")
    print(f"  {status} [{tid}] {cmd!r} -> {intent.intent}")

print()
store.close()
try: os.unlink(tmp)
except: pass

print("=" * 70)
print(f"  SMOKE TEST RESULT: {_PASS}/{_PASS+_FAIL} passed")
if _ERRS:
    print(f"\n  FAILURES ({_FAIL}):")
    for e in _ERRS:
        print(f"    {e}")
else:
    print("  ALL SMOKE TESTS PASSED")
print()
print("  NOTE: Verify each app window actually appeared on screen.")
print("  The [ACTION] log lines above prove the dispatch chain was invoked.")
print("=" * 70)
