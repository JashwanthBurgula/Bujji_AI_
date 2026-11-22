"""test_launcher_device.py -- device test for new app launcher"""
import sys, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import env_setup
from actions.app_launcher import launch_app

apps = [
    'anti-gravity',
    'antigravity',
    'claude',
    'chatgpt',
    'anaconda navigator',
    'cisco packet tracer',
    'notepad++',
    'vs-code',
]
if __name__ == "__main__":
    ok = fail = 0
    for app in apps:
        r = launch_app(app)
        status = "OK  " if r.success else "FAIL"
        if r.success: ok += 1
        else: fail += 1
        print(f"  [{status}] {app!r} -> {r.message}")

    print(f"\nResult: {ok}/{ok+fail} launched successfully")
