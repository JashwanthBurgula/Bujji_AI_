"""Notification adapter tests — mocked Windows layer."""
from __future__ import annotations
import pathlib, sys
_BACKEND = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa

from actions.notifications import (
    ALLOWED, DENIED, ERROR, UNAVAILABLE, read_notifications,
)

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

print("\n=== NOTIFICATIONS ===")

r = read_notifications(fetch=lambda n: {
    "status": ALLOWED,
    "adapter": "mock",
    "notifications": [{"app": "WhatsApp", "title": "Mom", "text": "Hi", "timestamp": None}],
})
ok("N1", "allowed speaks count", r.success and "1 recent" in r.message.lower() or "1 recent notification" in r.message.lower() or "You have 1" in r.message, r.message)
ok("N1b", "sanitized payload", r.data["notifications"][0]["app"] == "WhatsApp")

r = read_notifications(fetch=lambda n: {"status": DENIED, "adapter": "winrt", "notifications": []})
ok("N2", "denied is failure", not r.success and "permission" in r.message.lower(), r.message)
ok("N2b", "not empty-success", "no recent" not in r.message.lower())

r = read_notifications(fetch=lambda n: {"status": UNAVAILABLE, "adapter": "wpn_db", "notifications": [], "error": "missing"})
ok("N3", "unavailable truthful", not r.success and "unavailable" in r.message.lower(), r.message)

r = read_notifications(fetch=lambda n: {"status": ERROR, "adapter": "winrt", "notifications": [], "error": "Unable to find type"})
ok("N4", "runtime error not 'no notifications'", not r.success and "no recent" not in r.message.lower(), r.message)

def boom(n):
    raise RuntimeError("crash")
r = read_notifications(fetch=boom)
ok("N5", "fetch crash handled", not r.success, r.message)

print(f"\n  RESULT: {_PASS}/{_PASS+_FAIL} passed")
if _ERRS:
    [print(e) for e in _ERRS]
    raise SystemExit(1)
print("  ALL NOTIFICATION TESTS PASSED")
