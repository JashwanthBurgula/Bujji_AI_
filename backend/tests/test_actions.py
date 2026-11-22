"""
tests/test_actions.py -- OS Action Engine tests.
Run: python tests/test_actions.py  (from D:\Bujji_AI\backend)
"""
from __future__ import annotations
import os, pathlib, sqlite3, sys, tempfile

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path: sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa
from platform_adapters.task_scheduler import InMemoryTaskScheduler, set_task_scheduler
set_task_scheduler(InMemoryTaskScheduler())

from actions.models import ActionIntent, ActionResult, ActionType
from actions.action_router import ActionRouter
from intent.parser import parse_intent
from memory.reminders import ReminderStore

_PASS = _FAIL = 0
_ERRS = []

def ok(tid, label, cond, detail=""):
    global _PASS, _FAIL
    if cond: _PASS += 1; print(f"  PASS [{tid}] {label}")
    else:
        _FAIL += 1
        m = f"  FAIL [{tid}] {label}" + (f" | {detail}" if detail else "")
        _ERRS.append(m); print(m)

def make_store():
    tmp = tempfile.mktemp(suffix=".db", prefix="bjact_")
    c = sqlite3.connect(tmp)
    c.executescript("""CREATE TABLE IF NOT EXISTS reminders(
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
        message TEXT NOT NULL, remind_at TEXT NOT NULL,
        language TEXT DEFAULT 'en', repeat TEXT DEFAULT NULL,
        created_at TEXT NOT NULL, fired_at TEXT DEFAULT NULL, active INTEGER DEFAULT 1);""")
    c.commit(); c.close()
    return ReminderStore("test", pathlib.Path(tmp)), tmp


print("\n=== A: Intent Parsing ===")
for phrase, exp_intent, exp_tgt in [
    ("open WhatsApp",             ActionType.OPEN_APP,         "whatsapp"),
    ("launch Chrome",             ActionType.OPEN_APP,         "chrome"),
    ("can you open WhatsApp",     ActionType.OPEN_APP,         "whatsapp"),
    ("open the camera",           ActionType.OPEN_CAMERA,      None),
    ("launch camera",             ActionType.OPEN_CAMERA,      None),
    ("set a timer for 5 minutes", ActionType.SET_TIMER,        None),
    ("timer for 30 seconds",      ActionType.SET_TIMER,        None),
    ("cancel my timer",           ActionType.CANCEL_TIMER,     None),
    ("how much time is left",     ActionType.GET_TIMER_STATUS, None),
    ("is my timer running",       ActionType.GET_TIMER_STATUS, None),
    ("set an alarm for 7 AM",     ActionType.SET_ALARM,        None),
    ("wake me up at 6:30",        ActionType.SET_ALARM,        None),
    ("cancel my alarm",           ActionType.CANCEL_ALARM,     None),
    ("cancel all alarms",         ActionType.CANCEL_ALARM,     None),
    ("list my alarms",            ActionType.LIST_ALARMS,      None),
    ("show alarms",               ActionType.LIST_ALARMS,      None),
    ("open YouTube",              ActionType.OPEN_URL,         "youtube"),
    ("go to github.com",          ActionType.OPEN_URL,         None),
    ("open Google Chrome and YouTube", ActionType.COMPOUND_OPEN, None),
    ("play some music",           ActionType.PLAY_MUSIC,       "music"),
    ("play Shape of You on Spotify", ActionType.PLAY_TRACK,    "shape of you"),
    ("play Paradise on Spotify",  ActionType.PLAY_TRACK,       "paradise"),
    ("play Believer",             ActionType.PLAY_TRACK,       "believer"),
    ("play a song from Paradise", ActionType.PLAY_SOUNDTRACK,  "paradise"),
    ("tell me my notifications",  ActionType.READ_NOTIFICATIONS, None),
    ("answer the call",           ActionType.ANSWER_CALL,      None),
    ("tell them I will call back", ActionType.SPEAK_ON_CALL,   None),
    ("lock the screen",           ActionType.LOCK_SCREEN,      None),
    ("take a screenshot",         ActionType.TAKE_SCREENSHOT,  None),
]:
    intent = parse_intent(phrase)
    ok("A", f"{phrase!r} -> {intent.intent}", intent.intent==exp_intent, f"exp {exp_intent}")
    if exp_tgt:
        ok("A", f"  target has {exp_tgt!r}",
           exp_tgt.lower() in (intent.target or "").lower(), f"tgt={intent.target!r}")


print("\n=== B: Action Routing ===")
store, tmp = make_store()
router = ActionRouter(store)
try:
    r = router.route(ActionIntent(intent=ActionType.SET_TIMER, duration_seconds=300))
    ok("B1","SET_TIMER(300s) success",r.success,r.message[:60])
    ok("B2","SET_TIMER has '5-minute'","5-minute" in r.message,r.message[:60])

    r = router.route(ActionIntent(intent=ActionType.GET_TIMER_STATUS))
    ok("B3","GET_TIMER_STATUS success",r.success,r.message[:60])

    r = router.route(ActionIntent(intent=ActionType.CANCEL_TIMER))
    ok("B4","CANCEL_TIMER success",r.success,r.message[:60])

    r = router.route(ActionIntent(intent=ActionType.SET_ALARM, alarm_time="set an alarm for 7 AM"))
    ok("B5","SET_ALARM(7AM) success",r.success,r.message[:80])

    r = router.route(ActionIntent(intent=ActionType.LIST_ALARMS))
    ok("B6","LIST_ALARMS success",r.success,r.message[:80])

    r = router.route(ActionIntent(intent=ActionType.CANCEL_ALARM))
    ok("B7","CANCEL_ALARM no crash",True,r.message[:60])

    r = router.route(ActionIntent(intent=ActionType.OPEN_APP, target="WhatsApp"))
    ok("B8","OPEN_APP action set",r.action==ActionType.OPEN_APP,r.message[:60])

    r = router.route(ActionIntent(intent=ActionType.OPEN_CAMERA))
    ok("B9","OPEN_CAMERA action set",r.action==ActionType.OPEN_CAMERA,r.message[:60])

    r = router.route(ActionIntent(intent=ActionType.OPEN_URL, target="youtube"))
    ok("B10","OPEN_URL action set",r.action==ActionType.OPEN_URL,r.message[:60])

    r = router.route(ActionIntent(intent=ActionType.UNKNOWN))
    ok("B11","UNKNOWN graceful failure",not r.success,r.message[:60])

    r = router.route(ActionIntent(intent=ActionType.OPEN_APP, target=""))
    ok("B12","OPEN_APP(empty) graceful failure",not r.success,r.message[:60])

    bad = ActionIntent.from_dict({"intent": "HACK; rm -rf /", "target": "x"})
    ok("B13","Malformed intent->UNKNOWN",bad.intent==ActionType.UNKNOWN)

    r = router.route(ActionIntent(intent=ActionType.SET_TIMER, duration_seconds=0))
    ok("B14","SET_TIMER(0) graceful failure",not r.success,r.message[:60])

    r = router.route(ActionIntent(intent=ActionType.PLAY_MUSIC, target="music"))
    ok("B15","PLAY_MUSIC no crash", r.action==ActionType.PLAY_MUSIC, r.message[:80])

    r = router.route(ActionIntent(intent=ActionType.READ_NOTIFICATIONS))
    ok("B16","READ_NOTIFICATIONS no crash", r.action==ActionType.READ_NOTIFICATIONS, r.message[:80])

    r = router.route(ActionIntent(intent=ActionType.COMPOUND_OPEN,
                                  extra={"utterance": "open notepad and calculator"}))
    ok("B17","COMPOUND_OPEN no crash", r.action==ActionType.COMPOUND_OPEN, r.message[:80])

finally:
    store.close()
    try: os.unlink(tmp)
    except: pass


print(f"\n{'='*60}")
total = _PASS + _FAIL
print(f"  RESULT: {_PASS}/{total} passed")
if _ERRS:
    print(f"\n  FAILURES ({_FAIL}):")
    [print(f"  {e}") for e in _ERRS]
    sys.exit(1)
else:
    print("  ALL TESTS PASSED")
