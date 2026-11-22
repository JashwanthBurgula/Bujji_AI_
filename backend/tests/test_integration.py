"""
tests/test_integration.py -- Integration: command -> parse_intent -> ActionRouter -> launcher.

Correct patch targets:
  action_router.py does `from actions.app_launcher import launch_app`
  So the correct patch is `actions.action_router.launch_app` (the bound reference)
  NOT `actions.app_launcher.launch_app` (the module attribute -- too late).

Run from D:\Bujji_AI\backend:
    python tests\test_integration.py
"""
from __future__ import annotations
import logging, os, pathlib, sqlite3, sys, tempfile
from unittest.mock import patch, MagicMock

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import env_setup  # noqa
from platform_adapters.task_scheduler import InMemoryTaskScheduler, set_task_scheduler
set_task_scheduler(InMemoryTaskScheduler())

from actions.models import ActionType
from memory.reminders import ReminderStore
from tools.action_tool import make_action_handler

_PASS = _FAIL = 0
_ERRS = []

def ok(tid, label, cond, detail=""):
    global _PASS, _FAIL
    if cond:
        _PASS += 1; print(f"  PASS [{tid}] {label}")
    else:
        _FAIL += 1
        m = f"  FAIL [{tid}] {label}" + (f" | {detail}" if detail else "")
        _ERRS.append(m); print(m)

def make_store():
    tmp = tempfile.mktemp(suffix=".db", prefix="bjint_")
    c = sqlite3.connect(tmp)
    c.executescript("""CREATE TABLE IF NOT EXISTS reminders(
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
        message TEXT NOT NULL, remind_at TEXT NOT NULL,
        language TEXT DEFAULT 'en', repeat TEXT DEFAULT NULL,
        created_at TEXT NOT NULL, fired_at TEXT DEFAULT NULL, active INTEGER DEFAULT 1);""")
    c.commit(); c.close()
    return ReminderStore("test", pathlib.Path(tmp)), tmp


print("\n=== INTEGRATION: command -> parser -> router -> launcher ===\n")

store, tmp = make_store()
action_handler = make_action_handler(store)

try:
    # ── I1: OPEN_APP -- launch_app actually called ────────────────────────────
    print("--- I1: OPEN_APP wiring (correct patch target) ---")

    # IMPORTANT: patch 'actions.action_router.launch_app' because action_router.py
    # did `from actions.app_launcher import launch_app` which binds a local ref.
    for cmd, frag in [
        ("Open WhatsApp",               "whatsapp"),
        ("Launch Chrome",               "chrome"),
        ("Open Notepad",                "notepad"),
        ("Open Calculator",             "calculator"),
        ("Can you open WhatsApp",       "whatsapp"),
        ("Bujji, could you please open WhatsApp for me", "whatsapp"),
    ]:
        with patch("actions.action_router.launch_app") as mock_launch:
            mock_launch.return_value = MagicMock(
                success=True, action=ActionType.OPEN_APP,
                message=f"Opening {frag}.", target=frag)
            result = action_handler(cmd)
            ok("I1", f"'{cmd}' -> launch_app() called",
               mock_launch.called, f"called={mock_launch.called} result={result[:50]}")
            if mock_launch.called:
                called_str = str(mock_launch.call_args).lower()
                ok("I1-tgt", f"  target contains '{frag}'",
                   frag in called_str, f"call_args={mock_launch.call_args}")

    # ── I2: OPEN_CAMERA ───────────────────────────────────────────────────────
    print()
    print("--- I2: OPEN_CAMERA wiring ---")
    for cmd in ["Open the camera", "Launch camera", "Can you open the camera please?"]:
        with patch("actions.action_router.open_camera") as mock_cam:
            mock_cam.return_value = MagicMock(
                success=True, action=ActionType.OPEN_CAMERA, message="Opening camera.")
            result = action_handler(cmd)
            ok("I2", f"'{cmd}' -> open_camera() called",
               mock_cam.called, f"called={mock_cam.called}")

    # ── I3: OPEN_URL ──────────────────────────────────────────────────────────
    print()
    print("--- I3: OPEN_URL wiring ---")
    for cmd in ["Open YouTube", "Open Google", "Go to github.com"]:
        with patch("actions.action_router.open_url") as mock_url:
            mock_url.return_value = MagicMock(
                success=True, action=ActionType.OPEN_URL, message=f"Opening.")
            result = action_handler(cmd)
            ok("I3", f"'{cmd}' -> open_url() called",
               mock_url.called, f"called={mock_url.called}")

    print()
    print("--- I3b: PLAY_MUSIC + COMPOUND_OPEN wiring ---")
    with patch("actions.action_router.play_music") as mock_play:
        mock_play.return_value = MagicMock(
            success=True, action=ActionType.PLAY_MUSIC, message="Playing.")
        action_handler("play Shape of You on Spotify")
        ok("I3b-play", "'play Shape of You on Spotify' -> play_music()", mock_play.called)

    with patch("actions.action_router.execute_compound") as mock_cmp:
        mock_cmp.return_value = MagicMock(
            success=True, action=ActionType.COMPOUND_OPEN, message="Opening.")
        action_handler("open Google Chrome and YouTube")
        ok("I3b-cmp", "'open Google Chrome and YouTube' -> execute_compound()", mock_cmp.called)

    # ── I4: UNKNOWN falls through, returns string, no crash ───────────────────
    print()
    print("--- I4: UNKNOWN fallthrough ---")
    with patch("actions.action_router.launch_app") as mock_noop:
        result = action_handler("What is the weather today?")
        ok("I4", "Non-action -> launch_app NOT called", not mock_noop.called)
        ok("I4-str", "Returns string (no crash)", isinstance(result, str))

    # ── I5: Scheduler intents not stolen ──────────────────────────────────────
    print()
    print("--- I5: Scheduler intents not stolen ---")
    with patch("actions.action_router.launch_app") as mock_noop2:
        r = action_handler("Set a timer for 5 minutes")
        ok("I5-timer", "Timer intent -> launch_app NOT called", not mock_noop2.called)
        r = action_handler("Set an alarm for 7 AM")
        ok("I5-alarm", "Alarm intent -> launch_app NOT called", not mock_noop2.called)

    # ── I6: action_engine must be registered in tool_router at runtime ────────
    print()
    print("--- I6: Runtime tool registration ---")
    # Simulate what voice_loop.py does at startup: register action_engine
    from tools.registry import tool_router as live_router, Tool
    # Check whether already registered (may be if this test runs after voice_loop startup)
    prio_map_before = {t.name: t.priority for t in live_router._tools}
    if "action_engine" not in prio_map_before:
        # Register it now (simulating voice_loop startup)
        live_router.register(Tool(
            name="action_engine",
            description="OS Action Engine V1",
            keywords=[
                r"\b(?:open|launch|start|run)\s+(?:the\s+|my\s+|an?\s+)?(?!alarm\b|timer\b|reminder\b)\w",
                r"\bcan\s+you\s+open\b",
                r"\bgo\s+to\b",
            ],
            handler=action_handler,
            priority=25,
        ))
        registered_now = True
    else:
        registered_now = False

    prio_map = {t.name: t.priority for t in live_router._tools}
    action_prio    = prio_map.get("action_engine", -1)
    scheduler_prio = prio_map.get("scheduler", -1)  # may be -1 if not registered yet (OK)
    datetime_prio  = prio_map.get("datetime", -1)

    ok("I6-registered", "action_engine in tool_router",
       "action_engine" in prio_map, f"tools: {list(prio_map.keys())}")
    ok("I6-prio-25", "action_engine priority == 25", action_prio == 25, f"prio={action_prio}")
    ok("I6-beats-datetime", "action_engine priority > datetime priority",
       action_prio > datetime_prio, f"action={action_prio} datetime={datetime_prio}")

    # ── I7: 'launch Chrome now' -> action_engine wins over datetime ───────────
    print()
    print("--- I7: Regression: 'launch Chrome now' -> action not datetime ---")
    with patch("actions.action_router.launch_app") as mock_chrome:
        mock_chrome.return_value = MagicMock(
            success=True, action=ActionType.OPEN_APP, message="Opening Chrome.")
        route = live_router.route("launch Chrome now")
        ok("I7", "'launch Chrome now' -> action_engine wins",
           route is not None and route[0] == "action_engine",
           f"matched: {route[0] if route else None}")

    # Cleanup: remove test-registered action_engine if we added it (cleanup only for test isolation)
    if registered_now:
        pass  # leave it -- mirrors what voice_loop does; subsequent tests benefit from it

    # ── I8: Handler exception safety ──────────────────────────────────────────
    print()
    print("--- I8: Handler exception safety ---")
    with patch("actions.action_router.launch_app", side_effect=RuntimeError("disk on fire")):
        try:
            result = action_handler("Open WhatsApp")
            ok("I8", "Exception in launcher -> error string returned, no crash",
               isinstance(result, str), result[:60])
        except Exception as e:
            ok("I8", "Must not propagate", False, str(e))

    # ── I9: [ACTION] log trail appears in logs ────────────────────────────────
    print()
    print("--- I9: [ACTION] log trail ---")
    class _Capture(logging.Handler):
        def __init__(self):
            super().__init__(level=logging.DEBUG)  # capture ALL levels
            self.records = []
        def emit(self, r):
            self.records.append(r.getMessage())

    cap = _Capture()
    act_logger = logging.getLogger("bujji.action_tool")
    old_level = act_logger.level
    act_logger.setLevel(logging.DEBUG)   # ensure INFO messages propagate
    act_logger.addHandler(cap)
    with patch("actions.action_router.launch_app") as mock_log:
        mock_log.return_value = MagicMock(
            success=True, action=ActionType.OPEN_APP, message="Opening WhatsApp.")
        action_handler("Open WhatsApp")
    act_logger.removeHandler(cap)
    act_logger.setLevel(old_level)
    msgs = " ".join(cap.records)
    ok("I9-intent",  "[ACTION] Parsed intent in logs", "Parsed intent" in msgs, msgs[:200])
    ok("I9-result",  "[ACTION] Launch result in logs", "Launch result" in msgs, msgs[:200])
    ok("I9-success", "[ACTION] SUCCESS in logs",       "SUCCESS" in msgs, msgs[:200])

finally:
    store.close()
    try: os.unlink(tmp)
    except: pass


print(f"\n{'='*60}")
total = _PASS + _FAIL
print(f"  RESULT: {_PASS}/{total} tests passed")
if _ERRS:
    print(f"\n  FAILURES ({_FAIL}):")
    [print(f"  {e}") for e in _ERRS]
    sys.exit(1)
else:
    print("  ALL INTEGRATION TESTS PASSED")
