# Phase 1 Architecture Mapping & Reconciliation Document

> **Document Status**: Complete & Verified  
> **Target Branch**: `phase-1-impl`  
> **Python Interpreter**: `backend/venv/Scripts/python.exe` (Python 3.11.5, pytest 9.1.1)

---

## 1. Live Runtime Entry Point & Import Chain

The live conversational voice runtime begins at `backend/voice_loop.py` (invoked via `python main.py` or directly). Below is the complete import chain tracing user speech input to tool execution and LLM response.

```
[Audio Input] Whisper STT (backend/stt/whisper_engine.py)
      │
      ▼
[Spoken Utterance Text]
      │
      ▼
backend/voice_loop.py (VoiceLoop.process_turn)
      │
      ├──> [Step 1: Check Feature Flag: bujji_core_enabled]
      │     │
      │     ├──> IF FALSE (Default Pipeline):
      │     │     │
      │     │     ├──> tools.registry.tool_router.route(text)
      │     │     │     ├──> Pass 1: Keyword regex match (tools/registry.py)
      │     │     │     │     ├── tools/system_tools.py (datetime, battery, system_info, clipboard, volume)
      │     │     │     │     ├── tools/math_tools.py (calculator)
      │     │     │     │     ├── tools/schedule_tool.py (scheduler/alarms)
      │     │     │     │     └── tools/action_tool.py -> actions/action_router.py -> actions/app_launcher.py
      │     │     │     └── Pass 2: Fallthrough (None) -> Conversational LLM
      │     │     │
      │     │     └──> Memory Context Injection:
      │     │           ├── session.get_history()
      │     │           └── ltm.load_context(text) (LongTermMemory)
      │     │
      │     └──> IF TRUE (Phase 1 Structured Core Attached):
      │           │
      │           ├──> [1. Deterministic Fast Path]:
      │           │     backend/intent/parser.py (FastPathParser.parse)
      │           │     ├── English & Romanised Telugu exact/regex patterns
      │           │     └── If matched (confidence=1.0, is_fast_path=True):
      │           │           └──> backend/tools/registry.py (StructuredToolRegistry.execute)
      │           │                 ├── 1. Validate tool exists (else ToolNotFoundError)
      │           │                 ├── 2. Validate arguments via Pydantic args_schema (else InvalidArgumentsError)
      │           │                 ├── 3. Evaluate PermissionPolicy against config/permissions.json (else SecurityViolationError)
      │           │                 └── 4. Dispatch to tool handler adapter
      │           │
      │           ├──> [2. Structured Intent Parser (if Fast Path returns NO_MATCH)]:
      │           │     backend/intent/structured_parser.py (StructuredIntentParser.parse)
      │           │     ├── Primary: Local Ollama (qwen2.5:7b) with Pydantic JSON validation + retry-once
      │           │     ├── Fallback: Google Gemini ONLY if cloud_intent_parsing=True
      │           │     └── If Ollama offline and cloud_intent_parsing=False:
      │           │           └──> Graceful fallback, never crashes
      │           │
      │           └──> [3. Fallthrough]:
      │                 Falls through to conversational LLM if no tool matches.
      │
      ▼
[Spoken Audio Output] TTS Engine (backend/tts/tts_manager.py)
```

---

## 2. Task State Single Source of Truth Decision (Step A)

### Context & Problem
Commit `ec87f21` introduced `backend/core/task_state.py` while the pre-existing system already utilized `backend/brain/task_state.py`. This created duplicate `TaskState`, `TaskStatus`, and `TaskStep` classes with divergent fields and methods:
- `backend/brain/task_state.py` was used by 10 modules including `executive_brain.py`, `planner.py`, `intent_engine.py`, `critic.py`, and `test_super_brain.py`.
- `backend/core/task_state.py` was introduced for Phase 1 privacy masking (`sanitize_for_storage`) and SQLite outcome logging (`TaskOutcomeStore`).

### Decision & Reconciliation
1. **Single Source of Truth Declared**: `backend/brain/task_state.py` is the single source of truth for all task lifecycle types, data models, privacy masking, and SQLite storage.
2. **Backwards-Compatible Adapter**: `backend/core/task_state.py` was converted to a clean re-export adapter that imports and exposes all symbols directly from `brain.task_state`.
3. **Unified Schema**:
   - `TaskStatus` includes both legacy cognitive states (`PLANNING`, `ROUTED`, `EXECUTING`, `COMPLETED`, `WAITING_CONFIRMATION`) and core states (`RUNNING`, `SUCCEEDED`, `AWAITING_CONFIRMATION`).
   - `TaskStep` supports both positional/keyword naming conventions (`step_name`, `action`, `details` alongside `step_id`, `description`, `tool_or_action`, `parameters`) and includes the `.complete()` method.
   - `TaskState` supports `raw_utterance`, `task_id`, `status`, `intent`, `steps`, `errors`, `metadata`, `verification_result`, `user_correction`, `.add_step()`, `.record_error()`, and `.transition_to()`.
   - `sanitize_for_storage` and `TaskOutcomeStore` (with `record_outcome` and `get_outcome`) are unified in `brain.task_state`.
4. **Verification Evidence**:
   - `test_super_brain.py`: **8 / 8 passed** (100% unchanged).
   - `test_phase1_skeleton.py`: **16 / 16 passed** (100% unchanged).

---

## 3. Tool Registry Architecture (Step C.2)

The structured tool registry (`backend/tools/registry.py`) provides:
1. **Tool Contract**: Each tool defines `name`, `description`, `args_schema` (a Pydantic `BaseModel`), `handler` (callable), `required_permission`, and `risk_level`.
2. **Order of Execution Invariants**:
   - **Step a (Existence)**: If the requested tool name is not in the registry, reject immediately with `ToolNotFoundError`.
   - **Step b (Argument Schema)**: Arguments are parsed and validated against the tool's Pydantic `args_schema`. Malformed or missing arguments raise `InvalidArgumentsError`.
   - **Step c (Permission Policy)**: The tool's permission key is checked against `PermissionPolicy` (loaded from `config/permissions.json`). If denied, raises `SecurityViolationError`.
   - **Step d (Handler Dispatch)**: Validated arguments are unpacked and dispatched to the underlying tool handler.
3. **Adapters Wired**:
   - `datetime`: `DateTimeArgs` -> `tools.system_tools.datetime_tool`
   - `battery`: `BatteryArgs` -> `tools.system_tools.battery_tool`
   - `calculator`: `CalculatorArgs` -> `tools.math_tools.calculator_tool`
   - `clipboard`: `ClipboardArgs` -> `tools.system_tools.clipboard_tool`
   - `volume`: `VolumeArgs` -> `tools.system_tools.volume_tool`
   - `app_launcher`: `AppLaunchArgs` -> `actions.app_launcher.launch_app`

---

## 4. Deterministic Fast Path Architecture (Step C.3)

Implemented in `backend/intent/parser.py` via `FastPathParser`:
- High-frequency domain controls bypass all LLM inference with zero latency and 1.0 confidence:
  - **Volume**: up, down, mute, unmute, set level (`volume up`, `sound penchu`, `sound thagginchu`, `sound aapeyi`, `set volume to 60`)
  - **Brightness**: up, down, set level (`brightness up`, `brightness penchu`, `velugu thagginchu`)
  - **Time**: `what time is it`, `ippudu time entha`, `samayam entha`
  - **Date**: `today's date`, `eroju date enti`, `what day is it today`
  - **Battery**: `battery status`, `battery entha undi`, `how much battery is left`
  - **Stop/Cancel**: `stop`, `cancel`, `aapu`, `vaddu`, `oddu`
  - **Apps**: WhatsApp, Spotify, YouTube, Chrome, Notepad, Calculator, Camera (`open notepad`, `whatsapp open cheyyi`, `camera open cheyyi`)
- **No-Match Invariant**: Unsupported phrasing, ambiguity, or knowledge questions return `IntentResult(intent="NO_MATCH", confidence=0.0, is_fast_path=False)`. It **never guesses**.

---

## 5. Structured Intent Parser (Step C.4)

Implemented in `backend/intent/structured_parser.py`:
- **Local Primary**: Ollama running `qwen2.5:7b` (or configured model).
- **Pydantic Validation**: Responses are validated against `StructuredIntentSchema`. If malformed JSON or schema mismatch occurs, retries once before failing safe.
- **Cloud Fallback Gate**: Gemini is called **only** when `cloud_intent_parsing=True` in config/environment.
- **Zero Privacy Leakage**: Prompts sent to Ollama/Gemini contain strictly the system prompt, tool schemas, and raw utterance. Contacts, phone numbers, and long-term memory context are excluded.

---

## 6. Confirmation Contract (Step C.5)

Implemented in `backend/security/confirmation.py`:
- `ConfirmationRequest` and `ConfirmationResult` models.
- **Configurable Phrases**: Loaded from `config/confirmation_phrases.json` (English and Telugu affirmative/negative tokens).
- **Voice Confirmation with Fail-Safe Timeout**: When a voice prompt times out, the result defaults strictly to `confirmed=False, response_type="timeout"`. Timeout always means NO.
- **Keyboard Fallback**: Stdin fallback supporting `y/n` or Enter/Esc evaluation.

---

## 7. AgentInterface Contract (Step C.6)

Implemented in `backend/core/agent_interface.py`:
- `AgentInterface` ABC defining:
  - `name: str`, `description: str`
  - `can_handle(intent) -> bool`
  - `execute(task_state, context) -> TaskResult`
  - `verify(task_state, result) -> bool`
- `EchoTestAgent` provided to demonstrate and verify interface compliance.

---

## 8. Feature Flags & Fail-Closed Secrets (Step C.7 & C.8)

- Configured in `config/settings.py`:
  - `bujji_core_enabled`: default `False`.
  - `cloud_intent_parsing`: default `False`.
- Secrets validation in `backend/security/permissions.py`:
  - `validate_startup_secrets()` evaluates secrets conditionally based on active flags.
  - If `cloud_intent_parsing` is `False`, missing `GEMINI_API_KEY` does **not** prevent startup.
  - If `cloud_intent_parsing` is `True`, missing `GEMINI_API_KEY` raises `SecurityViolationError` (fail-closed).
