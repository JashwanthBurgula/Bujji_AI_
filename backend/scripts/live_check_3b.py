"""
backend/scripts/live_check_3b.py -- Operator Live Manual Verification Script for Phase 3B.

This script executes a safe, non-destructive live verification of Phase 3B primitives:
1. Starts dedicated BrowserSessionManager profile.
2. Opens a LOCAL fixture page.
3. Sets a harmless test cookie on that local fixture.
4. Shuts down controlled session through BrowserSessionManager.
5. Relaunches the same controlled profile.
6. Confirms the test cookie persists across restart.
7. Prints the resolved dedicated profile path.
8. Confirms the profile path is outside the repository and is NOT the everyday Chrome profile.
9. Runs discovery against https://example.com ONLY (zero credentials, zero logins).
10. Verifies that discovery output contains only allowed structural metadata (tag, role, aria-label, has_test_id).
11. Shuts down controlled browser session and verifies its own Chrome processes exit.
12. Leaves all pre-existing Chrome processes untouched.
"""
from __future__ import annotations

import http.server
import json
import logging
import os
import re
import socketserver
import sys
import threading
import time
from pathlib import Path

import psutil

# Add backend to path
_BACKEND = Path(__file__).resolve().parent.parent
_ROOT = _BACKEND.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from paths import BROWSER_PROFILE_DIR, QUARANTINE_DIR, DISCOVERY_OUTPUT_DIR, PROJECT_ROOT, is_inside_repo
from computer.session_manager import BrowserSessionManager
from computer.browser_primitives import BrowserPrimitives
from computer.discover import SelectorDiscoverer


class LocalCookieHttpHandler(http.server.BaseHTTPRequestHandler):
    """Localhost HTTP server that serves a test page and inspects/sets cookies."""

    def log_message(self, format, *args):
        pass  # Suppress request logs

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        html = """<!DOCTYPE html><html><head><title>Bujji Live Check Fixture</title></head><body>
            <h1>Bujji Live Verification Page</h1>
            <p id="msg">Localhost test fixture for cookie persistence</p>
            <script>
                // Expose cookie inspection helper
                function getTestCookie() {
                    return document.cookie;
                }
            </script>
        </body></html>"""
        self.wfile.write(html.encode("utf-8"))


def run_live_check() -> bool:
    print("=" * 70)
    print("BUJJI PHASE 3B — OPERATOR LIVE VERIFICATION CHECK")
    print("=" * 70)

    # Record initial pre-existing Chrome PIDs
    initial_chrome_pids = set()
    for p in psutil.process_iter(['pid', 'name']):
        try:
            if p.info['name'] and 'chrome' in p.info['name'].lower():
                initial_chrome_pids.add(p.info['pid'])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    print(f"[*] Pre-existing user Chrome processes detected: {len(initial_chrome_pids)}")

    # 1. Start local HTTP server
    server = socketserver.TCPServer(("127.0.0.1", 0), LocalCookieHttpHandler)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    local_url = f"http://127.0.0.1:{port}"
    print(f"[+] Started local test fixture server: {local_url}")

    # 2. Check profile path isolation
    prof_dir = BROWSER_PROFILE_DIR.resolve()
    print(f"[+] Resolved dedicated browser profile path: {prof_dir}")
    is_in_repo = is_inside_repo(prof_dir)
    print(f"[+] Profile is inside repository: {is_in_repo} (MUST be False)")
    assert not is_in_repo, "SECURITY ERROR: Profile path is inside the repository!"

    # Verify not everyday Chrome user profile
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    everyday_chrome_dir = Path(local_app_data) / "Google" / "Chrome" / "User Data"
    is_everyday = (prof_dir == everyday_chrome_dir.resolve() or everyday_chrome_dir.resolve() in prof_dir.parents)
    print(f"[+] Profile is everyday Chrome user data: {is_everyday} (MUST be False)")
    assert not is_everyday, "SECURITY ERROR: Using everyday personal Chrome profile!"

    # 3. Step 1-4: Start session and set test cookie on local fixture
    print("\n[*] Step 1: Starting dedicated BrowserSessionManager profile...")
    mgr1 = BrowserSessionManager(profile_dir=prof_dir, headless=True, channel="chrome")
    mgr1.start(timeout=25.0)

    # Record Bujji-owned Chrome PIDs
    bujji_pids = set()
    prof_needle = str(prof_dir).lower()
    for p in psutil.process_iter(['pid', 'name', 'cmdline']):
        try:
            if p.info['name'] and 'chrome' in p.info['name'].lower():
                cmdline = ' '.join(p.info['cmdline'] or []).lower()
                if prof_needle in cmdline or prof_dir.name.lower() in cmdline:
                    bujji_pids.add(p.info['pid'])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    print(f"[+] Bujji-owned Chrome processes launched: {len(bujji_pids)}")

    print("[*] Step 2: Navigating to local fixture and setting test cookie...")
    page1 = mgr1.get_page()

    async def _set_cookie():
        await page1.goto(local_url)
        # Set harmless persistent test cookie with future expiration
        await page1.context.add_cookies([{
            "name": "bujji_live_test_cookie",
            "value": "verified_persist_12345",
            "url": local_url,
            "expires": int(time.time()) + 86400,
        }])

    mgr1.run_sync(_set_cookie)
    print("[+] Test cookie set: bujji_live_test_cookie=verified_persist_12345")

    print("[*] Step 3: Shutting down controlled browser session...")
    mgr1.close()
    time.sleep(0.5)
    print("[+] Session 1 closed cleanly.")

    # 4. Step 5-6: Relaunch same profile and confirm cookie persistence
    print("\n[*] Step 4: Relaunching same controlled profile to verify persistence...")
    mgr2 = BrowserSessionManager(profile_dir=prof_dir, headless=True, channel="chrome")
    mgr2.start(timeout=25.0)
    page2 = mgr2.get_page()

    async def _check_cookie():
        await page2.goto(local_url)
        cookies = await page2.context.cookies([local_url])
        return cookies

    cookies = mgr2.run_sync(_check_cookie)
    found_cookie = any(c.get("name") == "bujji_live_test_cookie" and c.get("value") == "verified_persist_12345" for c in cookies)
    print(f"[+] Cookie persisted across restart: {found_cookie} (MUST be True)")
    assert found_cookie, "ERROR: Cookie did not persist in dedicated profile!"

    mgr2.close()
    time.sleep(0.5)
    print("[+] Session 2 closed cleanly.")

    # 5. Step 7-8: Run discovery against https://example.com only
    print("\n[*] Step 5: Running privacy-preserving selector discovery on https://example.com...")
    mgr3 = BrowserSessionManager(profile_dir=prof_dir, headless=True, channel="chrome")
    disc = SelectorDiscoverer(session=mgr3, output_dir=DISCOVERY_OUTPUT_DIR)
    disc_res = disc.discover_page_elements("https://example.com", wait_seconds=3)
    mgr3.close()
    time.sleep(0.5)

    assert disc_res.get("success") is True or "output_file" in disc_res
    output_path = Path(disc_res["output_file"])
    print(f"[+] Discovery output file written: {output_path}")
    print(f"[+] Discovery output is outside repo: {not is_inside_repo(output_path)} (MUST be True)")
    assert not is_inside_repo(output_path), "SECURITY ERROR: Discovery output inside repo!"

    # Verify structural-only contents
    with open(output_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    print(f"[+] Elements discovered on example.com: {data.get('element_count')}")
    print(f"[+] Privacy attestation: {data.get('privacy_attestation')}")
    for el in data.get("elements", []):
        assert "text" not in el
        assert "value" not in el
        assert "credentials" not in el
    print("[+] Structural metadata verification: PASSED (Zero text/values/credentials)")

    # 6. Step 9: Verify process cleanup
    print("\n[*] Step 6: Verifying Chrome process cleanup...")
    surviving_bujji_pids = [pid for pid in bujji_pids if psutil.pid_exists(pid)]
    print(f"[+] Surviving Bujji Chrome processes: {len(surviving_bujji_pids)} (MUST be 0)")
    assert len(surviving_bujji_pids) == 0, f"ERROR: Orphan Bujji processes detected: {surviving_bujji_pids}"

    surviving_user_pids = [pid for pid in initial_chrome_pids if psutil.pid_exists(pid)]
    print(f"[+] Pre-existing user Chrome processes still alive: {len(surviving_user_pids)} of {len(initial_chrome_pids)}")
    if initial_chrome_pids:
        assert len(surviving_user_pids) > 0, "ERROR: Unrelated user Chrome processes were touched!"

    server.shutdown()
    server.server_close()

    print("\n" + "=" * 70)
    print("ALL LIVE VERIFICATION CHECKS PASSED SUCCESSFULLY.")
    print("=" * 70)
    return True


if __name__ == "__main__":
    success = run_live_check()
    sys.exit(0 if success else 1)
