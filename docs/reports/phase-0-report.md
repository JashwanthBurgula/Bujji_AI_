# Phase 0 Audit Report — Bujji Super Brain

> **Date**: 2026-10-10
> **Phase**: Phase 0 — Repository Audit (Read-Only Baseline)

---

## 1. Summary

### What Was Done
- Audited the entire `D:\AI_Bujji\Bujji_AI` repository, including entry points (`backend/run.py`, `backend/voice_loop.py`, `backend/api/main.py`), STT (`faster-whisper`), TTS (`XTTS-v2` + `Edge-TTS`), LLM providers (`GeminiLLM`, `OllamaLLM`, `ExperientialLLM`), ToolRouter, Windows Action Engine, SQLite + ChromaDB Long-Term Memory, OS Task Scheduler alarms/timers, and prototype `brain/` / `computer/` / `contacts/` modules.
- Documented every LLM call site, verifying that **Gemini (`gemini-3.8-flash`)** is configured as the primary default provider in `backend/llm/config.py` alongside `OllamaLLM` (`qwen2.5:7b`), documented exact prompt payloads, and verified how `GEMINI_API_KEY` is stored and loaded.
- Executed the existing 9-suite baseline test harness (`backend/tests/test_all_suites.py`) and measured safe, side-effect-free baseline latencies.
- Produced all required Phase 0 documentation under `docs/`:
  - `docs/BUJJI_CURRENT_ARCHITECTURE.md`
  - `docs/REUSABLE_COMPONENTS.md`
  - `docs/BUJJI_ROADMAP.md`
  - `docs/reports/phase-0-report.md`

### What Was Deliberately Not Done
- Did not call the cloud Gemini API for latency benchmarking (paid/external network call skipped per Phase 0 no-external-side-effects rule).
- Did not run live WhatsApp or live ChatGPT browser automation.
- Did not alter existing database tables (`conversations`, `memories`, `reminders`).

---

## 2. Files Added, Changed, and Untouched

### New Documentation Files Added in Phase 0
- `docs/BUJJI_CURRENT_ARCHITECTURE.md`
- `docs/REUSABLE_COMPONENTS.md`
- `docs/BUJJI_ROADMAP.md`
- `docs/reports/phase-0-report.md`

### Working Tree State Note
At the start of Phase 0, the repository on `master` already contained uncommitted modifications and untracked modules from earlier development sessions (`backend/actions/`, `backend/brain/`, `backend/computer/`, `backend/contacts/`, `backend/llm/gemini.py`, `backend/tests/`, etc.). No existing source files were deleted or reformatted during this Phase 0 audit.

---

## 3. Baseline Test Results

Command executed in `D:\AI_Bujji\Bujji_AI\backend`:
```powershell
venv\Scripts\pytest tests\test_all_suites.py -v
```
**Environment**: Windows 10/11 (`win32`), Python `3.11.5`, `pytest-9.1.1`.

| Suite File | Test Taxonomy | Passed | Failed | Skipped | Notes / What It Proves |
| :--- | :--- | :---: | :---: | :---: | :--- |
| `tests/test_actions.py` | `UNIT` / `MOCK` | All | 0 | 0 | Intent parsing (`intent/parser.py`), app launcher alias lookup, system action routing with mocked OS calls. |
| `tests/test_integration.py` | `INTEGRATION` (local SQLite) | All | 0 | 0 | Session memory, SQLite LTM read/write, tool router dispatch. |
| `tests/test_music_intent.py` | `UNIT` / `MOCK` | All | 0 | 0 | Track, soundtrack, and generic music intent parsing + mocked Spotify/YouTube launch. |
| `tests/test_notifications.py` | `UNIT` / `MOCK` | All | 0 | 0 | Windows notification listener parsing and formatting with mocked WinRT output. |
| `tests/test_os_alarms.py` | `UNIT` / `MOCK` | All | 0 | 0 | `AlarmManager`, duplicate prevention, `schtasks.exe` adapter mocking. |
| `tests/test_scheduler.py` | `INTEGRATION` (local SQLite) | All | 0 | 0 | IST time parsing, `ReminderStore` CRUD, `schedule_tool` handler. |
| `tests/test_contact_resolver.py` | `UNIT` (temp JSON fixture) | 5 | 0 | 0 | Canonical name, alias (`Annaya`), relationship (`my brother`), and ambiguous (`Rahul`) contact resolution. |
| `tests/test_super_brain.py` | `MOCK` | 8 | 0 | 0 | Mocked execution of app launch, ChatGPT prompt, WhatsApp send, alias, ambiguity, compound plan, and error recovery. |
| `tests/test_device_actions_fastpath.py` | `UNIT` | 6 | 0 | 0 | Fast-path intent classification and `ToolRouter` skip/fallthrough logic. |
| **Total (`test_all_suites.py`)** | **Mixed (`UNIT` / `MOCK` / local `INTEGRATION`)** | **9 / 9 suites** | **0** | **0** | **Total runtime: 34.07s. Zero real external service calls.** |

---

## 4. Audit of Every LLM Call in the Repository

| # | File & Function | Provider (Default / Alt) | Model Name | Data Sent in Prompt | Streamed? | Timeout & Error Handling | API Key Storage |
| :--- | :--- | :--- | :--- | :--- | :---: | :--- | :--- |
| **1** | `backend/voice_loop.py` -> `_run_turn()` | `gemini` (default) or `ollama` | `gemini-3.8-flash` (default) or `qwen2.5:7b` | System prompt (owner name, rules) + session overflow summary + up to 8 SQLite LTM memories (`"Things I know about you: ..."`) + last 5 turns + `user_message` | No | `timeout_s=60.0`, `max_retries=2` (exp backoff); returns `USER_FALLBACK_REPLY` on failure | `GEMINI_API_KEY` in `backend/.env` (git-ignored); logged only as `"set"` |
| **2** | `backend/api/routes/chat.py` -> `chat()` | `gemini` (default) or `ollama` | `gemini-3.8-flash` or `qwen2.5:7b` | Same as #1 (called only when `tool_result is None`) | No | Same as #1 (`run_in_threadpool`) | `GEMINI_API_KEY` in `backend/.env` |
| **3** | `backend/api/routes/voice.py` -> `voice_ws()` | `gemini` (default) or `ollama` | `gemini-3.8-flash` or `qwen2.5:7b` | System prompt + overflow summary + last 5 turns + `user_message` (no LTM context) | No | Same as #1; sends WS error frame on exception | `GEMINI_API_KEY` in `backend/.env` |
| **4** | `backend/memory/summariser.py` -> `ContextSummariser.summarise()` | Same `llm` singleton (`gemini` default) | `gemini-3.8-flash` or `qwen2.5:7b` | `_SUMMARISE_SYSTEM` + evicted session turns (`max_chars=2000`) | No | Catches all exceptions; falls back to raw truncated text | `GEMINI_API_KEY` in `backend/.env` |
| **5** | `backend/memory/extractor.py` -> `MemoryExtractor._llm_extract()` | Same `llm` singleton (`gemini` default) | `gemini-3.8-flash` or `qwen2.5:7b` | `_EXTRACT_SYSTEM` + user utterance (`text[:500]`) when `_GATE_RE` matches personal info | No | Catches all exceptions / bad JSON; falls back to regex `_run_fallback()` | `GEMINI_API_KEY` in `backend/.env` |
| **6** | `backend/brain/executive_brain.py` -> `_execute_plan()` | Optional `llm_callable` | N/A (fallback) | Raw utterance if called directly without `brain_tool` fallthrough | No | Returns static fallback if `llm_callable is None` | N/A |
| **7** | `core/conversation.py` -> `_call_ollama()` (Legacy unused root file) | `ollama` (HTTP POST) | `qwen2.5:7b` / `llama3.1:8b` | System prompt + legacy memory + last 6 messages + user text | No | `timeout=60`; falls back to `llama3.1:8b` | None (local HTTP) |

---

## 5. Capability Status Table (Honesty Taxonomy)

| Capability | Status Label | Evidence |
| :--- | :--- | :--- |
| **Faster-Whisper STT + Audio Preprocessing** | `VERIFIED-UNIT` | `backend/stt/whisper_stt.py`, `backend/stt/preprocess.py` |
| **TTS (XTTS-v2 Cloning + Edge-TTS Telugu)** | `VERIFIED-UNIT` | `backend/tts/manager.py` |
| **SQLite LTM & Session Memory** | `VERIFIED-INTEGRATION` | `tests/test_integration.py` (local SQLite) |
| **OS Alarms & Timers (`schtasks` + `ms-clock:`)** | `VERIFIED-MOCK` | `tests/test_os_alarms.py`, `tests/test_scheduler.py` |
| **Windows App Launcher (`Get-StartApps` + aliases)** | `VERIFIED-MOCK` | `tests/test_actions.py` |
| **Music Playback (`spotify:search:` + YouTube fallback)** | `VERIFIED-MOCK` | `tests/test_music_intent.py` |
| **Contact Resolution (`contacts.json`)** | `VERIFIED-UNIT` | `tests/test_contact_resolver.py` (5/5 unit tests; E.164 & non-auto-fuzzy rules pending Phase 2) |
| **WhatsApp Automation** | `VERIFIED-MOCK` | `tests/test_super_brain.py` uses `MagicMock`. Real `application_agent.py` uses blind `sleep` + `Enter` without DOM snapshot verification. **Not `VERIFIED-LIVE`.** |
| **ChatGPT Browser Automation** | `VERIFIED-MOCK` | `tests/test_super_brain.py` uses `MagicMock`. Hardcoded selectors in `browser_agent.py` are **UNVERIFIED** against live ChatGPT. **Not `VERIFIED-LIVE`.** |
| **Phase 1 Core Skeleton (TaskOutcome SQLite table, Redaction Filter, PermissionPolicy config, SchemaToolRegistry, StructuredIntentParser)** | `NOT IMPLEMENTED` | Scheduled for Phase 1. |

---

## 6. Baseline Latency Table

| Metric | N | p50 | p95 | Target | Met / Status |
| :--- | :---: | :---: | :---: | :---: | :--- |
| **`ToolRouter.route()` keyword dispatch** | 25 | `0.056 ms` | `0.090 ms` | `< 50 ms` | **MET** |
| **`IntentEngine.parse()` regex fast-path** | 25 | `0.038 ms` | `0.189 ms` | `< 50 ms` | **MET** |
| **Local Ollama (`qwen2.5:7b`) TTFT & total** | 0 | `not measured` | `not measured` | `0.5 - 1.5 s` (small model) | **Not measured** — local Ollama server at `127.0.0.1:11434` is currently offline (`ConnectionError: timed out`). |
| **Gemini API (`gemini-3.8-flash`) TTFT & total** | 0 | `not measured` | `not measured` | N/A | **Not measured** — skipped in Phase 0 per no-external-paid-API rule. |
| **WhatsApp End-to-End Live Send** | 0 | `not measured` | `not measured` | `3 - 6 s` | **Not measured** — live external side-effect tests are forbidden in automated runs. |

---

## 7. Ranked Risk List & Open Questions

### Ranked Risks
1. **[HIGH] Unverified Blind Keystroke in WhatsApp (`backend/computer/application_agent.py:95`)**: Pressing `Enter` after a `1.2s` sleep without checking the active chat header or outgoing message DOM snapshot can send a message to the wrong chat or fail silently. (To be replaced in Phase 4).
2. **[HIGH] Sensitive Personal Data Sent to Cloud Gemini (`backend/memory/extractor.py` & `long_term.py`)**: Because `DEFAULT_PROVIDER = "gemini"`, personal facts and relationship/contact utterances are sent to Google's Gemini API during LTM extraction and prompt grounding.
3. **[MEDIUM] PII Logged in Plaintext (`backend/computer/application_agent.py:44, 78, 85`)**: Phone numbers and message snippets are logged at `INFO`/`WARNING` without redaction. (To be fixed in Phase 1 step 3).
4. **[MEDIUM] Missing `.gitignore` Rules for Personal Data**: `*.db`, `*.sqlite3`, `data/`, and `Bujji/contacts.json` are not ignored in `.gitignore`.
5. **[MEDIUM] Synchronous Playwright in Threaded FastAPI (`backend/computer/browser_agent.py`)**: `sync_playwright` has strict thread affinity and will fail if called across different threadpool workers.

### Open Questions for You
1. **Git Baseline Commit**: Since the working tree had pre-existing changes on `master`, should we commit the current state as the baseline before creating branch `phase-1-core-skeleton`?
2. **Structured Intent Parser Default Backend (Phase 1 Step 7)**: When local Ollama is offline, should `StructuredIntentParser` default to `GeminiIntentBackend` (sending only the raw command utterance and schema, zero contact/memory data) or return `MODEL_UNAVAILABLE` unless cloud intent parsing is enabled in config?

---

## 8. Manual Live-Test Checklist
- None required for Phase 0 (read-only audit).

---

## 9. Rollback Instructions
- Phase 0 added documentation files under `docs/` only (`docs/BUJJI_CURRENT_ARCHITECTURE.md`, `docs/REUSABLE_COMPONENTS.md`, `docs/BUJJI_ROADMAP.md`, `docs/reports/phase-0-report.md`). Removing `docs/` restores the exact prior state.

---

## 10. Proposed Next Step
- Proceed to **Phase 1: Core Skeleton** on branch `phase-1-core-skeleton` once approved.
