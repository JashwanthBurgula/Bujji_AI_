"""
scripts/test_call_driver.py -- Phase 1 Acceptance & Verification CLI for WhatsApp Calling.

Tests:
  1. Real voice call or video call initiation via DesktopUiaDriver + Verifier.
  2. Failure case: WhatsApp closed or not logged in yields honest spoken failure.
  3. Structured transition logs and elapsed times.

Usage:
  # Test honest failure when WhatsApp is closed:
  .\\backend\\venv\\Scripts\\python.exe scripts/test_call_driver.py --simulate-closed

  # Test dry-run on contact (finds chat and header button, validates UIA InvokePattern):
  .\\backend\\venv\\Scripts\\python.exe scripts/test_call_driver.py --contact "Kattapa" --dry-run

  # Test real voice call initiation (will notify in console before dialing):
  .\\backend\\venv\\Scripts\\python.exe scripts/test_call_driver.py --contact "Kattapa" --type voice

  # Test real video call initiation:
  .\\backend\\venv\\Scripts\\python.exe scripts/test_call_driver.py --contact "Kattapa" --type video
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

# Setup paths
_SCRIPT_DIR = Path(__file__).resolve().parent
_BACKEND_DIR = _SCRIPT_DIR / "backend" if (_SCRIPT_DIR / "backend").exists() else _SCRIPT_DIR.parent / "backend"
if str(_BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(_BACKEND_DIR))

import env_setup

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("test_call_driver")


def main():
    parser = argparse.ArgumentParser(description="Test WhatsApp CallDriver & Verifier (Phase 1).")
    parser.add_argument("--contact", "-c", default="Kattapa", help="Contact name to call.")
    parser.add_argument("--phone", "-p", default=None, help="Optional E.164 phone number.")
    parser.add_argument("--type", "-t", choices=["voice", "video"], default="voice", help="Call type (voice or video).")
    parser.add_argument("--simulate-closed", action="store_true", help="Test failure path when WhatsApp is not running.")
    parser.add_argument("--dry-run", action="store_true", help="Stop before clicking the call button.")
    args = parser.parse_args()

    print("=" * 76)
    print("  BUJJI Phase 1: CallDriver & Verifier CLI Acceptance Runner")
    print("=" * 76)

    from calls.desktop_uia_driver import DesktopUiaDriver
    from calls.driver_interface import CallVerifierState
    from calls.honest_reporter import format_honest_call_report
    from calls.planner import call_planner

    if args.simulate_closed:
        print("\n[TEST CASE: WHATSAPP CLOSED / UNAVAILABLE FAILURE]")
        print("Testing failure path where WhatsApp is not running...")

        # Mock driver where _find_whatsapp_window returns None
        driver = DesktopUiaDriver()
        original_find = driver._find_whatsapp_window
        driver._find_whatsapp_window = lambda: None

        res = driver.place_call(contact_name=args.contact, phone=args.phone, call_type=args.type)
        spoken = format_honest_call_report(res)

        print(f"\nResult Success:  {res.success}")
        print(f"Result Verified: {res.verified}")
        print(f"Final State:     {res.state.value}")
        print(f"Reason:          {res.reason}")
        print(f"Spoken Report:   {spoken!r}")

        # Verification check
        assert res.success is False, "Failure test must return success=False"
        assert res.verified is False, "Failure test must return verified=False"
        assert "Calling" not in spoken, "Spoken report must NEVER say 'Calling' on failure!"
        assert "closed or not installed" in spoken or "not open" in spoken, "Must give specific failure explanation"
        print("\n[PASS] Honest failure test PASSED: Bujji spoke truthful failure message.")
        return

    # Real or dry-run test
    print(f"\nTarget Contact:   {args.contact!r}")
    print(f"Call Type:        {args.type.upper()}")
    print(f"Dry Run Mode:     {args.dry_run}")
    print("-" * 76)

    driver = DesktopUiaDriver()
    if not driver.is_available():
        print("[!] UIA driver is not available on this system.")
        sys.exit(1)

    if args.dry_run:
        print("[*] Running dry-run: will verify chat header & locate call button without invoking...")
        win = driver._find_whatsapp_window()
        if not win:
            print("[*] WhatsApp window not currently open. Attempting launch...")
            from actions.app_launcher import launch_app
            from calls.whatsapp_config import WHATSAPP_LAUNCH_TIMEOUT
            launch_app("whatsapp")
            import time
            t0 = time.time()
            while time.time() - t0 < WHATSAPP_LAUNCH_TIMEOUT:
                win = driver._find_whatsapp_window()
                if win:
                    break
                time.sleep(0.5)
            if not win:
                print("[!] WhatsApp window is not open. Please open WhatsApp Desktop.")
                sys.exit(2)

        from calls.verifier import CallVerifier
        v = CallVerifier(contact_name=args.contact, call_type=args.type)
        print(f"[*] Navigating to chat for contact {args.contact!r}...")
        driver._open_chat(v, args.contact, args.phone)
        ready, diag = driver.verify_chat_header(v, win, args.contact, timeout=6.0)
        print(f"Chat Header Ready: {ready} ({diag})")

        btn = driver._find_header_call_button(v, win, args.type, timeout=4.0)
        if btn:
            print(f"[+] Call button located successfully!")
            print(f"    Name:   {btn.Name!r}")
            print(f"    Aid:    {btn.AutomationId!r}")
            print(f"    Rect:   {btn.BoundingRectangle}")
            import uiautomation as auto
            inv = btn.GetPattern(auto.PatternId.InvokePattern)
            print(f"    InvokePattern supported: {inv is not None}")
            print("\n[PASS] Dry-run passed: Header call button verified without placing call.")
        else:
            print("[!] Call button was not found in the header.")
            sys.exit(3)
        return

    # Real call placement
    print(f"\n[!] CAUTION: About to initiate a real {args.type.upper()} call to contact {args.contact!r} via WhatsApp!")
    spoken, res = call_planner.execute_call(
        contact_name=args.contact,
        phone=args.phone,
        call_type=args.type,
    )

    print("\n" + "=" * 76)
    print("  CALL EXECUTION SUMMARY:")
    print("=" * 76)
    print(f"Success:       {res.success}")
    print(f"Verified:      {res.verified}")
    print(f"Final State:   {res.state.value}")
    print(f"Elapsed Time:  {res.elapsed_time:.2f}s")
    print(f"Diagnosis:     {res.reason}")
    print(f"Spoken Text:   {spoken!r}")
    print("=" * 76)


if __name__ == "__main__":
    main()
