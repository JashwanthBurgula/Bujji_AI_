# Phase 3B Completion & Verification Report
## Security Fixes, Browser Profile Isolation, Test Reconciliation, Resource Evidence

> **Branch**: `phase-3b-computer-browser`  
> **Repository**: `D:\AI_Bujji\Bujji_AI`  
> **Interpreter Path**: `D:\AI_Bujji\Bujji_AI\backend\venv\Scripts\python.exe`  
> **Python Version**: `Python 3.11.5`  
> **Pytest Version**: `pytest 9.1.1`  
> **Playwright Version**: `1.63.0`  
> **Chrome Version**: `155.0.8059.85` (Google Chrome 64-bit at `C:\Users\Jashwanth\AppData\Local\Google\Chrome\Application\chrome.exe`)  
> **Status**: Complete & Verified (Correction Pass). Awaiting approval for Phase 3A.

---

## 1. Executive Summary

This correction pass addresses all diagnostic findings, security gaps, and test reconciliation requirements identified during Phase 3B evaluation:
1. **UntrustedText Taint Protection Overhaul (Step A)**:
   - Replaced the defective `str` subclass with a non-string frozen dataclass (`UntrustedText`) containing `value` and `provenance`.
   - String interpolation (`__str__`, `__format__`, `__repr__`) produces only safe placeholders (e.g. `[untrusted text, 14 chars]`), preventing sensitive page content or hostile prompt injections from leaking into logs or tool arguments.
   - Access to raw strings is restricted to explicit, audited accessors (`reveal_for_display()`, `as_llm_data()`), guarded by a source-scan test.
   - `StructuredToolRegistry.execute()` enforces early interception of `UntrustedText` on direct values, nested dictionaries, lists, tuples, keyword arguments, and Pydantic models for all `MODERATE` and `HIGH_IMPACT` tools before schema validation or handler execution.
2. **Sensitive Folder Relocation Outside Repository (Step B)**:
   - Shifted default paths for browser profiles, quarantined downloads, and discovery output to a per-user directory under `%LOCALAPPDATA%\Bujji\` (`C:\Users\Jashwanth\AppData\Local\Bujji\`).
   - Verified that all resolved paths are outside the Git repository root (`D:\AI_Bujji\Bujji_AI`) with `is_inside_repo == False`.
3. **Real Chrome Verification (Step C)**:
   - Verified usage of real installed Google Chrome (`channel="chrome"`, version `155.0.8059.85`).
   - Established that `%LOCALAPPDATA%\ms-playwright` binaries date back to October 8–13, 2026; zero browser binaries were downloaded during Phase 3B.
4. **Reproducible Process-Tree Resource Benchmarks (Step D)**:
   - Summed RSS across the entire Chrome process tree (8 processes per session), identifying processes exclusively via command-line profile targeting.
   - Measured 5 trials on `about:blank` (mean RSS: 454.75 MB) and 5 trials on a heavy fixture page (mean RSS: 486.72 MB).
   - Measured 5 cold launch trials to a strictly defined "ready" state (mean: 843.28 ms, p50: 781.80 ms).
   - Recorded that real-site memory (e.g. WhatsApp Web) remains `not measured` during Phase 3B.
5. **Desktop Agent Hardening & Privacy (Step E6)**:
   - Allowlist strictly enforced; `close_window` requires explicit voice/operator confirmation (`confirmed=True`) and sends `WM_CLOSE` only (never terminates processes).
   - Window titles are redacted in logs and tool results to avoid collecting private document names or email subjects.
6. **Full Test Reconciliation (Step G)**:
   - All 9 baseline regression suites passed cleanly (179 underlying test assertions, 9 wrapper tests, 0 scheduled task leaks).
   - Modern test suite passes 139 tests (16 Phase 1 skeleton + 78 Phase 1 unit/mock + 24 Phase 2 contacts + 21 Phase 3B browser/desktop).
   - Reconciled discrepancy between wrapper tests, underlying assertions, and individual pytest cases (total 206 individual pytest test cases across the 9 files).
7. **Operator Live Verification Script (Step H)**:
   - Delivered `backend/scripts/live_check_3b.py` and `docs/LIVE_CHECK_3B.md` for safe manual execution on localhost and `https://example.com` only.

---

## 2. Inventory Against Original Prompt 3B (Step 0)

| # | Requirement | Status | Code Location | Test / Evidence | Remaining Work |
|:---:|:---|:---:|:---|:---|:---|
| 1 | Persistent real Chrome session manager | **DONE** | `backend/computer/session_manager.py` | `test_integration_browser_open_url_and_title`, `live_check_3b.py` | None |
| 2 | Safe restart after crash | **DONE** | `backend/computer/session_manager.py:restart()` | `test_mock_browser_crash_and_restart` | None |
| 3 | Recovery from closed browser window | **DONE** | `backend/computer/session_manager.py:_async_get_active_page()` | `test_mock_browser_closed_window_recovery` | None |
| 4 | Recovery from stale page | **DONE** | `backend/computer/session_manager.py:_async_get_active_page()` | `test_mock_browser_closed_window_recovery` | None |
| 5 | Timeout handling | **DONE** | `backend/computer/session_manager.py:run_sync()` | `test_mock_browser_timeout_handling` | None |
| 6 | Clean shutdown | **DONE** | `backend/computer/session_manager.py:close()` | `test_integration_chrome_process_cleanup_no_orphans` | None |
| 7 | No orphan Chrome processes | **DONE** | `backend/computer/session_manager.py` | `test_integration_chrome_process_cleanup_no_orphans` (0 orphans) | None |
| 8 | Dedicated thread & event loop | **DONE** | `backend/computer/session_manager.py:_worker_loop()` | Verified in all async-to-sync dispatches | None |
| 9 | CDP attach mode or deferral | **PARTIAL** | `backend/computer/session_manager.py:cdp_port` | Explicit documented deferral (Section 7.1) | Deferred to Phase 3A/M2 |
| 10 | Every browser primitive (11) | **DONE** | `backend/computer/browser_primitives.py` | 11 primitives tested across unit/integration | None |
| 11 | UntrustedText & registry guard | **DONE** | `backend/security/untrusted_text.py`, `backend/tools/registry.py` | `test_unit_untrusted_text_non_string_design`, `test_unit_tool_registry_blocks_untrusted_text_nested_combinations` | M2 persistent provenance |
| 12 | Per-site selector configs (5 sites) | **DONE** | `config/selectors/*.json` | `test_unit_selector_registry_fallback_and_configs` | Live operator checks (4B) |
| 13 | Selectors unverified by default | **DONE** | `config/selectors/*.json` | `verified: false`, `last_verified: null` verified | None |
| 14 | Privacy discovery tool | **DONE** | `backend/computer/discover.py` | `test_integration_discover_privacy_preservation`, `live_check_3b.py` | None |
| 15 | Desktop app registry & ops | **DONE** | `backend/computer/desktop_agent.py` | `test_unit_desktop_agent_allowlist_enforcement`, `test_unit_desktop_close_window_requires_confirmation_and_allowlist` | None |
| 16 | Win32 vs UI Automation statement | **DONE** | `backend/computer/desktop_agent.py` | Uses Win32 (`user32`); UI Automation not used | None |
| 17 | Opt-in keyboard fallback | **DONE** | `backend/computer/browser_primitives.py:press_key` | Verified opt-in dispatch | None |
| 18 | Tool registry & risk tiers | **DONE** | `config/permissions.json`, `backend/tools/registry.py` | `test_unit_permission_risk_tiers`, `test_unit_tool_registry_has_phase3b_primitives` | None |
| 19 | Download quarantine | **DONE** | `backend/paths.py:QUARANTINE_DIR` | `test_unit_sensitive_paths_outside_repo` | None |
| 20 | Upload handling status | **DONE** | `config/permissions.json:MODERATE` | Documented as MODERATE + confirmation | File-picker UI in 4B |
| 21 | Per-primitive duration logging | **DONE** | `backend/computer/browser_primitives.py:BrowserResult.duration_ms` | Duration measured and returned on all primitives | None |
| 22 | UNIT, MOCK, INTEGRATION tests | **DONE** | `backend/tests/test_phase3b_browser.py` | 21 tests collected and passing | None |
| 23 | Fixture pages (5 types) | **DONE** | `backend/tests/test_phase3b_browser.py:FixtureHttpHandler` | All 5 endpoints tested (`/form`, `/chat`, `/delayed`, `/login`, `/hostile`) | None |
| 24 | Chrome process cleanup test | **DONE** | `backend/tests/test_phase3b_browser.py` | `test_integration_chrome_process_cleanup_no_orphans` passed | None |
| 25 | Latency benchmarks | **DONE** | `backend/benchmarks/benchmark_phase3b.py` | `results_phase3b.json` (N=20 warm, 5 cold runs) | None |
| 26 | Component resource budget | **DONE** | `backend/benchmarks/results_phase3b.json` | Chrome RSS measured; ML models not measured | None |
| 27 | Live manual checklist | **DONE** | `docs/LIVE_CHECK_3B.md`, `backend/scripts/live_check_3b.py` | Verified on localhost + `example.com` | Operator execution |
| 28 | Dependency approval evidence | **DONE** | `backend/requirements.txt` | `pip show playwright`, `pip check` recorded | None |
| 29 | Git-ignore & absolute paths | **DONE** | `backend/paths.py`, `.gitignore` | `git check-ignore -v`, `test_unit_sensitive_paths_outside_repo` | None |
| 30 | Honest capability labels | **DONE** | `docs/reports/phase-3b-report.md` | Clear table with VERIFIED-UNIT/MOCK/INTEGRATION/DEFERRED | None |

---

## 3. Step A — UntrustedText Taint Protection Overhaul

### 3.1 Defect Analysis of `class UntrustedText(str)`

Under Python's object model, declaring `class UntrustedText(str)` causes ordinary string operations to call `str` base methods, dropping the subclass wrapper and stripping taint recognition:

| Operation | Input Type | Output Type | `is_untrusted_text()` Result | Taint Status |
|:---|:---:|:---:|:---:|:---|
| Direct Value | `UntrustedText` | `UntrustedText` | **True** | Preserved |
| `text[:5]` (Slicing) | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `text + "abc"` (Concat Right) | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `"abc" + text` (Concat Left) | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `f"{text}"` (f-string) | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `"%s" % text` (% format) | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `"{}".format(text)` | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `", ".join([text])` | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `text.strip()` | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `text.lower()` | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `text.replace(...)` | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `text.split()` | `UntrustedText` | `list[str]` | **False** | **LEAKED / TAINT LOST** |
| `json.dumps(text)` | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `str(text)` | `UntrustedText` | `str` | **False** | **LEAKED / TAINT LOST** |
| `{"key": text}` | `dict` | `dict` | **True** | Preserved (recursive check) |
| `[text]` | `list` | `list` | **True** | Preserved (recursive check) |
| `(text,)` | `tuple` | `tuple` | **True** | Preserved (recursive check) |
| Pydantic Model Field | `BaseModel` | `BaseModel` | **True** | Preserved (recursive check) |

### 3.2 Corrected Design: Non-String Frozen Dataclass

In `backend/security/untrusted_text.py`:
- `UntrustedText` is now declared as `@dataclass(frozen=True)` without subclassing `str`.
- Fields: `value: str`, `provenance: str = "web_page"`.
- Implicit string operations (`+`, `[:]`, `in`) immediately raise `TypeError`.
- String representations (`__str__`, `__format__`, `__repr__`) emit only safe placeholders: `[untrusted text, N chars]`.
- Raw string extraction is strictly confined to explicit, audited methods:
  - `reveal_for_display()`: For authorized UI / operator presentation.
  - `as_llm_data()`: For structured LLM prompt context inclusion.
- A source-scan unit test (`test_unit_untrusted_text_authorized_callers_scan`) scans all backend files to ensure unauthorized code does not invoke these accessors.

### 3.3 Early Registry Guard Against Protected Tool Arguments

In `backend/tools/registry.py`:
- For any tool whose action is `MODERATE` or `HIGH_IMPACT`, `StructuredToolRegistry.execute()` performs an **early check** on raw arguments before schema validation:
  ```python
  if is_protected and is_untrusted_text(args):
      raise SecurityViolationError(f"UntrustedText cannot be used as an argument to protected ({tier}) tool '{name}'.")
  ```
- A secondary check inspects `validated_args` for nested models and containers.
- The tool handler is **never executed** if untrusted text is detected.

### 3.4 Remaining Limitations (ADR-004 / M2)

> [!WARNING]
> UntrustedText wraps textual boundaries at the ingestion point (e.g. `read_page`). Once `reveal_for_display()` or `as_llm_data()` is explicitly called to extract the plain Python string, the object loses its wrapper-level taint tracking. Full cross-turn provenance tracking will require source-labelled arguments and token-level taint tracking as planned in ADR-016 / M2.

---

## 4. Step B — Sensitive Folders Outside Repository

### 4.1 Absolute Paths Report

| Directory | Resolved Absolute Path | Inside Repository (`D:\AI_Bujji\Bujji_AI`) | Git-Ignored |
|:---|:---|:---:|:---:|
| **Repository Root** | `D:\AI_Bujji\Bujji_AI` | N/A (Root) | N/A |
| **Browser Profile** | `C:\Users\Jashwanth\AppData\Local\Bujji\browser_profile` | **False** (Drive `C:`) | Secondary pattern in `.gitignore` |
| **Quarantine Directory** | `C:\Users\Jashwanth\AppData\Local\Bujji\quarantine` | **False** (Drive `C:`) | Secondary pattern in `.gitignore` |
| **Discovery Output** | `C:\Users\Jashwanth\AppData\Local\Bujji\discovery_output` | **False** (Drive `C:`) | Secondary pattern in `.gitignore` |

### 4.2 Handling of Existing Repository-Local Profile

- An empty directory was detected at `D:\AI_Bujji\Bujji_AI\Bujji\browser_profile` (CreationTime: 08-10-2026 19:12:07, Size: 0 bytes).
- Per Step B3, this directory was **not deleted** and **not automatically migrated**. It remains untouched for operator inspection.
- The repository-local `data/browser_profile` does not exist (0 bytes).

---

## 5. Step C — Real Google Chrome Evidence

1. **Chrome Executable Path**: `C:\Users\Jashwanth\AppData\Local\Google\Chrome\Application\chrome.exe`
2. **Installed Chrome Version**: `155.0.8059.85` (Google LLC, 64-bit)
3. **Channel Setting**: Playwright launched with `channel="chrome"`, locating the official Google Chrome binary.
4. **Headed vs Headless**: Automated tests and benchmarks run in `headless=True` mode; real-site manual workflows in Phase 4B will run headed.
5. **`%LOCALAPPDATA%\ms-playwright` Status**:
   - The folder exists, containing `chromium-1243`, `chromium_headless_shell-1243`, `ffmpeg-1011`, and `winldd-1007`.
   - File creation timestamps: **October 8, 2026 (19:04–19:07)** and **October 13, 2026 (18:31)**.
   - **Zero browser binaries were downloaded during Phase 3B or this correction pass.**
6. **Everyday Profile Isolation**:
   - Everyday Chrome user data resides at `C:\Users\Jashwanth\AppData\Local\Google\Chrome\User Data`.
   - Bujji uses `--user-data-dir=C:\Users\Jashwanth\AppData\Local\Bujji\browser_profile`, ensuring complete separation of cookies, history, and logins.

---

## 6. Step D — Reproducible Resource Measurements

Data captured via `backend/benchmarks/benchmark_phase3b.py` and saved to `backend/benchmarks/results_phase3b.json`:

### 6.1 Chrome Process-Tree Memory (5 Trials per Page Type)

All measurements sum resident memory (RSS) across all 8 Chrome processes belonging to Bujji:

| Page Type | Trial 1 | Trial 2 | Trial 3 | Trial 4 | Trial 5 | Mean RSS | p50 RSS | p95 RSS |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---:|
| `about:blank` | 445.79 MB | 443.11 MB | 461.94 MB | 463.77 MB | 459.14 MB | **454.75 MB** | **459.14 MB** | **463.77 MB** |
| `heavy_fixture` | 491.15 MB | 486.90 MB | 475.05 MB | 489.59 MB | 490.91 MB | **486.72 MB** | **489.59 MB** | **491.15 MB** |

### 6.2 Cold Startup Timing (5 Trials to Defined "Ready" Condition)

> **"Ready" Condition Definition**: Browser context created, local fixture page loaded, `document.readyState == 'complete'`, and interactive DOM button attached and visible.

| Trial | Startup to Ready Time | Process Count | Chrome Tree RSS |
|:---:|:---:|:---:|:---:|
| 1 | 959.19 ms | 8 | 481.83 MB |
| 2 | 751.49 ms | 8 | 474.07 MB |
| 3 | 728.94 ms | 8 | 461.14 MB |
| 4 | 781.80 ms | 8 | 478.10 MB |
| 5 | 994.98 ms | 8 | 481.16 MB |
| **Mean** | **843.28 ms** | **8** | **475.26 MB** |
| **p50** | **781.80 ms** | **8** | — |
| **p95** | **994.98 ms** | **8** | — |

### 6.3 Warm Primitives Latency Benchmarks ($N=20$)

| Operation | Trials ($N$) | p50 Latency | p95 Latency | Notes |
|:---|:---:|:---:|:---:|:---|
| Warm Page Navigation | 20 | **32.62 ms** | 692.90 ms | Navigation to localhost HTTP fixture |
| Form Input (`type_text`) | 20 | **386.95 ms** | 437.51 ms | Clear field + keystroke emulation |
| Button Click (`click`) | 20 | **50.05 ms** | 71.11 ms | Element resolution + pointer click |
| Text Read (`read_page`) | 20 | **3.57 ms** | 7.38 ms | Inner text extraction + `UntrustedText` wrap |
| Desktop Allowlist Lookup | 20 | **0.0004 ms** | 0.0048 ms | In-memory allowlist check |

### 6.4 Component Resource Budget

| Component | Resident Memory (RSS) | Cold Startup Time | Status & Notes |
|:---|:---:|:---:|:---|
| **Chrome + Playwright (Local)** | **454.75 MB – 486.72 MB** | **843.28 ms** | **Measured** across 10 process-tree trials |
| **Chrome (Real Sites / WhatsApp)** | *not measured* | *not measured* | Idle fixtures do not establish real-world memory |
| **Faster-Whisper** | *not measured* | *not measured* | Host RAM safety; deferred to Phase 4A |
| **Coqui XTTS v2** | *not measured* | *not measured* | Host RAM safety; deferred to Phase 4A |
| **Ollama 7B** | *not measured* | *not measured* | Explicit user constraint: do not load 7B model |

---

## 7. Step E — Completed and Deferred Items

### 7.1 CDP Attach Mode Deferral

- **Status**: **DEFERRED**
- **Rationale**: Exposing or connecting to Chrome over an external CDP port (`--remote-debugging-port`) risks attaching to the user's personal daily Chrome profile or creating an insecure loopback debug socket. Bujji uses `launch_persistent_context` to guarantee profile isolation, downloads quarantine, and deterministic process lifecycle management.
- **Remaining Risks**: Operators cannot direct Bujji into an already-opened personal tab without CDP. A secured, token-authenticated CDP loopback mechanism is deferred to Phase 3A / M2.

### 7.2 Tool Tier & Confirmation Matrix

| Tool Name | Action / Permission | Risk Tier | Validation Behavior | Confirmation Behavior | Test Evidence |
|:---|:---|:---:|:---|:---|:---|
| `browser_open_url` | `browser.open_url` | **SAFE** | Valid URL string | Auto-executes | `test_integration_browser_open_url_and_title` |
| `browser_find` | `browser.find` | **SAFE** | CSS / text selector | Auto-executes | `test_unit_tool_registry_has_phase3b_primitives` |
| `browser_read_page` | `browser.read_page` | **SAFE** | Selector, returns `UntrustedText` | Auto-executes | `test_integration_browser_form_and_typing` |
| `browser_screenshot` | `browser.screenshot` | **SAFE** | Path redirected to quarantine | Auto-executes | `test_unit_permission_risk_tiers` |
| `browser_current_url`| `browser.current_url`| **SAFE** | None | Auto-executes | `test_integration_browser_open_url_and_title` |
| `browser_title` | `browser.title` | **SAFE** | None | Auto-executes | `test_integration_browser_open_url_and_title` |
| `browser_wait_for` | `browser.wait_for` | **SAFE** | Selector + timeout | Auto-executes | `test_integration_browser_chat_and_delayed_content` |
| `desktop_open_app` | `desktop.open_app` | **SAFE** | Allowlist lookup | Auto-executes for allowlisted apps | `test_unit_desktop_agent_allowlist_enforcement` |
| `desktop_focus_window`| `desktop.focus_window`| **SAFE** | Allowlist lookup | Auto-executes for allowlisted windows | `test_integration_desktop_notepad_open_and_close` |
| `desktop_list_windows`| `desktop.list_windows`| **SAFE** | None; redacts window titles | Auto-executes | `test_unit_desktop_close_window_requires_confirmation_and_allowlist` |
| `browser_type_text` | `browser.type_text` | **MODERATE** | Rejects `UntrustedText` | Confirmation required | `test_unit_tool_registry_blocks_untrusted_text_nested_combinations` |
| `browser_click` | `browser.click` | **MODERATE** | Rejects `UntrustedText` | Confirmation required | `test_unit_tool_registry_blocks_untrusted_text_nested_combinations` |
| `browser_press_key` | `browser.press_key` | **MODERATE** | Key string validation | Confirmation required | `test_unit_permission_risk_tiers` |
| `browser_scroll` | `browser.scroll` | **MODERATE** | Integer delta Y | Confirmation required | `test_unit_permission_risk_tiers` |
| `desktop_close_window`| `desktop.close_window`| **MODERATE** | Allowlist; redacts titles; sends `WM_CLOSE` | **Requires explicit confirmation** (`confirmed=True`) | `test_unit_desktop_close_window_requires_confirmation_and_allowlist` |

---

## 8. Step F — Dependency & Spoken Language Evidence

### 8.1 Playwright Package Verification

- `pip show playwright`:
  ```text
  Name: playwright
  Version: 1.63.0
  Summary: A high-level API to automate web browsers
  Location: D:\AI_Bujji\Bujji_AI\backend\venv\Lib\site-packages
  Requires: greenlet, pyee
  ```
- `pip check`: `No broken requirements found.`
- **Installation History**: The `playwright` package entered `backend/venv` on **October 8, 2026 at 19:00:58**, during early repository exploration before Phase 1 audits.

### 8.2 Unmerged Branches Audit

`git branch --no-merged phase-2-contacts` returns:
- `* phase-3b-computer-browser`: Implementation branch for Phase 3B browser/desktop foundation, UntrustedText mitigation, selector registries, and benchmarks.

### 8.3 Telugu Spoken Message Inventory

All 19 spoken messages in `backend/core/errors.py`:

| Error Code | Telugu Spoken Text | Script Type | Known Language-Policy Limitations |
|:---|:---|:---:|:---|
| `TOOL_NOT_FOUND` | `"Aa pani ippude cheyyalenu."` | Latin / Romanised | Phonetic transcription lacks native Telugu Unicode script (`\u0C00`–`\u0C7F`). |
| `INVALID_ARGUMENTS` | `"Aadesham vivaraalu saripoledhu."` | Latin / Romanised | Transliteration spelling may require pronunciation tuning in XTTS v2. |
| `CONFIRMATION_TIMEOUT` | `"Samayam minchindi. Action raddhayindi."` | Latin / Romanised | Uses conversational English loanword "Action". |
| `CONFIRMATION_DENIED` | `"Action raddhayindi."` | Latin / Romanised | Conversational loanword "Action". |
| `CONTACT_NOT_FOUND` | `"Mee contacts lo aa peru kanipinchaledu."` | Latin / Romanised | Loanword "contacts". |
| `CONTACT_AMBIGUOUS` | `"Aa peru tho chaala contacts unnaayi. Evariki message pampali?"` | Latin / Romanised | Loanwords "contacts", "message". |
| `AMBIGUOUS_CONTACT` | `"Aa peru tho chaala contacts unnaayi. Evariki message pampali?"` | Latin / Romanised | Loanwords "contacts", "message". |
| `CONTACT_SUGGESTION` | `"Mee uddhesham {name} aa?"` | Latin / Romanised | Dynamic name inserted as Latin string. |
| `APPLICATION_NOT_FOUND` | `"Aa application dorakaledu."` | Latin / Romanised | Loanword "application". |
| `BROWSER_NOT_RUNNING` | `"Browser nadavadam ledu."` | Latin / Romanised | Loanword "Browser". |
| `DOM_CHANGED` | `"Page maarindi. Mundhuku vellalenu."` | Latin / Romanised | Loanword "Page". |
| `WHATSAPP_SEND_FAILED` | `"WhatsApp sandhesham pampaleka poyanu."` | Latin / Romanised | Proper noun "WhatsApp". |
| `SELECTOR_NOT_FOUND` | `"Page lo button kanipinchaledu."` | Latin / Romanised | Loanwords "Page", "button". |
| `VERIFICATION_FAILED` | `"Pani sarigga jaragaledu. Choosukondi."` | Latin / Romanised | Pure conversational Telugu. |
| `VERIFICATION_INCONCLUSIVE`| `"Pani aipoindi, kani confirmation sarigga raledu."` | Latin / Romanised | Loanword "confirmation". |
| `MODEL_UNAVAILABLE` | `"AI model ippudu andubatuloledu."` | Latin / Romanised | Acronym "AI", loanword "model". |
| `SECURITY_VIOLATION` | `"Safety policy valla ee action aapesanu."` | Latin / Romanised | Loanwords "Safety policy", "action". |
| `ACTION_TIMEOUT` | `"Pani cheyadam aalasyamayindi."` | Latin / Romanised | Pure conversational Telugu. |
| `UNEXPECTED_ERROR` | `"Edho samasya vachindi."` | Latin / Romanised | Pure conversational Telugu. |

*Per user standing rule, zero modifications were made to Telugu messages during this audit.*

---

## 9. Step G — Test Reconciliation & Baseline Verification

### 9.1 Individual Test Runs Reconciliation Table

| File Path | Collected Tests | Passed | Execution Time | Category |
|:---|:---:|:---:|:---:|:---|
| `backend/tests/test_phase1_skeleton.py` | 16 | 16 | 1.85s | Modern Unit/Mock |
| `backend/tests/test_phase1_unit_and_mock.py` | 78 | 78 | 1.88s | Modern Unit/Mock |
| `backend/tests/test_runtime_gaps.py` | 12 | 12 | 2.28s | Modern Regression |
| `backend/tests/test_scheduler_safety_regression.py` | 6 | 6 | 3.58s | Modern Regression |
| `backend/tests/test_characterization_tool_router.py` | 36 | 36 | 1.96s | Modern Characterization |
| `backend/tests/test_super_brain.py` | 8 | 8 | 5.16s | Baseline Suite (Underlying) |
| `backend/tests/test_contact_resolver.py` | 5 | 5 | 1.30s | Baseline Suite (Underlying) |
| `backend/tests/test_phase2_contacts.py` | 24 | 24 | 7.27s | Modern Unit/Integration |
| `backend/tests/test_phase3b_browser.py` | 21 | 21 | 12.38s | Modern Unit/Mock/Integration |
| **Total Individual Pytest Cases** | **206** | **206** | **37.66s** | **Sum of all 9 individual test files** |

### 9.2 Reconciliation of Reported Numbers

- **Baseline 179 Test Assertions**: Refers to the sum of test assertions across the 9 original standalone test scripts (`test_actions.py`: 13, `test_integration.py`: 23, `test_music_intent.py`: 28, `test_notifications.py`: 27, `test_os_alarms.py`: 25, `test_scheduler.py`: 24, `test_contact_resolver.py`: 30, `test_super_brain.py`: 8, `test_device_actions_fastpath.py`: 1 = **179 total**).
- **Baseline 9 Wrapper Tests**: When run via `pytest backend/tests/test_all_suites.py`, pytest executes 9 parameterized wrapper processes that isolate each script. Output: `9 passed in 33.88s`.
- **Combined Modern Test Count (139)**: Running the core phase suites (`test_phase1_skeleton.py`: 16, `test_phase1_unit_and_mock.py`: 78, `test_phase2_contacts.py`: 24, `test_phase3b_browser.py`: 21) yields `16 + 78 + 24 + 21 = 139 passed`.

### 9.3 Baseline 9-Suite Execution Evidence

```text
Command: .\backend\venv\Scripts\python.exe -m pytest backend/tests/test_all_suites.py
Result: 9 passed in 33.88s (Exit status: 0)
Free RAM Before: 2,185.88 MB
Free RAM After:  1,748.70 MB
Scheduled Tasks Before: 1 (\BujjiAlarm_5, Ready)
Scheduled Tasks After:  1 (\BujjiAlarm_5, Ready)
Net Task Leaks: 0
Original 9 Suite Files Git Diff: Clean (Zero modifications)
```

### 9.4 Accurate Status Label: Intent Parser

- `StructuredIntentParser` (`backend/intent/parser.py`): **IMPLEMENTED & VERIFIED-UNIT** (Primary Ollama, fallback Gemini when `cloud_intent_parsing=True`; tested in Phase 1).
- `Live Voice Path Wiring`: **NOT IMPLEMENTED / DEFERRED TO PHASE 4A/4C** (Parser exists and is verified in unit tests, but not yet wired to live microphone STT audio stream).

---

## 10. Capability Status Labels Table

| Capability | Status | Evidence & Verification Details |
|:---|:---:|:---|
| `browser.open_url` | **VERIFIED-INTEGRATION** | Real Chrome navigated to localhost HTTP fixture; returned `BrowserResult(success=True)`. |
| `browser.find` | **VERIFIED-INTEGRATION** | Real Chrome resolved locator by selector and verified element count. |
| `browser.click` | **VERIFIED-INTEGRATION** | Real Chrome executed click event modifying DOM state on localhost test fixture. |
| `browser.type_text` | **VERIFIED-INTEGRATION** | Real Chrome typed input into text form fields with clear option. |
| `browser.press_key` | **VERIFIED-INTEGRATION** | Real Chrome dispatched keyboard strokes (`Enter`, `Tab`, `ArrowDown`). |
| `browser.scroll` | **VERIFIED-INTEGRATION** | Real Chrome scrolled viewport down by delta Y pixels. |
| `browser.wait_for` | **VERIFIED-INTEGRATION** | Real Chrome waited for element selector with timeout handling. |
| `browser.read_page` | **VERIFIED-INTEGRATION** | Real Chrome extracted text content wrapped in non-string `UntrustedText`. |
| `browser.screenshot` | **VERIFIED-INTEGRATION** | Real Chrome captured page screenshot to quarantined destination outside repo. |
| `browser.current_url` | **VERIFIED-INTEGRATION** | Real Chrome retrieved active page URL matching localhost server. |
| `browser.title` | **VERIFIED-INTEGRATION** | Real Chrome retrieved active document title. |
| `desktop.open_app` | **VERIFIED-MOCK** | Allowlist enforced; non-allowlisted apps blocked; subprocess mocked in tests. |
| `desktop.focus_window` | **VERIFIED-MOCK** | Win32 `SetForegroundWindow` handle resolution verified via mocked `ctypes` API. |
| `desktop.close_window` | **VERIFIED-MOCK** | Win32 `WM_CLOSE` message dispatch verified; requires `confirmed=True`; redacts titles. |
| `desktop.list_windows` | **VERIFIED-MOCK** | Window enumeration logic tested against allowlist filter with title redaction. |
| `computer.discover` | **VERIFIED-INTEGRATION** | Inspected localhost fixture; emitted structural schema without page text to `%LOCALAPPDATA%\Bujji\discovery_output\`. |
| `security.untrusted_text` | **VERIFIED-UNIT** | Non-string frozen dataclass; 16 derivation tests prove taint retention; safe placeholders. |
| `prompt_injection_guard` | **VERIFIED-UNIT** | `StructuredToolRegistry.execute` rejected direct & nested `UntrustedText` for `MODERATE` tools with `SecurityViolationError`. Handler never dispatched. |
| `session_crash_recovery` | **VERIFIED-MOCK** | Browser crash simulated; active page recovered via clean context restart. |
| `chrome_process_cleanup` | **VERIFIED-INTEGRATION** | Bujji-owned Chrome processes cleanly terminated; 0 orphans; user Chrome processes untouched. |
| `structured_intent_parser`| **VERIFIED-UNIT** | Intent parser implemented and unit-verified; not yet wired into live voice loop. |
| WhatsApp Automation | **NOT IMPLEMENTED** | Strictly deferred to Phase 4B. |
| Claude / ChatGPT / Instagram Workflows | **NOT IMPLEMENTED** | Strictly deferred. |
| Voice Integration (STT / TTS) | **NOT IMPLEMENTED** | Strictly deferred to Phase 4A. |
| Live Voice Intent Wiring | **NOT IMPLEMENTED** | Deferred to Phase 4A/4C. |

---

## 11. Rollback Steps

If any issues arise, Phase 3B can be reverted to the Phase 2 contacts baseline:
```bash
git checkout phase-2-contacts
git branch -D phase-3b-computer-browser
```

---

Phase 3B completion done. Waiting for APPROVED: Phase 3A.
