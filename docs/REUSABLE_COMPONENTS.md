# Bujji Reusable Components Analysis (Phases 1 to 6)

> **Purpose**: Classify existing modules in `D:\AI_Bujji\Bujji_AI\backend` into:
> 1. **Reuse As-Is** (battle-tested, do not rewrite)
> 2. **Adapt / Wrap via Thin Adapter** (extend or harden for Phases 1–6)
> 3. **Risky to Touch / Out of Scope** (preserve untouched or gate behind feature flags)

---

## 1. Reuse As-Is (Do Not Rewrite)

| Component | File(s) | Why It Is Solid |
| :--- | :--- | :--- |
| **Environment & Cache Bootstrap** | `backend/env_setup.py`, `backend/paths.py` | Cleanly redirects model caches (`HF_HOME`, `TORCH_HOME`, Whisper, Coqui TTS) to `D:\AI_Bujji\Bujji_AI\Bujji` and resolves DB paths. |
| **Audio Capture & Preprocessing** | `backend/stt/recorder.py`, `backend/stt/preprocess.py` | Rolling 300 ms pre-roll/post-roll buffers, 80 Hz high-pass Butterworth filter, and RMS normalization work reliably for quiet and fast speech. |
| **Faster-Whisper STT Engine** | `backend/stt/whisper_stt.py`, `backend/stt/transcriber.py` | Int8 CPU inference (`small`), strict `{"en", "te"}` allowlist (blocks Hindi), VAD filtering, and hallucination rejection. |
| **TTS Engine & Mother's Voice Cloning** | `backend/tts/manager.py`, `backend/tts/adapters/xtts_adapter.py`, `backend/tts/adapters/edge_tts_adapter.py` | Lazy-loaded XTTS-v2 voice cloning for English + Edge Neural TTS for Telugu. |
| **Windows App Discovery & Launcher** | `backend/actions/app_launcher.py`, `backend/actions/device_index.py` | 45+ static app aliases + cached `Get-StartApps` PowerShell discovery + Start Menu `.lnk` fallback, using `os.startfile` and `subprocess.Popen(..., shell=False)`. |
| **OS Alarms, Timers & Scheduler** | `backend/memory/reminders.py`, `backend/actions/alarm_manager.py`, `backend/actions/timer_manager.py`, `backend/actions/os_alarm.py`, `backend/platform_adapters/task_scheduler.py`, `backend/alarm_handler.py` | Full IST timezone handling, SQLite persistence, Windows Task Scheduler (`schtasks.exe`) registration, and `ms-clock:` launch. |
| **System & Math Tools** | `backend/tools/system_tools.py`, `backend/tools/math_tools.py` | Deterministic `datetime`, `battery`, `system_info`, `clipboard`, `volume`, and AST-safe `calculator` (`_safe_eval`). |
| **Session Memory & Summariser** | `backend/memory/session.py`, `backend/memory/summariser.py` | In-memory sliding window (`max_exchanges=5`) and overflow compression. |

---

## 2. Needs Thin Adapter or Hardening (Phases 1 to 6)

| Component | Current File(s) | What Needs Adapting / Hardening | Target Phase |
| :--- | :--- | :--- | :--- |
| **Task State & Outcome Store** | `backend/brain/task_state.py`, `backend/memory/long_term.py` | Add `user_correction: Optional[str] = None` and `verification_result` to `TaskState`. Add an append-only `task_outcomes` table to `data/bujji_memory.db` (without altering existing tables and without storing message bodies or raw phone numbers). | **Phase 1** |
| **Structured Errors** | `backend/brain/task_state.py` (`ErrorCode`) | Expand `ErrorCode` with `VERIFICATION_INCONCLUSIVE`, `LOGIN_REQUIRED`, `CHALLENGE_DETECTED`. Add a typed `BujjiError(code, message, recoverable, details)` class and `to_structured_error(exc)` converter. | **Phase 1** |
| **Task-ID Logging & PII Redaction** | `backend/voice_loop.py` (logging setup) | Add a `TaskLogFilter` / contextvar that injects `task_id` into every log line and masks phone numbers (all but last 2 digits), API keys, tokens, cookies, and passwords. Exclude message bodies at `INFO`. | **Phase 1** |
| **Permission Policy** | `backend/brain/task_state.py` (`RiskLevel`) | Externalize action-to-tier mapping into a config file (`config/permissions.json` or YAML) with `PermissionPolicy.check(action, context) -> ALLOW | CONFIRM | DENY` (unknown -> `DENY`, `HIGH_IMPACT` never `ALLOW`). | **Phase 1** |
| **Schema-Validated Tool Registry** | `backend/tools/registry.py`, `backend/actions/action_router.py` | Wrap existing Windows actions (`open_application`, `set_timer`, `set_alarm`, `open_url`, `search_web`, `take_screenshot`) in a schema-validated registry (`pydantic` argument schema + `RiskLevel` + permission check before handler execution) while keeping `ToolRouter` backward-compatible. | **Phase 1** |
| **Fast-Path Router & Structured Intent Output** | `backend/brain/intent_engine.py`, `backend/intent/parser.py` | Unify deterministic fast-path matching (<50 ms, including romanized Telugu phrasings) returning `NO_MATCH` on miss, plus a provider-agnostic `StructuredIntentParser` (Ollama or Gemini JSON-constrained, sending only the raw utterance, never contacts/memory/files). | **Phase 1** |
| **Contact Resolver** | `backend/contacts/contact_resolver.py`, `backend/contacts/models.py` | Move contact storage to SQLite/local git-ignored data path with E.164 validation, Telugu/romanized alias normalization, strict rule that fuzzy matches **never** auto-resolve, and masked phone numbers (`******10`) in logs/disambiguation prompts. | **Phase 2** |
| **Browser & Computer Agent** | `backend/computer/browser_agent.py`, `backend/computer/windows_agent.py` | Use real Chrome (`channel="chrome"`) with a dedicated profile outside the repo or CDP `127.0.0.1` attach, `UntrustedText` wrapper + guard on `read_page`, centralized selector registry with `UNVERIFIED` flags, `run_project_command` allowlist, and `propose_diff`/`apply_diff`. | **Phase 3** |
| **Real Workflows (WhatsApp, ChatGPT, Search)** | `backend/computer/application_agent.py`, `backend/computer/browser_agent.py` | Replace blind `time.sleep` + `Enter` with DOM snapshot verification (`web.whatsapp.com/send`), login/QR/challenge detection (`LOGIN_REQUIRED`, `CHALLENGE_DETECTED`), idempotency keys, and submit-only-if-requested semantics for ChatGPT. | **Phase 4** |
| **Compound Planner** | `backend/brain/planner.py` | Add pydantic `Plan` schema validation against the allowlisted tool registry, untrusted-data flow guard between steps, bounded retries for safe steps only, and explicit partial-failure reporting. | **Phase 5** |
| **Model Router** | `backend/brain/model_router.py`, `backend/llm/config.py` | Move model capabilities/VRAM/latency metadata to config, query local Ollama `/api/tags` with caching, and enforce local-only privacy defaults unless cloud (`gemini`) is explicitly enabled for a task type. | **Phase 6** |

---

## 3. Risky to Touch / Out of Scope Until Approved

1. **Existing SQLite Tables (`conversations`, `memories`, `reminders` in `backend/memory/long_term.py`)**
   - **Risk**: High. Existing tests (`test_integration.py`, `test_scheduler.py`, `test_os_alarms.py`) depend on the exact schema and migration list. Only add a new `task_outcomes` table; never alter existing tables.
2. **Legacy Root Folders (`memory_LEGACY_DO_NOT_USE/`, root `core/`, root `api/`, root `database/`)**
   - **Risk**: Medium. The active application runs from `backend/`. Root-level legacy modules should not be imported by `backend/`.
3. **Out-of-Scope Prototype Modules (`backend/memory/knowledge_graph.py`, `backend/learning/learning_engine.py`, `backend/computer/vision_fallback.py`)**
   - Per Master Prompt ("OUT OF SCOPE UNTIL I SAY OTHERWISE"), do not expand or wire automatic alias learning, knowledge graphs, or vision fallbacks during Phases 1–6.
