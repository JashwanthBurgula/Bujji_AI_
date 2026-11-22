# Bujji Phase 3B — Live Verification Checklist for Operator

> **Document**: `docs/LIVE_CHECK_3B.md`  
> **Target**: Browser and Desktop Foundation Verification  
> **Safety Boundary**: Localhost test fixture and `https://example.com` ONLY.  
> **Strict Restrictions**: Never visit WhatsApp, Claude, ChatGPT, Instagram, or any site requiring login or credentials during automated checks.

---

## 1. Overview and Pre-flight Conditions

This live verification procedure validates:
1. That Bujji launches a real Google Chrome instance (`channel="chrome"`) with a dedicated automation profile.
2. That the dedicated profile directory is located strictly outside the repository (`%LOCALAPPDATA%\Bujji\browser_profile`) and is completely isolated from your daily personal Chrome profile (`AppData\Local\Google\Chrome\User Data`).
3. That session state (cookies) persists across browser restarts in the dedicated profile.
4. That the privacy-preserving discovery tool inspects `https://example.com` and records structural metadata only (tags, roles, ARIA attributes) with zero page text, input values, or credentials.
5. That Bujji's `BrowserSessionManager` shuts down its own Chrome process tree cleanly with zero orphan processes, leaving all of your existing personal Chrome sessions completely untouched.

---

## 2. Automated Live Verification Script

You can execute the entire verified sequence automatically using the project's virtual environment:

### Command

```powershell
cd D:\AI_Bujji\Bujji_AI
.\backend\venv\Scripts\python.exe backend/scripts/live_check_3b.py
```

### Expected Output

```text
======================================================================
BUJJI PHASE 3B — OPERATOR LIVE VERIFICATION CHECK
======================================================================
[*] Pre-existing user Chrome processes detected: 14
[+] Started local test fixture server: http://127.0.0.1:xxxxx
[+] Resolved dedicated browser profile path: C:\Users\<Username>\AppData\Local\Bujji\browser_profile
[+] Profile is inside repository: False (MUST be False)
[+] Profile is everyday Chrome user data: False (MUST be False)

[*] Step 1: Starting dedicated BrowserSessionManager profile...
[+] Bujji-owned Chrome processes launched: 8
[*] Step 2: Navigating to local fixture and setting test cookie...
[+] Test cookie set: bujji_live_test_cookie=verified_persist_12345
[*] Step 3: Shutting down controlled browser session...
[+] Session 1 closed cleanly.

[*] Step 4: Relaunching same controlled profile to verify persistence...
[+] Cookie persisted across restart: True (MUST be True)
[+] Session 2 closed cleanly.

[*] Step 5: Running privacy-preserving selector discovery on https://example.com...
[+] Discovery output file written: C:\Users\<Username>\AppData\Local\Bujji\discovery_output\example_com_discovered.json
[+] Discovery output is outside repo: True (MUST be True)
[+] Elements discovered on example.com: 3
[+] Privacy attestation: {'contains_page_text': False, 'contains_input_values': False, 'contains_credentials': False, 'contains_chat_messages': False}
[+] Structural metadata verification: PASSED (Zero text/values/credentials)

[*] Step 6: Verifying Chrome process cleanup...
[+] Surviving Bujji Chrome processes: 0 (MUST be 0)
[+] Pre-existing user Chrome processes still alive: 14 of 14

======================================================================
ALL LIVE VERIFICATION CHECKS PASSED SUCCESSFULLY.
======================================================================
```

---

## 3. Manual Step-by-Step Operator Checklist

If you prefer to run each step interactively in PowerShell:

### Step 1: Verify Profile Isolation
```powershell
.\backend\venv\Scripts\python.exe -c "from backend.paths import BROWSER_PROFILE_DIR, is_inside_repo; print('Profile:', BROWSER_PROFILE_DIR); print('Inside repo:', is_inside_repo(BROWSER_PROFILE_DIR))"
```
**Expected**: Prints `%LOCALAPPDATA%\Bujji\browser_profile` and `Inside repo: False`.

### Step 2: Verify Chrome Launch & Navigation on Localhost
```powershell
.\backend\venv\Scripts\python.exe -c "from backend.computer.browser_primitives import browser_primitives; res = browser_primitives.open_url('http://127.0.0.1:8000'); print('Navigated:', res.success)"
```
**Expected**: Returns `BrowserResult(success=True)`.

### Step 3: Verify UntrustedText Prompt-Injection Guard
```powershell
.\backend\venv\Scripts\python.exe -c "from backend.security.untrusted_text import UntrustedText; from backend.tools.registry import structured_tool_registry; u = UntrustedText('malicious payload'); structured_tool_registry.execute('browser_type_text', {'selector': 'input', 'text': u})"
```
**Expected**: Fails closed immediately with `SecurityViolationError: UntrustedText cannot be used as an argument to protected (MODERATE) tool 'browser_type_text'`.

### Step 4: Verify Clean Session Teardown
```powershell
.\backend\venv\Scripts\python.exe -c "from backend.computer.session_manager import browser_session; browser_session.close(); print('Closed cleanly')"
```
**Expected**: Prints `Closed cleanly`. Bujji Chrome processes terminate without affecting existing Chrome tabs.

---

## 4. Acceptance Status

- **Status**: The script and test harness are verified and ready for execution.
- **Verification Rule**: Per Standing Rule 2, this workflow remains `IMPLEMENTED` / `VERIFIED-INTEGRATION` until the operator runs the script above and gives explicit confirmation.
