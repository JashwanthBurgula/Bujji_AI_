"""Music intent extraction tests."""
from __future__ import annotations
import pathlib, sys
_BACKEND = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa

from actions.models import ActionType
from intent.parser import parse_intent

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

print("\n=== MUSIC INTENT ===")
cases = [
    ("Play some music", ActionType.PLAY_MUSIC, "music", "generic", None),
    ("Play music", ActionType.PLAY_MUSIC, "music", "generic", None),
    ("Play something", ActionType.PLAY_MUSIC, "music", "generic", None),
    ("Play Paradise", ActionType.PLAY_TRACK, "Paradise", "track", None),
    ("Play Paradise on Spotify", ActionType.PLAY_TRACK, "Paradise", "track", None),
    ("Play Shape of You on Spotify", ActionType.PLAY_TRACK, "Shape of You", "track", None),
    ("Play Believer", ActionType.PLAY_TRACK, "Believer", "track", None),
    ("Play a song from Paradise", ActionType.PLAY_SOUNDTRACK, "Paradise", "soundtrack", "Paradise"),
    ("Play a song from Interstellar", ActionType.PLAY_SOUNDTRACK, "Interstellar", "soundtrack", "Interstellar"),
    ("Play the songs from Pushpa", ActionType.PLAY_SOUNDTRACK, "Pushpa", "soundtrack", "Pushpa"),
]
for phrase, exp, tgt, kind, movie in cases:
    i = parse_intent(phrase)
    ok("M", f"{phrase!r} -> {i.intent}", i.intent == exp, f"got {i.intent}")
    if tgt:
        ok("M", f"  keeps {tgt!r}", tgt.lower() in (i.target or "").lower(), f"target={i.target}")
    ok("M", f"  kind={kind}", i.extra.get("kind") == kind, f"extra={i.extra}")
    if movie:
        ok("M", f"  movie={movie}", (i.extra.get("movie") or "").lower() == movie.lower(), f"{i.extra}")

i = parse_intent("Play a song from Paradise")
ok("M", "never generic top-hits target", (i.target or "").lower() != "music", i.target)

print(f"\n  RESULT: {_PASS}/{_PASS+_FAIL} passed")
if _ERRS:
    [print(e) for e in _ERRS]
    raise SystemExit(1)
print("  ALL MUSIC TESTS PASSED")
