"""OS alarm + CallManager tests."""
from __future__ import annotations
import os, pathlib, sqlite3, sys, tempfile
from datetime import timedelta

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa

from memory.reminders import ReminderStore, ist_now, to_utc_iso
from actions.alarm_manager import AlarmManager
from platform_adapters.task_scheduler import InMemoryTaskScheduler, set_task_scheduler
from calls.manager import CallManager
from calls.adapters.mobile import MobileCallAdapter
from calls.models import CallInfo, CallState, BUJJI_INTRO

_PASS = _FAIL = 0
_ERRS = []

def ok(tid, label, cond, detail=""):
    global _PASS, _FAIL
    if cond:
        _PASS += 1
        print(f"  PASS [{tid}] {label}")
    else:
        _FAIL += 1
        m = f"  FAIL [{tid}] {label}" + (f" | {detail}" if detail else "")
        _ERRS.append(m)
        print(m)

def make_store():
    tmp = tempfile.mktemp(suffix=".db", prefix="bjalarm_")
    c = sqlite3.connect(tmp)
    c.executescript("""CREATE TABLE IF NOT EXISTS reminders(
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
        message TEXT NOT NULL, remind_at TEXT NOT NULL,
        language TEXT DEFAULT 'en', repeat TEXT DEFAULT NULL,
        created_at TEXT NOT NULL, fired_at TEXT DEFAULT NULL, active INTEGER DEFAULT 1);""")
    c.commit(); c.close()
    return ReminderStore("test", pathlib.Path(tmp)), tmp

print("\n=== OS ALARMS ===")
sched = InMemoryTaskScheduler()
set_task_scheduler(sched)
store, tmp = make_store()
mgr = AlarmManager(store, scheduler=sched)
try:
    r = mgr.set_alarm("set an alarm for 2 minutes from now")
    ok("A1", "create success", r.success, r.message)
    ok("A2", "db row", len(store.list_active(event_type="alarm")) == 1)
    native = r.data.get("native_task_id")
    ok("A3", "native task id", bool(native), str(r.data))
    ok("A4", "os task exists", sched.exists(native) if native else False, str(sched.tasks))
    ok("A5", "timezone kolkata", r.data.get("timezone") == "Asia/Kolkata")

    # restart simulation: new AlarmManager, same store+sched — no duplicate
    mgr2 = AlarmManager(store, scheduler=sched)
    r2 = mgr2.set_alarm("set an alarm for 2 minutes from now")
    ok("A6", "duplicate prevented", r2.data.get("duplicate") is True, r2.message)
    ok("A7", "still one db row", len(store.list_active(event_type="alarm")) == 1)

    r3 = mgr2.cancel_alarm()
    ok("A8", "cancel success", r3.success, r3.message)
    ok("A9", "db cleared", len(store.list_active(event_type="alarm")) == 0)
    ok("A10", "os task removed", len(sched.tasks) == 0, str(sched.tasks))
finally:
    store.close()
    try: os.unlink(tmp)
    except: pass

print("\n=== CALLS ===")
mobile = MobileCallAdapter("android")
cm = CallManager(adapter=mobile, owner_name="Jashwanth")
r = cm.answer()
ok("C1", "answer with no call fails", not r.success, r.message)

incoming = CallInfo(call_id="c1", state=CallState.INCOMING, caller_name="Rahul", platform="android")
mobile._current = incoming
r = cm.answer()
ok("C2", "answer incoming", r.success, r.message)
ok("C3", "intro available", BUJJI_INTRO.split(".")[0] in (r.data.get("speak_text") or r.message), str(r.data))
ok("C4", "state active", incoming.state == CallState.ACTIVE, incoming.state)

r = cm.end()
ok("C5", "end active", r.success, r.message)

r = cm.reject()
ok("C6", "reject when idle fails", not r.success, r.message)

incoming2 = CallInfo(call_id="c2", state=CallState.RINGING, platform="android")
mobile._current = incoming2
r = cm.reject()
ok("C7", "reject ringing", r.success and incoming2.state == CallState.REJECTED, r.message)

win_cm = CallManager()  # Windows adapter, no incoming
r = win_cm.answer()
ok("C8", "windows no-call is invalid", not r.success, r.message)
r = win_cm.speak_intro()
ok("C9", "windows no audio inject", not r.success and r.data.get("audio_inject") is False, r.message)

print(f"\n  RESULT: {_PASS}/{_PASS+_FAIL} passed")
if _ERRS:
    [print(e) for e in _ERRS]
    raise SystemExit(1)
print("  ALL ALARM+CALL TESTS PASSED")
