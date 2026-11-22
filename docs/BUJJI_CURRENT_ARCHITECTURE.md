# Bujji Current Architecture Audit (Phase 0 Baseline)

> [!IMPORTANT]
> **Historical: audit of 2026-10-08**
> Please refer to [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) as the current architecture document. Baseline test suites verified: 9 suites passing.

> **Scope**: Read-only baseline audit of the real Bujji repository (`D:\AI_Bujji\Bujji_AI`).
> **Hardware / OS**: Windows Desktop (`win32`), Python 3.11.5 (`backend/venv`), 16 GB RAM target budget.

---

## 1. Entry Points & Startup Sequence

Bujji has three primary entry points inside `backend/`:

1. **CLI Unified Launcher (`backend/run.py`)**
   - Imports `backend/env_setup.py` first to redirect HuggingFace (`HF_HOME`), Torch (`TORCH_HOME`), Whisper, and Coqui TTS caches into `D:\AI_Bujji\Bujji_AI\Bujji\` and configure `sys.path`.
   - Parses CLI flags (`--push-to-talk`, `--api-only`, `--full`, `--model`, `--trigger`, `--hotkey`, `--diagnose-voice`).
   - Default mode runs `voice_loop.run_voice_loop()`.
   - `--api-only` launches `uvicorn` serving `api.main:app` on `127.0.0.1:8000`.
   - `--full` starts FastAPI in a daemon thread and runs the voice loop on the main thread.

2. **Always-Listening / Push-to-Talk Voice Loop (`backend/voice_loop.py`)**
   - `run_phase3_loop()` (or `run_push_to_talk_loop()`):
     1. Loads `WhisperSTT(model_size="small", device="cpu", compute_type="int8")` (~500 MB RAM).
     2. Initializes the active LLM via `llm.factory.create_llm()`.
     3. Initializes `TTSManager` (`tts/manager.py`) with `XTTSEngine` (English voice cloning, lazy-loaded on first speech) and `EdgeTTSEngine` (Telugu neural TTS).
     4. Starts `WakeWordDetector(hotkey="ctrl+b")` and `SilenceBasedRecorder(sample_rate=16000)`.
     5. Initializes `SessionMemory`, `ContextSummariser(llm)`, and `LongTermMemory(user_id, session_id, llm=llm)` backed by `data/bujji_memory.db`.
     6. Initializes `ReminderStore` and starts `ReminderScheduler` background polling thread (5s interval).
     7. Registers `scheduler` (priority 20) and `action_engine` (priority 25) onto `tool_router` alongside `super_brain` (priority 30) and system tools.

3. **FastAPI Backend (`backend/api/main.py` & `backend/api/dependencies.py`)**
   - Lifespan context manager calls `dependencies.init_services()` once at startup.
   - Exposes REST and WebSocket endpoints:
     - `POST /api/chat` (`backend/api/routes/chat.py`)
     - `WS /ws/voice/{session_id}` (`backend/api/routes/voice.py`)
     - `GET/DELETE /api/memories`, `/api/reminders` (`backend/api/routes/memory.py`)

4. **OS Alarm Callback (`backend/alarm_handler.py`)**
   - Standalone script invoked by Windows Task Scheduler (`schtasks.exe`) with `--alarm-id <int> --db <path>`. Plays hardware beeps (`winsound.Beep`), shows a Windows toast notification (`winotify` / PowerShell WinRT), opens `ms-clock:`, and marks the alarm inactive in SQLite.

---

## 2. Voice Pipeline (Capture -> Preprocess -> STT -> Transcript)

1. **Audio Capture (`backend/stt/recorder.py`)**
   - `PushToTalkRecorder` and `SilenceBasedRecorder` capture 16 kHz mono `float32` audio via `sounddevice.InputStream`.
   - Includes a configurable rolling pre-roll buffer (300 ms) and post-release tail buffer (300 ms) to prevent clipping fast or quiet speech.
2. **Audio Preprocessing (`backend/stt/preprocess.py`)**
   - `preprocess_audio()` converts to mono 16 kHz `float32`, applies a 4th-order Butterworth 80 Hz high-pass filter (`scipy.signal.butter` + `sosfilt`), and performs RMS/peak normalization with silence guards.
   - Optional debug WAV dumping to `backend/debug_audio/` when enabled.
3. **Speech-to-Text (`backend/stt/whisper_stt.py` & `backend/stt/transcriber.py`)**
   - Uses `faster_whisper.WhisperModel("small", device="cpu", compute_type="int8")`.
   - Enforces `ALLOWED_LANGUAGES = frozenset({"en", "te"})` with `LANGUAGE_FALLBACK = "en"`. Any non-English/non-Telugu detection (e.g., Hindi `"hi"`) is remapped to `"en"` or re-transcribed.
   - Filters out Whisper hallucinations, low-confidence segments (`confidence_threshold=0.25`), and empty VAD frames.
4. **Fuzzy Command Resolver (`backend/stt/resolver.py`)**
   - Post-processes short command transcripts to correct common phonetic misrecognitions for known app/contact names or flag ambiguous phonetic matches with a confirmation question.

---

## 3. LLM Layer (Providers, Prompts, Data Sent, API Keys, Language Policy)

### 3.1 Provider Configuration & Factory
- **Files**: `backend/llm/config.py`, `backend/llm/factory.py`, `backend/llm/gemini.py`, `backend/llm/ollama_llm.py`, `backend/llm/experiential.py`, `backend/llm/prompts.py`.
- **Active Default Provider**: **Gemini API (`GeminiLLM`)** is the primary default in `backend/llm/config.py` (`DEFAULT_PROVIDER = "gemini"`, `DEFAULT_MODEL = "gemini-3.8-flash"`), selected via `LLM_PROVIDER` in `backend/.env`.
- **Local Provider**: **Ollama (`OllamaLLM`)** is used when `LLM_PROVIDER=ollama` (`OLLAMA_MODEL`, default `qwen2.5:7b` at `http://localhost:11434`, `num_ctx=2048`, `num_thread=4`).
- **Legacy Fallback**: `ExperientialLLM` (`backend/llm/experiential.py`) is retained for rollback only.

### 3.2 Every LLM Call Site in the Repository

| # | Call Site (File & Function) | Provider & Model | What the Prompt Contains | Streamed? | Timeout & Error Handling |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **1** | `backend/voice_loop.py` -> `_run_turn()` calling `llm.generate()` | Configured provider (`gemini` / `gemini-3.8-flash` by default, or `ollama` / `qwen2.5:7b`) | System prompt (owner name `[Operator]`, memory/language rules) + `extra_context` (session overflow summary + up to 8 SQLite LTM memories `"Things I know about you: ..."`) + `history` (last 5 user/assistant exchanges) + current `user_message` + language directive | **No** (synchronous full response) | `GeminiLLM`: `timeout_s=60.0`, `max_retries=2` with exponential backoff (`0.5 * 2^attempt`), returns `USER_FALLBACK_REPLY` on failure. `OllamaLLM`: catches `ResponseError`/`ConnectionError`, returns graceful error string. |
| **2** | `backend/api/routes/chat.py` -> `chat()` calling `llm.generate()` | Configured provider (`gemini` default or `ollama`) | Same as #1: system prompt + overflow summary + SQLite LTM memories + live session history + `user_message` (only called when `tool_result is None`) | **No** | Same as #1, executed inside `fastapi.concurrency.run_in_threadpool`. |
| **3** | `backend/api/routes/voice.py` -> `voice_ws()` calling `llm.generate()` | Configured provider (`gemini` default or `ollama`) | System prompt + session overflow summary + live session history + `user_message` (Note: `voice.py` does not currently inject `ltm.load_context()`) | **No** | Same as #1; catches exceptions and sends WebSocket error frame. |
| **4** | `backend/memory/summariser.py` -> `ContextSummariser.summarise()` calling `self._llm.generate()` | Same `llm` singleton (`gemini` default or `ollama`) | Dedicated `_SUMMARISE_SYSTEM` prompt + evicted conversation turns (`User: ... Bujji: ...`, truncated to `max_chars=2000`). No LTM or live history. | **No** | Catches all exceptions; falls back to raw truncated text (`truncated[:300]`). |
| **5** | `backend/memory/extractor.py` -> `MemoryExtractor._llm_extract()` calling `self._llm.generate()` | Same `llm` singleton (`gemini` default or `ollama`), gated by `_GATE_RE` | Dedicated `_EXTRACT_SYSTEM` JSON extraction prompt + user utterance (`text[:500]`). Triggered only when regex gate `_GATE_RE` matches personal-info patterns. | **No** | Catches all exceptions or invalid JSON; falls back to deterministic regex rules (`_run_fallback()`). |
| **6** | `backend/brain/executive_brain.py` -> `ExecutiveBrain._execute_plan()` (`llm.generate` fallback step) | Optional `llm_callable` if passed, else returns static fallback string | Raw user utterance when `TaskType.KNOWLEDGE_QUERY` is executed directly inside `ExecutiveBrain` (in practice `brain_tool_handler` returns `None` on `KNOWLEDGE_QUERY` so `voice_loop`/`chat.py` calls #1/#2). | **No** | Returns fallback string if `llm_callable` is `None`. |
| **7** | `core/conversation.py` -> `ConversationEngine._call_ollama()` (Legacy root module) | Direct HTTP `requests.post` to `OLLAMA_HOST/api/chat` (`qwen2.5:7b` / `llama3.1:8b`) | Legacy system prompt + memory context + last 6 history messages + user text | **No** (`stream: False`) | `timeout=60`; falls back to `OLLAMA_FALLBACK_MODEL`. Not imported by `backend/run.py`. |

### 3.3 API Key Storage & Secret Hygiene
- **`GEMINI_API_KEY`**: Loaded via `python-dotenv` from `backend/.env` (or environment variables) in `backend/llm/config.py` (line 110) and `backend/llm/gemini.py` (line 58).
- **Logging of Key**: `GeminiLLM.__init__` logs only `"set"` or `"external-client"` (`key=%s`), never the key value.
- **Git Status of `.env`**: `.gitignore` contains `.env` and `.env*`, so `backend/.env` is not tracked by git.
- **Hardcoded Credentials Found in Tracked Files**: `config/settings.py` (lines 47-53) and `backend/.env.example` (lines 18-22) contain hardcoded local PostgreSQL connection strings (`DATABASE_URL`, `DATABASE_URL_SYNC`) and default JWT/Admin secrets (`JWT_SECRET_KEY`, `ADMIN_SECRET_KEY`).

### 3.4 Language Policy Enforcement
- Enforced at two layers:
  1. **STT Layer (`backend/stt/whisper_stt.py`)**: Restricts language codes to `{"en", "te"}`; remaps Hindi (`"hi"`) or any other language to `"en"`.
  2. **Prompt Layer (`backend/llm/prompts.py`)**: Appends `LANGUAGE THIS TURN: Reply in English ONLY...` or `Reply in Telugu ONLY (తెలుగులో సమాధానమివ్వండి)...` on every turn and explicitly forbids Hindi and Devanagari script.

---

## 4. Tool & Action Router (`backend/tools/`)

- **Registry (`backend/tools/registry.py`)**: `ToolRouter` stores `Tool(name, description, keywords, handler, priority)` sorted by descending `priority`.
- **Dispatch Mechanism**: Deterministic regex keyword matching (`ToolRouter.route(user_text)`). It does **not** use LLM function-calling.
- **Fallthrough**: If a handler returns `None` or a `[<tool_name>]:` skip string, `ToolRouter.route()` continues to lower-priority tools; if none match, it returns `None` and the caller invokes `llm.generate()`.
- **Registered Tools (by priority)**:
  1. `super_brain` (priority 30, `backend/tools/brain_tool.py`)
  2. `action_engine` (priority 25, `backend/tools/os_assistant.py` -> `backend/tools/action_tool.py`)
  3. `scheduler` (priority 20, `backend/tools/schedule_tool.py`)
  4. `datetime` (priority 10, `backend/tools/system_tools.py`)
  5. `battery` (priority 10, `backend/tools/system_tools.py`)
  6. `calculator` (priority 9, `backend/tools/math_tools.py` — safe AST evaluator `_safe_eval`)
  7. `system_info` (priority 8, `backend/tools/system_tools.py`)
  8. `weather` (priority 8, `backend/tools/system_tools.py` — `wttr.in` HTTP request)
  9. `clipboard` (priority 7, `backend/tools/system_tools.py`)
  10. `volume` (priority 7, `backend/tools/system_tools.py` — `pycaw` / Windows audio)

---

## 5. Windows Action Engine (`backend/actions/` & `backend/intent/`)

- **Intent Parser (`backend/intent/parser.py`)**: Rule-based regex parser producing `ActionIntent(intent=ActionType, target, duration_seconds, alarm_time, extra)`.
- **Action Router (`backend/actions/action_router.py`)**: Dispatches `ActionIntent` to:
  - `app_launcher.py`: Resolves apps via `_KNOWN_APPS` static dict (45+ apps/protocols), PowerShell `Get-StartApps` cache (`device_index.py`), Start Menu `.lnk` scan, or `shutil.which`. Launches via `os.startfile()` or `subprocess.Popen([exe], shell=False)`.
  - `browser_launcher.py`: Opens URLs via `webbrowser.open()` or explicit browser exe.
  - `camera_launcher.py`: `os.startfile("microsoft.windows.camera:")`.
  - `music_player.py`: Launches `spotify:search:<query>` + simulated Enter/Play key nudge (`_nudge_play`), or falls back to YouTube Music web search.
  - `notifications.py`: Reads Windows notifications via PowerShell WinRT `UserNotificationListener` API.
  - `telephony.py` & `calls/manager.py`: Controls incoming calls via Windows Phone Link / `ms-phone:`.
  - `system_actions.py`: Lock screen (`LockWorkStation`), screenshot (`PIL.ImageGrab`), volume/mute, web search.

---

## 6. Memory Architecture (`backend/memory/`)

- **Session Memory (`backend/memory/session.py`)**: In-memory ring buffer of the last `max_exchanges=5` turns plus an overflow list compressed by `ContextSummariser`.
- **Long-Term Memory (`backend/memory/long_term.py`)**:
  - SQLite database at `data/bujji_memory.db` with tables: `conversations`, `memories`, `reminders`, `_schema_log`.
  - Optional vector store via ChromaDB at `data/chroma` (falls back to SQLite keyword search if unavailable).
  - Automatic schema migration engine (`_migrate`).
  - **What is sent to Gemini**: On every non-tool turn, `ltm.load_context(user_text)` retrieves up to 8 matching rows from `memories` (including categories `identity`, `relationships`, `contacts`, `preferences`, `facts`) and injects them into the Gemini system prompt. Furthermore, `save_turn()` runs `MemoryExtractor.extract()`, which sends any user utterance matching `_GATE_RE` (including relationships and phone/email statements) to Gemini for JSON extraction.
- **Prototype Modules (`backend/memory/working_memory.py`, `knowledge_graph.py`, `preferences.py`)**: Recently added JSON/in-memory stores used by `brain/executive_brain.py`.

---

## 7. Scheduler, Alarms, and Timers

- **Persistence (`backend/memory/reminders.py`)**: Stored in the `reminders` table inside `data/bujji_memory.db` (UTC ISO-8601 timestamps, `event_type` in `alarm|timer|reminder`, `native_task_id`).
- **In-Process Polling**: `ReminderScheduler` polls SQLite every 5 seconds on a daemon thread and fires `_speak_reminder` via TTS.
- **OS-Level Task Scheduler (`backend/actions/os_alarm.py` & `backend/platform_adapters/task_scheduler.py`)**: Registers Windows Task Scheduler tasks (`Bujji_Alarm_<id>`) via `schtasks.exe /Create` to run `backend/alarm_handler.py` at the scheduled local time, and opens `ms-clock:alarm` or `ms-clock:timer`.

---

## 8. Concurrency Model

- **Voice Loop**: Single main loop thread blocking on hotkey/wake-word -> recording -> synchronous STT -> synchronous tool/LLM -> synchronous TTS -> `sounddevice` playback.
- **Background Threads**:
  - `ReminderScheduler`: Daemon thread polling SQLite every 5s.
  - `WakeWordDetector`: `pynput` keyboard listener thread.
  - `music_player._nudge_play`: Daemon thread sleeping 1.8s before sending media keys.
- **FastAPI**: Asyncio event loop (`uvicorn`), offloading blocking STT, ToolRouter, LTM, LLM, and TTS calls via `run_in_threadpool`.
- **Playwright (`backend/computer/browser_agent.py`)**: Uses `playwright.sync_api.sync_playwright()`. Running `sync_playwright` inside FastAPI's asyncio loop or across multiple threads from the threadpool can raise thread-affinity / event-loop errors if not isolated to a dedicated worker or async Playwright API.

---

## 9. Existing Contacts, WhatsApp, and Browser Automation

- **Contacts (`backend/contacts/contact_resolver.py`)**: JSON-backed store (`data/contacts.json`) seeded with 4 default contacts containing placeholder numbers (`+919876543210`..`13`). Supports exact name/alias/relationship match, substring fuzzy match (currently auto-resolves if single fuzzy match!), and ambiguity return.
- **WhatsApp (`backend/computer/application_agent.py`)**: Launches `whatsapp://send?phone=<digits>&text=<encoded>` (or `web.whatsapp.com` fallback), sleeps `1.2s`, focuses `"WhatsApp"` window, and presses `Enter` blindly without DOM/UI snapshot verification.
- **Browser / ChatGPT (`backend/computer/browser_agent.py`)**: Uses `sync_playwright` with a persistent Chromium profile at `data/browser_profile`. Contains hardcoded CSS selectors (`#prompt-textarea`, `button[data-testid='send-button']`, `[data-message-author-role='assistant']`) written in code without live verification flags or login/challenge detection.

---

## 10. Security Findings

1. **Unverified Blind Send in WhatsApp (`backend/computer/application_agent.py:95`)**: Presses `Enter` after a fixed `1.2s` sleep without verifying which window/chat has focus or whether the message already sent.
2. **Fuzzy Contact Auto-Resolution (`backend/contacts/contact_resolver.py:159-162`)**: Single substring/fuzzy matches currently auto-resolve instead of requiring user confirmation.
3. **Sensitive Data Sent to Cloud LLM (`backend/memory/long_term.py` & `extractor.py`)**: When `LLM_PROVIDER=gemini` (the default), personal utterances matching `_GATE_RE` (including `"my phone number is..."`, relationships) are sent to Google's Gemini API for extraction and re-injected into prompts via `load_context()`.
4. **PII & Message Bodies in Logs (`backend/computer/application_agent.py:44, 78, 85`)**: Logs unmasked phone numbers (`digits_phone`) and the first 40 characters / URL-encoded body of WhatsApp messages at `INFO`/`WARNING` levels.
5. **PowerShell String Interpolation (`backend/alarm_handler.py:21-34`)**: Interpolates alarm title and message into a PowerShell command string using `%` formatting (mitigated only because `alarm_handler.py` reads from local SQLite, not raw LLM output).
6. **Hardcoded Local Secrets (`config/settings.py:47-53`)**: Contains plaintext local PostgreSQL password and default JWT secret key in tracked source code.
7. **Missing `.gitignore` Entries**: `*.db`, `*.sqlite3` are commented out in `.gitignore`; `data/`, `Bujji/contacts.json`, and `data/browser_profile/` are not ignored.
8. **No Permission Gate / Feature Flag on `super_brain`**: `super_brain` is registered at priority 30 in `tools/__init__.py` without a global kill-switch feature flag or `PermissionPolicy` confirmation gate for `MODERATE` actions (like sending WhatsApp messages).

---

## 11. Logging & Error Handling

- Standard Python `logging` writes to `stdout` and `Bujji/logs/bujji.log`.
- **Missing**:
  - No correlation `task_id` injected into log records.
  - No PII redaction filter (phone numbers, API keys, tokens, cookies, message bodies can appear in logs).
  - `brain/task_state.py` defines an `ErrorCode` enum, but errors are not wrapped in a typed `BujjiError(code, message, recoverable, details)` class with a universal exception converter.

---

## 12. Dependencies & Environment Assumptions

- **Python**: 3.11.5 in `backend/venv`.
- **Key Packages (`backend/requirements.txt` + installed)**: `faster-whisper==1.1.0`, `ollama==0.4.7`, `google-genai` (installed in venv), `TTS==0.22.0`, `edge-tts>=6.1.9`, `playwright==1.63.0`, `fastapi==0.115.6`, `pydantic==2.10.4`, `chromadb==0.6.3`, `sounddevice==0.5.1`, `pynput==1.7.7`, `pycaw==20240210`, `winotify`.
- **Environment**: Assumes Windows 10/11 desktop (`ctypes.windll.user32`, `winsound`, `os.startfile`, `schtasks.exe`, PowerShell WinRT).
