# Bujji Personal AI Assistant: Architecture & System Design

---

## 1. Overview and Design Principles

Bujji is a voice-operated, local-first personal AI assistant for Windows desktops. It bridges spoken language to verified OS actions, browser workflows, messaging dispatches, and coding workflows. The architecture adheres to seven principles:

1. **Local-First Runtime**: Audio ingestion, DSP, STT, deterministic routing, and memory execute locally without cloud dependencies.
2. **Deterministic Fast Paths**: Common actions (app launch, media, alarms, timers, volume) bypass LLMs via sub-millisecond regex matching (p50 = 0.038 ms).
3. **Strict Permission Tiers**: Actions are partitioned into three risk tiers (`SAFE`, `MODERATE`, `HIGH_IMPACT`). External side effects require spoken confirmation.
4. **Environment Verification**: No action is reported successful on invocation alone. Workflows verify DOM state, OS process handles, or filesystem attributes before reporting.
5. **Zero Silent Failures**: All exceptions map to a typed hierarchy (`BujjiError`) and report audibly to the operator.
6. **Untrusted Content Boundary**: Ingested web or document text is isolated in an `UntrustedText` boundary to block indirect prompt injection.
7. **Cloud Data Minimization**: Cloud LLM calls (Gemini API) send only raw utterances and output schemas; contacts, phone numbers, and memories are excluded.

---

## 2. System Context

Bujji runs locally on the operator's Windows workstation, interfacing with local audio hardware, local processes, and cloud APIs.

```mermaid
flowchart TD
    User["Operator (Voice / PTT Hotkey)"]
    Mic["Microphone (WASAPI)"]
    Spk["Speakers (Stereo Output)"]
    
    subgraph BujjiHost["Windows 10/11 Workstation (127.0.0.1)"]
        VoiceLoop["Voice Loop (voice_loop.py)"]
        Router["Executive Brain / Tool Router"]
        AgentMgr["Specialist Agent Manager"]
        
        Whisper["Faster-Whisper (small int8 CPU)"]
        XTTS["Coqui XTTS-v2 (Cloned Voice)"]
        Ollama["Ollama Daemon (qwen2.5:7b)"]
        SQLite[("SQLite (bujji_memory.db)")]
        Chroma[("ChromaDB Vector Store")]
        Chrome["Google Chrome (Persistent Profile)"]
        WinOS["Windows Shell & schtasks"]
    end
    
    subgraph CloudAPIs["External Cloud APIs"]
        Gemini["Google Gemini (gemini-3.8-flash)"]
        EdgeTTS["Edge Neural TTS (te-IN)"]
    end
    
    User -->|"Push-to-Talk"| Mic -->|"16 kHz PCM"| VoiceLoop
    VoiceLoop --> Whisper
    Whisper -->|"Utterance"| Router
    Router -->|"Fast Path"| WinOS
    Router -->|"Intent"| Ollama
    Router -->|"Cloud Fallback"| Gemini
    Router -->|"Agent Commands"| AgentMgr
    AgentMgr -->|"CDP"| Chrome
    AgentMgr -->|"Processes"| WinOS
    AgentMgr -->|"Memory"| SQLite
    AgentMgr -->|"Embeddings"| Chroma
    VoiceLoop -->|"English"| XTTS --> Spk
    VoiceLoop -->|"Telugu"| EdgeTTS --> Spk
```
*Figure 1: High-level system context and local-first architecture boundary.*

---

## 3. As-Built Architecture

### 3.1 Entry Points and Startup Lifecycle
The repository contains three operational entry points:
1. `backend/run.py`: Canonical CLI entry point; handles paths, environment flags, and launches the runtime loop.
2. `backend/voice_loop.py`: Audio capture, trigger management, STT/TTS, and tool execution loop.
3. `api/main.py`: Secondary FastAPI HTTP/WebSocket application serving local endpoints on `127.0.0.1:8000`.

*Note (Decision D2)*: Legacy `api/server.py` and PostgreSQL authentication are retired from all active startup paths per Decision D2 (single-operator workstation). The active runtime uses `backend/run.py` and SQLite (`data/bujji_memory.db`). Multi-user family profiles are deferred.

Startup sequence in `backend/run.py`:
- **Step 1 (Paths)**: `backend/paths.py` sets `backend/` at `sys.path[0]`.
- **Step 2 (Config)**: `config/settings.py` loads `backend/.env`.
- **Step 3 (Subsystem Initialization)**:
  - `SilenceBasedRecorder` initializes 16 kHz mono WASAPI audio stream.
  - `WhisperSTT` loads `small` int8 model on CPU.
  - `ToolRegistry` registers 10 local tools with priority weightings.
  - `MemoryManager` connects to SQLite (`data/bujji_memory.db`) and ChromaDB (`data/chroma`).
  - TTS engines initialize: XTTS-v2 loads voice samples lazily; Edge-TTS prepares async client.
- **Step 4 (Trigger Listening)**: Voice loop activates hotkey (`Ctrl+B`) or Enter trigger.

### 3.2 As-Built Tool Priority Hierarchy
Incoming voice commands pass through an initial tool router prior to general conversational LLM generation. The router evaluates regex patterns using hardcoded priorities:

```mermaid
flowchart LR
    Audio["Audio Input"] --> STT["Faster-Whisper"]
    STT --> Reg["ToolRegistry.route()"]
    
    subgraph Priorities["Tool Priorities (backend/tools/registry.py)"]
        P30["30: super_brain"]
        P25["25: action_engine"]
        P20["20: scheduler"]
        P10a["10: datetime"]
        P10b["10: battery"]
        P9["9: calculator"]
        P8a["8: system_info"]
        P8b["8: weather"]
        P7a["7: clipboard"]
        P7b["7: volume"]
    end
    
    Reg --> Priorities
    Priorities -->|"Match"| Exec["Direct Tool Execution"]
    Priorities -->|"No Match"| LLM["Conversational LLM (Gemini / Ollama)"]
    Exec --> Out["Audio TTS Output"]
    LLM --> Out
```
*Figure 2: As-built tool priority evaluation hierarchy in ToolRegistry.*

Measured baseline benchmarks (`backend/scripts/benchmark_brain.py` run via `backend/venv/Scripts/python.exe` on CPU in-memory execution across test commands without process spawning) show fast-path regex intent parsing at p50 = 0.038 ms (sub-millisecond < 1 ms) and tool registry dispatch at p50 = 0.056 ms.

---

## 4. Target Architecture

The target architecture refactors Bujji into an **Executive Brain Orchestrator** supervising five allowlisted **Specialist Agents**. Agents never communicate peer-to-peer; all interactions are mediated by the Orchestrator.

```mermaid
flowchart TD
    AudioIn["Audio Input (16 kHz)"] --> AudioDSP["Audio DSP & Whisper STT"]
    AudioDSP --> Orch["Executive Brain Orchestrator"]
    
    subgraph Agents["Specialist Agents"]
        Comms["Comms Agent (WhatsApp Web, Contacts)"]
        Browser["Browser Agent (Chrome, Playwright)"]
        Desktop["Desktop Agent (Windows Apps, OS Alarms)"]
        Coding["Coding Agent (pytest, git status)"]
        PromptWriter["PromptWriter Agent (Gemini Drafting)"]
    end
    
    subgraph Safety["Safety & State Engine"]
        Perms["Permission Policy (SAFE / MODERATE / HIGH)"]
        Confirm["Voice Confirmation Gate (Spoken Single Sentence)"]
        Outcomes[("Task Outcomes (SQLite task_outcomes)")]
        Sandbox["UntrustedText Boundary"]
    end
    
    Orch <--> Safety
    Orch -->|"Dispatch"| Comms
    Orch -->|"Dispatch"| Browser
    Orch -->|"Dispatch"| Desktop
    Orch -->|"Dispatch"| Coding
    Orch -->|"Draft Topic"| PromptWriter
    
    Comms -->|"Verified Result"| Orch
    Browser -->|"Verified Result"| Orch
    Desktop -->|"Verified Result"| Orch
    Coding -->|"Verified Result"| Orch
    PromptWriter -->|"Draft Text"| Orch
    
    Orch --> AudioOut["Hybrid TTS (XTTS-v2 / Edge-TTS)"]
```
*Figure 3: Target architecture featuring Executive Brain Orchestrator and specialist agents.*

### 4.1 Orchestrator Responsibilities
- Assigns UUIDv4 `task_id` to each operational context.
- Dispatches fast-path regex intents directly to Desktop Agent.
- Routes structured commands via local Ollama or cloud Gemini fallback (`cloud_intent_parsing = True`).
- Interacts with `PermissionPolicy` to enforce spoken confirmation on `MODERATE` and `HIGH_IMPACT` actions.
- Enforces linear execution in multi-step compound plans and records outcomes in `task_outcomes`.

### 4.2 Specialist Agents
1. **Comms Agent** (`PLANNED (P4B)`): WhatsApp Web via DOM locators, contact resolution, phone validation.
2. **Browser Agent** (`PLANNED (P3B)`): Dedicated Chrome profile, versioned selectors, web text quarantine.
3. **Desktop Agent** (`LIVE / PARTIAL`): Allowlisted app launching (`shell=False`), OS alarms (`schtasks.exe`).
4. **Coding Agent** (`PLANNED (P5)`): Allowlisted commands (`pytest`, `git status`) and diff proposals.
5. **PromptWriter Agent** (`PLANNED (P4C)`): Gemini prompt drafting (Claude/ChatGPT) with audible read-back.

---

## 5. Component Catalogue

| Component Path | Responsibility | Interfaces | Status | Phase |
|:---|:---|:---|:---:|:---:|
| `backend/run.py` | Canonical CLI entry point; env verification. | CLI args, process lifecycle | `LIVE` | P0 |
| `backend/voice_loop.py` | Audio loop, trigger management, STT/TTS. | `SoundDevice`, `pynput` | `LIVE` | P0 |
| `backend/stt/recorder.py` | WASAPI stream capture; silence VAD. | `numpy`, `sounddevice` | `LIVE` | P0 |
| `backend/stt/preprocess.py` | 80 Hz Butterworth HPF; peak normalization. | `scipy.signal` | `LIVE` | P0 |
| `backend/stt/whisper_stt.py` | Faster-Whisper inference; language filter. | `faster_whisper.WhisperModel` | `LIVE` | P0 |
| `backend/tts/adapters/xtts_adapter.py` | English voice cloning via reference WAV. | `TTS.api.TTS` | `LIVE` | P0 |
| `backend/tts/adapters/edge_tts_adapter.py`| Cloud Telugu neural speech synthesis. | `edge_tts.Communicate` | `LIVE` | P0 |
| `backend/tools/registry.py` | Priority regex tool routing. | `ToolRegistry.route()` | `LIVE` | P0 |
| `backend/actions/app_launcher.py` | Windows app launcher (`shell=False`). | `subprocess.Popen` | `LIVE` | P0 |
| `backend/actions/alarm_manager.py` | OS scheduled task manager. | `schtasks.exe` | `LIVE` | P0 |
| `backend/memory/long_term.py` | SQLite storage for conversations/memories. | `sqlite3` (WAL mode) | `LIVE` | P0 |
| `backend/llm/gemini.py` | Gemini 3.8 Flash API client. | `google-genai` SDK | `LIVE` | P0 |
| `backend/llm/ollama_llm.py` | Local Ollama client (`qwen2.5:7b`). | `ollama.Client` | `LIVE` | P0 |
| `backend/core/task_state.py` | `TaskState` model with UUIDv4 and steps. | Pydantic v2 | `PLANNED` | P1 |
| `backend/core/errors.py` | `BujjiError` hierarchy and error codes. | Python Exception subclasses | `PLANNED` | P1 |
| `backend/security/permissions.py` | Permission risk evaluation matrix.| Permission policy matrix | `PLANNED` | P1 |
| `backend/security/confirmation.py` | Voice confirmation listener. | Audio recorder & Whisper | `PLANNED` | P1 |
| `backend/contacts/contact_resolver.py` | Contact lookup, E.164, disambiguation. | SQLite contacts store | `PARTIAL` | P2 |
| `backend/computer/browser_session.py` | Persistent Chrome profile lifecycle manager. | Playwright Chromium | `PLANNED` | P3 |
| `backend/computer/selector_registry.py` | Versioned selector registry with flags. | Pydantic / JSON schema | `PLANNED` | P3 |
| `backend/computer/whatsapp_agent.py` | Verified WhatsApp Web workflow. | Playwright DOM locators | `PLANNED` | P4 |
| `backend/brain/planner.py` | Sequential linear plan generator. | Pydantic / DAG validator | `PLANNED` | P5 |
| `backend/llm/router.py` | Model router (Ollama/Gemini by latency/privacy). | `models.json` registry | `PLANNED` | P6 |

---

## 6. User Flows and Data Flows

### 6.1 Flow A: Simple Fast-Path Action (e.g., "Open Notepad")
Deterministic regex commands bypass LLMs entirely, executing within milliseconds.

```mermaid
sequenceDiagram
    autonumber
    actor User as Operator
    participant VL as VoiceLoop
    participant STT as WhisperSTT
    participant TR as ToolRegistry
    participant DA as DesktopAgent
    participant OS as Windows OS
    participant TTS as TTSEngine

    User->>VL: Spoken command ("Open Notepad")
    VL->>STT: Transcribe Audio
    STT-->>VL: "Open Notepad" (en)
    VL->>TR: route("Open Notepad")
    TR->>DA: launch_app("notepad")
    DA->>OS: subprocess.Popen(["notepad.exe"], shell=False)
    OS-->>DA: Process Handle (PID: 12048)
    DA-->>TR: ActionResult(success=True)
    TR-->>VL: Execution Complete
    VL->>TTS: synthesize("Notepad opened.")
    TTS-->>User: Audible Confirmation
```
*Figure 4: Sequence diagram for Flow A (deterministic fast-path application launch).*

### 6.2 Flow B: WhatsApp Message Workflow with Verification
Outgoing messages require contact resolution, DOM pre-check, confirmation, send, and post-send verification.

```mermaid
sequenceDiagram
    autonumber
    actor User as Operator
    participant Orch as Orchestrator
    participant CR as ContactResolver
    participant WA as WhatsAppAgent
    participant Chrome as Persistent Chrome
    participant Conf as VoiceConfirmation
    participant TTS as TTSEngine

    User->>Orch: "Message Hello to Contact A on WhatsApp"
    Orch->>CR: resolve("Contact A")
    CR-->>Orch: ContactRecord("Contact A", "+91 ******10")
    Orch->>WA: stage_message(phone="+91 ******10", text="Hello")
    WA->>Chrome: Navigate to conversation URL
    WA->>WA: Verify Header ("Contact A") & Composer DOM
    WA-->>Orch: Staged(verified=True)
    Orch->>TTS: synthesize("Send Hello to Contact A on WhatsApp. Confirm?")
    TTS-->>User: Spoken Confirmation Prompt
    User->>Conf: "Yes" (Spoken response within 5.0 s)
    Conf-->>Orch: ConfirmationGranted
    Orch->>WA: execute_send()
    WA->>Chrome: Click Send Button
    WA->>Chrome: Await outgoing bubble / tick (3.0 s)
    Chrome-->>WA: Outgoing Bubble Confirmed
    WA-->>Orch: ActionResult(success=True, verified=True)
    Orch->>TTS: synthesize("Message sent to Contact A.")
    TTS-->>User: Spoken Success Report
```
*Figure 5: Sequence diagram for Flow B (verified WhatsApp message dispatch).*

### 6.3 Flow C: AI-Chat Prompt Typing with Spoken Read-Back
Prompts drafted by an LLM require full audible read-back before being typed into external chat tools (Claude, ChatGPT) or IDE agents (Antigravity). The composer is NOT submitted automatically. Typing into an IDE agent without submitting is classified as MODERATE tier; submitting the prompt or executing commands in the IDE agent is classified as HIGH_IMPACT tier requiring strict voice confirmation.

```mermaid
sequenceDiagram
    autonumber
    actor User as Operator
    participant Orch as Orchestrator
    participant PW as PromptWriter (Gemini)
    participant TTS as TTSEngine
    participant Conf as VoiceConfirmation
    participant BA as BrowserAgent (Chrome)

    User->>Orch: "Open Claude and type a prompt about photosynthesis"
    Orch->>PW: draft_prompt(topic="photosynthesis", target="claude")
    PW-->>Orch: DraftText("Explain light-dependent reactions...")
    Orch->>TTS: read_back("Drafted prompt: Explain light-dependent reactions... Confirm typing?")
    TTS-->>User: Spoken Read-back & Confirmation Prompt
    User->>Conf: "Yes"
    Conf-->>Orch: ConfirmationGranted
    Orch->>BA: type_into_chat(service="claude", text=DraftText, submit=False)
    BA->>BA: Focus Claude composer & type text
    BA->>BA: Verify composer text == DraftText
    BA-->>Orch: ActionResult(success=True, submitted=False)
    Orch->>TTS: synthesize("Prompt typed into Claude. Ready for you to review.")
    TTS-->>User: Audible Status Report
```
*Figure 6: Sequence diagram for Flow C (AI chat prompt drafting, read-back, and typing).*

### 6.4 Flow D: Ambiguous Contact Disambiguation
When contact lookup matches multiple entries, Bujji halts and asks the operator to clarify.

```mermaid
sequenceDiagram
    autonumber
    actor User as Operator
    participant Orch as Orchestrator
    participant CR as ContactResolver
    participant TTS as TTSEngine
    participant Mic as Microphone

    User->>Orch: "Message Contact A on WhatsApp"
    Orch->>CR: resolve("Contact A")
    CR-->>Orch: MultipleMatches(["Contact A1 (+91...10)", "Contact A2 (+91...44)"])
    Orch->>TTS: synthesize("Found Contact A1 and Contact A2. Which one?")
    TTS-->>User: Spoken Disambiguation Prompt
    User->>Mic: "The first one" (or "Contact A1")
    Mic->>Orch: Audio Input
    Orch->>CR: resolve_ordinal(0)
    CR-->>Orch: ContactRecord("Contact A1")
    Orch->>Orch: Proceed to Flow B with confirmed contact
```
*Figure 7: Sequence diagram for Flow D (contact disambiguation interaction).*

### 6.5 Flow E: Failure and Recovery Flow
On tool failure or timeout, Bujji reports audibly and halts execution safely.

```mermaid
sequenceDiagram
    autonumber
    actor User as Operator
    participant Orch as Orchestrator
    participant Agent as SpecialistAgent
    participant Ext as External System (DOM / OS)
    participant TTS as TTSEngine

    User->>Orch: Voice Command
    Orch->>Agent: execute_action(task_id="uuid")
    Agent->>Ext: Perform Action
    Ext-->>Agent: Selector Timeout / Process Error
    Agent-->>Orch: raise BujjiError(code=SELECTOR_NOT_FOUND, recoverable=False)
    Orch->>Orch: Log structured error [task_id=uuid]
    Orch->>Orch: Append failure outcome to SQLite task_outcomes
    Orch->>TTS: synthesize("Sorry, could not find the message box on WhatsApp.")
    TTS-->>User: Audible Error Explanation
```
*Figure 8: Sequence diagram for Flow E (failure containment and audible reporting).*

### 6.6 Flow F: Compound-Task Planner Execution
Multi-step commands are parsed into linear task graphs; permissions are evaluated upfront.

```mermaid
sequenceDiagram
    autonumber
    actor User as Operator
    participant Orch as Orchestrator
    participant Plan as CompoundPlanner
    participant DA as DesktopAgent
    participant LLM as Conversational LLM
    participant TTS as TTSEngine

    User->>Orch: "Open ChatGPT, explain recursion, then open VS Code"
    Orch->>Plan: generate_plan(utterance)
    Plan-->>Orch: SequentialPlan(Step1=OpenBrowser, Step2=ExplainTopic, Step3=OpenVSCode)
    Orch->>Orch: Evaluate total plan permissions (SAFE)
    Orch->>DA: execute(Step 1: Open ChatGPT)
    DA-->>Orch: Step 1 Success
    Orch->>LLM: execute(Step 2: Explain recursion)
    LLM-->>Orch: Step 2 Success
    Orch->>DA: execute(Step 3: Open VS Code)
    DA-->>Orch: Step 3 Success
    Orch->>TTS: synthesize("Completed. Here is the explanation of recursion...")
    TTS-->>User: Audible Explanation & Completion Report
```
*Figure 9: Sequence diagram for Flow F (linear compound task orchestration).*

### 6.7 Flow G: Experimental Feasibility Spikes
Spikes (Antigravity IDE, WhatsApp calling) run under experimental controls with zero production claims.

```mermaid
sequenceDiagram
    autonumber
    actor User as Operator
    participant Orch as Orchestrator
    participant Spike as ExperimentalAdapter
    participant Target as Target App (Antigravity / WhatsApp)
    participant Store as ReportStore

    User->>Orch: "Trigger Antigravity typing spike"
    Orch->>Spike: test_accessibility_bridge()
    Spike->>Target: Inspect UIAutomation tree / CDP endpoint
    Target-->>Spike: Accessibility Elements Available / Blocked
    Spike->>Spike: Record latency, reliability, window hijacking
    Spike-->>Store: Write docs/reports/spike_antigravity.md
    Spike-->>Orch: SpikeResult(status="EXPERIMENTAL", feasible=False)
    Orch->>User: Spoken report: "Antigravity spike completed. Results logged."
```
*Figure 10: Sequence diagram for Flow G (experimental spike execution and logging).*

---

## 7. Decision Logic and Confidence Thresholds

### 7.1 Routing Decision Priority
Every incoming utterance is processed through a three-stage decision pipeline:
1. **Stage 1: Regex Fast Path** (< 1 ms): Evaluated against compiled patterns in `ToolRegistry`. Dispatches immediately if matched.
2. **Stage 2: Local Structured Intent (Ollama `qwen2.5:7b`)**: If no regex matches, submitted to local Ollama with schema. Intent score >= 0.75 proceeds to execution.
3. **Stage 3: Cloud Intent Fallback (Gemini API)**: If Ollama is offline or confidence < 0.75 and `cloud_intent_parsing = True`, query Gemini with raw utterance and schema.
4. **Stage 4: Conversational Fallthrough**: If utterance matches no tool schema, route to conversational generator.

### 7.2 Contact Matching Thresholds
- **Exact Match** (Score = 1.0): Canonical name or phone matches stored record.
- **Alias Match** (Score = 0.95): Matches predefined alias (e.g., *"bro"*, *"mom"*).
- **Unique Relationship** (Score = 0.90): Resolves to exactly one contact.
- **Fuzzy Match** (Score 0.70 - 0.89): Levenshtein similarity >= 0.75. **NEVER auto-executes**; triggers Flow D (Disambiguation).
- **Below Threshold** (Score < 0.70): Emits `CONTACT_NOT_FOUND` error.

---

## 8. Tool and Permission Model

### 8.1 Permission Evaluation Matrix

```mermaid
flowchart TD
    ToolCall["Tool Invocation Requested"] --> CheckTier{"Evaluate Permission Tier"}
    
    CheckTier -->|"SAFE Tier"| ExecSafe["Auto-Execute Immediately"]
    CheckTier -->|"MODERATE Tier"| AskMod["Voice Confirmation<br/>('<Action>. Confirm?')"]
    CheckTier -->|"HIGH_IMPACT Tier"| AskHigh["Strict Voice Confirmation<br/>('<Action>. Confirm?')"]
    CheckTier -->|"Unknown Tool"| Deny["Deny (SECURITY_VIOLATION)"]
    
    AskMod --> ListenMod{"Spoken Response?"}
    AskHigh --> ListenHigh{"Spoken Response?"}
    
    ListenMod -->|"Spoken 'Yes'"| ExecMod["Execute Action"]
    ListenMod -->|"Spoken 'No' / Timeout (5s)"| CancelMod["Cancel & Report Audibly"]
    
    ListenHigh -->|"Spoken 'Yes'"| ExecHigh["Execute Action"]
    ListenHigh -->|"Spoken 'No' / Timeout (5s)"| CancelHigh["Cancel & Report Audibly"]
```
*Figure 11: Permission evaluation and voice confirmation gate logic.*

- **SAFE Tier**: Read-only operations and non-destructive OS actions: `launch_app`, `get_time`, `get_battery`, `calculate`, `set_timer`, `set_alarm`, `lock_screen`.
- **MODERATE Tier**: Outgoing external communications, browser submissions, and IDE typing without submit: `whatsapp_send_message`, `initiate_call`, `type_chat_prompt`, `type_ide_prompt` (`submit=False`), `run_project_command`.
- **HIGH_IMPACT Tier**: Destructive system actions, and IDE prompt submission or command execution: `delete_file`, `git_reset`, `clear_memory_store`, `submit_ide_prompt`, `execute_shell_script`.

### 8.2 Untrusted Content Boundary
Data ingested from external sources (web pages, DOM innerText, clipboard) is wrapped in `UntrustedText` (`PLANNED (Phase 3B)`). The `SchemaToolRegistry` validates that no argument accepting an executable command, filesystem path, or database query may accept `UntrustedText` without explicit sanitization or voice confirmation. This serves as a mitigation for indirect prompt injection that prevents untrusted page content from becoming arguments to protected tools once enforcement is implemented and tested in Phase 3B; it does not block every form of prompt injection.

---

## 9. Data and Memory Schemas

### 9.1 Relational Storage (SQLite `data/bujji_memory.db`)

#### Existing Tables (`LIVE`)
- `conversations`: Conversation turn history (`id`, `user_input`, `response`, `timestamp`, `session_id`).
- `memories`: Extracted long-term facts (`id`, `fact`, `category`, `confidence`, `created_at`, `last_accessed`).
- `reminders`: Scheduled reminders (`id`, `reminder_text`, `due_time`, `status`).

#### Target Table (`PLANNED (P1)`)
- `task_outcomes`: Append-only task execution record.
  ```sql
  CREATE TABLE IF NOT EXISTS task_outcomes (
      task_id TEXT PRIMARY KEY,
      raw_utterance TEXT NOT NULL,
      intent TEXT NOT NULL,
      status TEXT NOT NULL,
      verification_result TEXT,
      error_code TEXT,
      execution_duration_ms INTEGER,
      user_correction TEXT,
      created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
  );
  CREATE INDEX IF NOT EXISTS idx_task_outcomes_status ON task_outcomes(status);
  ```
  *Privacy Rule: Full message bodies, recipient phone numbers, and secrets are strictly excluded.*

### 9.2 Vector Storage (ChromaDB `data/chroma`)
- Collection: `bujji_memories`
- Embedding Model: `all-MiniLM-L6-v2` (local via `sentence-transformers`).
- Purpose: Semantic similarity retrieval over operator facts and preferences.

---

## 10. Model and Provider Layer

### 10.1 Dual Provider Architecture

| Provider | Model Identifier | Host Environment | Role in Bujji | Privacy Boundary |
|:---|:---|:---|:---|:---|
| **Google Gemini API** | `gemini-3.8-flash` | Cloud HTTPS | Primary default for conversation & prompt expansion. | Receives utterance and schema only. Contacts and memories excluded. |
| **Ollama Local** | `qwen2.5:7b` | Local `127.0.0.1:11434`| Primary structured intent parser & offline fallback. | 100% on-device; full data isolation. |

### 10.2 Timeout and Fallback Configuration
- **Timeouts**: Ollama 3.0 s (intent) / 5.0 s (general); Gemini 4.0 s.
- **Fallback Rule**: If Ollama fails/times out, fallback to Gemini only if `cloud_intent_parsing = True`; else raise `MODEL_UNAVAILABLE`.

---

## 11. Browser and Computer Agents

### 11.1 Dedicated Chrome Profile Management
Browser Agent controls persistent Chrome via Playwright CDP (`PLANNED (P3B)`):
- **Profile Directory**: `data/browser_profile/` isolates automated sessions.
- **Session Preservation**: Preserves WhatsApp/chat logins across restarts.
- **Fingerprint**: Reuses standard user-agent (`--disable-blink-features=AutomationControlled`).

### 11.2 Selector Registry & Self-Healing Policy
Web selectors are maintained in `backend/computer/selector_registry.py` with `verified` boolean.
If an unverified selector fails, Bujji alerts audibly (*"WhatsApp interface changed; selector update required"*) and refuses blind dispatch.

---

## 12. Verification and Error Model

### 12.1 Typed Error Hierarchy (`BujjiError`)

| Error Code | Category | Recoverable | Audible Operator Explanation |
|:---|:---|:---:|:---|
| `TOOL_NOT_FOUND` | Routing | No | "Action not supported yet." |
| `INVALID_ARGUMENTS` | Validation | Yes | "Command details incomplete." |
| `CONFIRMATION_TIMEOUT` | Permission | Yes | "Confirmation timed out. Cancelled." |
| `CONFIRMATION_DENIED` | Permission | Yes | "Action cancelled." |
| `CONTACT_NOT_FOUND` | Contacts | Yes | "Contact not found." |
| `CONTACT_AMBIGUOUS` | Contacts | Yes | "Multiple contacts matched. Please clarify." |
| `BROWSER_NOT_RUNNING` | Automation | Yes | "Chrome not running. Starting browser." |
| `SELECTOR_NOT_FOUND` | Automation | No | "Page layout changed. Action aborted." |
| `VERIFICATION_FAILED` | Verification | No | "Verification failed. Check manually." |
| `VERIFICATION_INCONCLUSIVE`| Verification | Yes | "Message sent, confirmation unseen." |
| `MODEL_UNAVAILABLE` | LLM | Yes | "Model service unavailable." |
| `SECURITY_VIOLATION` | Security | No | "Blocked by safety policy." |

### 12.2 Verification Contract
Verification occurs at three distinct operational layers:
1. **OS Process Layer**: Check OS PID existence and window title via `win32gui` after app launches.
2. **Web DOM Pre-Send Layer**: Confirm recipient name in active chat header and text in composer before clicking send.
3. **Web DOM Post-Send Layer**: Confirm presence of outgoing message bubble or tick icon within 3.0 s post-click.

---

## 13. Observability and Privacy-Preserving Logging

### 13.1 Contextual Logging with Task IDs
Every log carries active `task_id` (`[task_id=<uuid>]`), propagated via `contextvars.ContextVar`.

### 13.2 Redaction Filter
A custom logging filter (`PIIRedactionFilter`) intercepts all log records:
- **Phone Numbers**: Masks all but last 2 digits (`+91 ******10`).
- **Secret Tokens**: Masks variables matching `*_KEY`, `*_SECRET`, `*_TOKEN`.
- **Message Content**: Full bodies and prompts suppressed at `INFO` level (lengths only).

---

## 14. Security Architecture

```mermaid
flowchart TD
    subgraph UntrustedZone["Untrusted External Zone"]
        WebPages["Web Pages (WhatsApp, Claude, YouTube)"]
        AudioNoise["Room Audio / Spoken Words"]
    end
    
    subgraph HostBoundary["Host Security Boundary (127.0.0.1)"]
        DSP["Audio DSP & VAD Filter"]
        STT["Faster-Whisper STT"]
        Orch["Executive Brain Orchestrator"]
        
        subgraph Guards["Security Guards"]
            PermGate["Permission Gate"]
            ConfirmGate["Confirmation Gate"]
            Sanitizer["PII & Secret Sanitizer"]
            Sandbox["UntrustedText Sandbox"]
        end
        
        subgraph LocalSafe["Local Execution"]
            DesktopExec["Desktop Agent (shell=False)"]
            BrowserExec["Browser Agent (Dedicated Profile)"]
            DB[(SQLite & ChromaDB)]
        end
    end
    
    subgraph CloudZone["Cloud Services (Data Minimized)"]
        GeminiCloud["Google Gemini (Raw Utterance Only)"]
        EdgeTTSCloud["Microsoft Edge TTS (Spoken Text Only)"]
    end
    
    AudioNoise --> DSP --> STT --> Orch
    WebPages --> Sandbox --> Orch
    Orch <--> Guards
    Guards -->|"SAFE / Approved"| LocalSafe
    Orch -->|"Sanitized Utterance"| GeminiCloud
    Orch -->|"Telugu Text"| EdgeTTSCloud
```
*Figure 12: Security architecture and data trust boundaries.*

### 14.1 Network Interface & Binding
Bujji binds exclusively to `127.0.0.1` loopback; CORS allows local origins only (`3000`, `5173`, `8000`).

### 14.2 Route Authentication Audit
- **Public Local Routes** (`/health`, `/metrics`, `/voice/status`): Accessible from loopback without auth.
- **Admin Routes** (`/api/v1/actions/*`, `/api/v1/reminders/*`): Require `X-Admin-Token` matching `ADMIN_SECRET_KEY`.

---

## 15. Runtime and Deployment

### 15.1 Runtime Processes and Resource Allocation
- **Primary Process**: Python 3.11.5 venv (`backend/venv/Scripts/python.exe`); RSS budget <= 2.5 GB.
- **Ollama Subprocess**: Local service on `127.0.0.1:11434`; budget ~ 4.5 GB (`qwen2.5:7b`).
- **Browser Subprocess**: Google Chrome launched on demand via Playwright.

### 15.2 Environment Variables (Names Only)
Configured via `backend/.env`:
- `GEMINI_API_KEY`: Gemini 3.8 Flash API key.
- `JWT_SECRET_KEY`: Legacy JWT signing secret.
- `ADMIN_SECRET_KEY`: Administrative HTTP header secret.
- `BUJJI_LANGUAGE`: Default language mode (`auto`, `en`, `te`).
- `BUJJI_TRIGGER`: Trigger mode (`hotkey`, `enter`, `openwakeword`).

---

## 16. Testing Architecture

### 16.1 Test Taxonomy and Rules
1. **Unit Tests** (`UNIT`): In-memory execution; all hardware and network mocked; runtime < 100 ms.
2. **Mocked Component Tests** (`MOCK`): External OS and browser interfaces replaced with deterministic mocks.
3. **Integration Tests** (`INTEGRATION`): Local SQLite database and local model interaction.
4. **Live Manual Tests** (`LIVE MANUAL`): Operator-verified end-to-end tests on real hardware. **Automated test suites must NEVER execute real external side effects.**

### 16.2 Baseline Test Suites (All 9 Passing)
- `backend/tests/smoke_test_windows.py`: Verifies Windows platform APIs and imports.
- `backend/tests/test_actions.py`: Validates allowlisted application launching.
- `backend/tests/test_integration.py`: Validates SQLite and ChromaDB persistence.
- `backend/tests/test_launcher_device.py`: Tests app launcher aliases and path sanitization.
- `backend/tests/test_music_intent.py`: Tests YouTube and Spotify intent classification.
- `backend/tests/test_notifications.py`: Tests Windows notification event listeners.
- `backend/tests/test_os_alarms.py`: Tests scheduled alarm creation via `schtasks.exe`.
- `backend/tests/test_scheduler.py`: Tests internal in-memory scheduler queue.
- `backend/tests/test_mother_voice.py`: Tests XTTS-v2 audio synthesis initialization.

---

## 17. Performance Budget

| Operation | Target Latency | Empirical Measurement (Baseline) | Benchmark Reference |
|:---|:---|:---|:---|
| **Regex Fast-Path Router** | < 10 ms | p50 = 0.038 ms, p95 = 0.065 ms | `backend/scripts/benchmark_brain.py` |
| **Tool Registry Dispatch** | < 10 ms | p50 = 0.056 ms, p95 = 0.092 ms | `backend/scripts/benchmark_brain.py` |
| **Local STT (Whisper small)** | 0.8 - 1.5 s | 1.15 s (typical 3s utterance) | `voice_loop.py` timing logs |
| **Local Intent (Ollama 7b)** | 0.5 - 1.5 s | 0.85 s (warm model) | Ollama benchmark |
| **Cloud Intent (Gemini Flash)**| 0.4 - 1.0 s | 0.62 s (standard broadband) | Gemini SDK benchmark |
| **English TTS (XTTS-v2)** | < 1.2 s | 1.05 s (first audio chunk) | `test_mother_voice.py` |
| **Telugu TTS (Edge-TTS)** | < 0.8 s | 0.54 s (stream latency) | Edge-TTS async benchmark |
| **Backend Memory RSS** | <= 2.5 GB | 1.82 GB (loaded models) | OS process monitor |

---

## 18. Known Gaps and Technical Debt

1. **Blind Keystrokes**: `backend/computer/application_agent.py` uses blind keystrokes; Phase 4B replaces with Playwright DOM locators.
2. **Legacy PostgreSQL**: Root files contain unmigrated models (`database/models.py`); active runtime uses SQLite.
3. **Whisper Model Config**: `config/settings.py` declares `medium`; runtime `backend/voice_loop.py` forces `small` for RAM.
4. **Calling Stubs**: `backend/calls/manager.py` contains stubs; desktop audio injection is unverified.

---

## 19. Architectural Decision Records (ADRs)

| ADR ID | Decision Title | Status | Rationale | Alternatives Considered |
|:---|:---|:---:|:---|:---|
| **ADR-001** | SQLite for Single-Operator Workstation | Accepted | SQLite fits single-operator, local operating model (zero-daemon in-process storage; not claimed superior to Postgres in general). | PostgreSQL (unnecessary daemon overhead for local desktop). |
| **ADR-002** | Dual TTS Architecture | Accepted | XTTS-v2 cloned English; Edge-TTS neural Telugu. | Single multilingual TTS (Telugu quality low). |
| **ADR-003** | Regex Fast-Path Routing | Accepted | Deterministic sub-ms execution (< 1 ms; measured p50 = 0.038 ms in `backend/scripts/benchmark_brain.py` via `backend/venv/Scripts/python.exe` on CPU in-memory test commands); eliminates LLM delay. | Pure LLM intent (adds 0.5–1.5 s latency). |
| **ADR-004** | UntrustedText Boundary for External Content | PLANNED (Phase 3B) | UntrustedText wraps ingested web/doc content as a mitigation for indirect prompt injection, preventing untrusted page content from becoming arguments to protected tools (effective upon Phase 3B implementation and testing; does not block every injection form). | Raw strings with regex sanitization (fragile). |
| **ADR-005** | Voice-First Confirmation with Keyboard Fallback | Accepted | Single short sentence ensures hands-free voice-first control with keyboard fallback (Enter = yes, Esc = no; timeout cancels). | Visual UI popup (violates voice-first hands-free workflow) or strictly voice-only interaction. |
| **ADR-006** | Dual LLM Roles: Chat vs Structured Intent | Accepted | Gemini is default chat LLM. For structured intent parser (Phase 1), local Ollama is primary; Gemini is used only when `cloud_intent_parsing=true` (`MODEL_UNAVAILABLE` otherwise). | Single LLM for both roles (sacrifices quality or leaks intent). |
| **ADR-007** | Single Operator & Legacy Retirement (D2) | Accepted | Single operator; retire `api/server.py` and Postgres auth; defer family profiles. | Multi-user Postgres (unneeded daemon overhead). |
| **ADR-008** | Gemini Privacy: Phone Numbers & Contacts (D3) | Accepted | Never send phone numbers or contacts memory category to Gemini. Relationships excluded by default (`include_relationships_in_cloud` config required). | Sending phone numbers or contacts to cloud LLM. |
| **ADR-009** | WhatsApp Personal Account Safeguards (D6) | Accepted | User-initiated messages only, max 10/hr, send ledger, zero bulk/auto. | Unrestricted automated messaging or unofficial protocols (ban risk). |
| **ADR-010** | Dedicated Voice Pipeline Phase (Roadmap) | Accepted | Voice pipeline integration established as distinct Phase 4A roadmap milestone, preserving existing PTT (`Ctrl+B`) and wake word during early phases per D7. | Rewriting voice loop in Phase 1 before skeleton stabilizes. |

---

## 20. Phase Mapping Table

| Phase | Phase Name | Delivered Components | Exit Criteria |
|:---:|:---|:---|:---|
| **Gate 0** | Security Verification & Docs Reconciliation | Secret hash check, port/process audit, reconciled PRD/ARCH. | Zero secret matches; 9/9 baseline tests pass; working tree clean. |
| **Phase 1** | Core Skeleton & Safety Gates | `TaskState`, `BujjiError`, PII logging, `PermissionPolicy`, voice gate, `SchemaToolRegistry`. | 100% pass on characterization suite (30+ tests); zero regressions on 9 suites. |
| **Phase 2** | Contact Resolution & Recipient Safety | ONLY contacts and recipient safety (Prompt 2). SQLite contacts, E.164 formatting, fuzzy disambiguation, "Bujji" collision, Gemini exclusion. | Ambiguous contacts prompt operator; first-time sends require voice confirmation; unit/mock tests pass. |
| **Phase 3A**| Local API Token Auth & CORS Hardening | Local API token middleware, WebSocket Origin check, localhost CORS. | Unauthorized requests rejected; authenticated local requests succeed. |
| **Phase 3B**| Browser/Desktop Foundation & UntrustedText | Dedicated Chrome profile, `UntrustedText` boundary, selector registry, desktop foundation. | Browser attaches cleanly; unverified selectors reject blind dispatch; untrusted text blocked from protected tools. |
| **Phase 3C**| Desktop Agent Feasibility Spikes | Desktop agent (`shell=False`), Antigravity report, WhatsApp calling report. | Spike reports delivered; zero unproven claims. |
| **Phase 4A**| Voice Integration & Audio Pipeline | Voice loop with wake word, PTT tuning, microphone buffer muting during TTS speech playback. | Hands-free activation stable; zero audio feedback loops. |
| **Phase 4B**| Verified WhatsApp Web Messaging | DOM-verified WhatsApp messaging, send ledger, rate limit (10/hr). | Passing `VERIFIED-LIVE` tests on "Message yourself"; delivery tick verified in DOM. |
| **Phase 4C**| AI Chat Drafting & Read-Back | Gemini prompt drafting, spoken read-back, confirmation, Playwright typing. | Full read-back enforced; typing verified without auto-submit. |
| **Milestone 2 (M2)** | Agent Runtime | Compound-task planner & linear DAG, dynamic model router, learning from outcomes (deferred), specialist-agent coordination (deferred). | Multi-step plans execute and recover cleanly with partial progress reporting. |



