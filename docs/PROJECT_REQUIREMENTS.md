# Project Requirements Document (PRD): Bujji Personal AI Assistant

---

## 1. Document Control

| Attribute | Specification |
|:---|:---|
| **Document ID** | `PRD-BUJJI-2026-V1` |
| **Title** | Bujji Personal AI Assistant — PRD |
| **Version** | `1.1.0` |
| **Date** | `2026-10-18` |
| **Target System** | Bujji Super Brain (Voice-First Personal Assistant with Keyboard Fallback) |
| **Current Phase** | `Gate 0 Complete` (Security Verified & Docs Reconciled) |
| **Status** | Draft: pending owner review |

---

## 2. Purpose and Vision

### 2.1 Purpose
Bujji is a voice-operated personal AI assistant for Windows desktops, connecting spoken language to verified OS actions, browser workflows, messaging, and developer tools hands-free.

### 2.2 Core Vision
Voice-first computer control with keyboard fallback. The user speaks; Bujji uses Google Gemini as default general-purpose chat LLM. For structured intent parsing (Phase 1), local Ollama is primary and Gemini is used only when `cloud_intent_parsing=true`. Fast paths handle frequent commands deterministically. Specialist agents execute actions, verify outcomes via state snapshots, and report audibly. System is hybrid (cloud default with local execution), not entirely local.

### 2.3 One-Sentence Success Definition
> *Bujji reliably executes, verifies, and reports daily computer tasks from spoken voice alone, with zero silent failures, strict confirmation for high-impact actions, and complete privacy preservation.*

---

## 3. Users and Context

### 3.1 Primary User
- **Operator**: Primary desktop user interacting via PTT (`Ctrl+B`), Enter, or wake word.
- **Context**: Desktop room (15–30 cm mic), variable noise, English/Telugu.

### 3.2 Family Context & Decisions
- **D2 (Single Operator - DECIDED)**: Single-operator mode. Retire legacy `api/server.py` and PostgreSQL auth from all startup paths; defer family profiles.
- **D3 (Gemini Privacy - DECIDED)**: Never send phone numbers or the contacts memory category to Gemini; relationships are excluded by default with an explicit config option (`include_relationships_in_cloud`) required to enable them.
- **D4 (Confirmation - DECIDED)**: Spoken voice yes/no; keyboard fallback Enter = yes, Esc = no.
- **D5 (Live Target - DECIDED)**: WhatsApp live tests target "Message yourself".
- **D6 (WhatsApp Policy - DECIDED)**: User-initiated individual messages only, max 10/hr, zero bulk messaging, zero auto-replies.
- **D7 (Wake Word - DECIDED)**: Preserve existing PTT and wake-word behaviour until Phase 4A.

### 3.3 Target Devices & Languages
- **Runtime**: Windows 10/11 Desktop (x86_64, >= 16 GB RAM). Android companion deferred.
- **Languages**: Indian English (`en`), Telugu (`te`), romanized Telugu (*"Notepad theruvu"*). Non-target languages filtered (`ALLOWED_LANGUAGES = {"en", "te"}`).

---

## 4. Scope

### 4.1 In Scope (Phases 1 to 6)
- PTT voice capture (16 kHz mono), Faster-Whisper local STT, echo suppression.
- Hybrid TTS: Voice-cloned XTTS-v2 (English) and Edge Neural TTS (Telugu).
- Task state skeleton (UUIDv4), typed errors with bilingual spoken messages, SQLite outcome logging.
- Voice-confirmation contract (spoken yes/no, Enter/Esc fallback, timeout default NO).
- Contact resolution (canonical names, aliases, relationships, disambiguation prompts).
- Phase 3A: Local API token auth, WebSocket Origin check, and CORS tightening.
- Phase 3B: Persistent Chrome browser agent and versioned selector registry.
- Phase 3C: Desktop agent (`shell=False`), Antigravity & WhatsApp call feasibility reports.
- Phase 4A: Voice integration and wake-word / PTT tuning.
- Phase 4B: Verified WhatsApp Web messaging with send ledger and 10/hr rate limit.
- Phase 4C: AI Chat prompting workflow (Claude, ChatGPT) with Gemini drafting and read-back.
- Phase 5: Compound-task planner with cycle prevention and permission gates.
- Phase 6: Dynamic model router between local Ollama and cloud Gemini.

### 4.2 Out of Scope
- Native mobile ports; multi-tenant cloud hosting; arbitrary shell execution (`eval`, `exec`).

### 4.3 Explicitly Deferred Scope
- Phase 7 (Experience Learning), Phase 8 (Multi-Agent Coordination), CV/screen parsers, continuous ambient eavesdropping.

---

## 5. Current State & Baseline Capability Matrix

| Capability | Component | Status | Empirical Evidence |
|:---|:---|:---:|:---|
| **Voice Capture & VAD** | `stt/recorder.py` | `VERIFIED-INTEGRATION` | Functional in `voice_loop.py`. |
| **Audio Preprocessing** | `stt/preprocess.py` | `VERIFIED-UNIT` | 80 Hz HPF & peak normalization active. |
| **Speech-to-Text (STT)** | `stt/whisper_stt.py` | `VERIFIED-INTEGRATION` | `faster-whisper small` (int8 CPU) inference active. |
| **English TTS (Cloned)** | `tts/adapters/xtts_adapter.py` | `VERIFIED-INTEGRATION` | XTTS-v2 lazy-loads against reference WAV. |
| **Telugu TTS (Neural)** | `tts/adapters/edge_tts_adapter.py` | `VERIFIED-INTEGRATION` | Microsoft Edge Neural TTS (`te-IN-MohanNeural`). |
| **Conversational LLM** | `llm/gemini.py` | `VERIFIED-INTEGRATION` | Gemini 3.8 Flash primary; Ollama fallback. |
| **Session Memory** | `memory/session.py` | `VERIFIED-UNIT` | Sliding window (5 exchanges) summarisation. |
| **Long-Term Memory** | `memory/long_term.py` | `VERIFIED-INTEGRATION` | SQLite & ChromaDB; `test_integration.py` pass. |
| **Tool Routing Engine** | `tools/registry.py` | `VERIFIED-UNIT` | Regex router (p50 = 0.038 ms, N = 1000); tests pass. |
| **OS App Launcher** | `actions/app_launcher.py` | `VERIFIED-INTEGRATION` | 45+ Windows app aliases; `shell=False`. |
| **Alarms & Timers** | `actions/alarm_manager.py` | `VERIFIED-INTEGRATION` | `schtasks.exe`; `test_os_alarms.py` pass. |
| **Contact Resolution** | `contacts/contact_resolver.py` | `VERIFIED-UNIT` | Exact/alias matching; `test_contact_resolver.py` pass. |
| **WhatsApp Automation** | `computer/application_agent.py`| `IMPLEMENTED-UNTESTED`| Blind keystroke prototype; unverified live. |
| **Browser Agent (Web)** | `computer/browser_agent.py` | `IMPLEMENTED-UNTESTED`| Playwright prototype; unverified live. |
| **Executive Brain** | `brain/executive_brain.py` | `VERIFIED-UNIT` | Scaffolding; `test_super_brain.py` pass. |
| **WhatsApp Calling** | `calls/manager.py` | `NOT IMPLEMENTED` | Prototype stubs only; zero audio injection. |
| **Antigravity Automation**| — | `NOT IMPLEMENTED` | Feasibility spike in Phase 3C. |
| **Experience Learning** | `learning/learning_engine.py` | `NOT IMPLEMENTED` | Prototype stub; deferred to Phase 7. |

---

## 6. Functional Requirements

### 6.1 Voice Pipeline & Audio Conditioning
- **FR-001** (*Must | P1 | VERIFIED-INTEGRATION*): Capture audio at 16 kHz mono PCM. Buffer matches capture +-50 ms.
- **FR-002** (*Must | P1 | VERIFIED-UNIT*): Apply 80 Hz Butterworth HPF; normalize peak amplitude to 0.90.
- **FR-003** (*Must | P1 | VERIFIED-UNIT*): Discard non-target languages (`ALLOWED_LANGUAGES = {"en", "te"}`) with spoken error.
- **FR-004** (*Should | P1 | IMPLEMENTED-UNTESTED*): Emit activation/completion chimes. Latency < 15 ms (unmeasured target).
- **FR-004B** (*Must | P1 | IMPLEMENTED-UNTESTED*): Echo suppression: mute input capture during TTS playback.

### 6.2 Task State & Structured Execution
- **FR-005** (*Must | P1 | IMPLEMENTED-UNTESTED*): Assign UUIDv4 `task_id` to every command, propagating through traces.
- **FR-006** (*Must | P1 | IMPLEMENTED-UNTESTED*): Record task outcomes in SQLite `task_outcomes` (no bodies or phones).
- **FR-007** (*Must | P1 | IMPLEMENTED-UNTESTED*): Convert exceptions to `BujjiError` instances with bilingual spoken messages.

### 6.3 Voice-Confirmation & Permission Contract
- **FR-008** (*Must | P1 | IMPLEMENTED-UNTESTED*): Classify tool actions: `SAFE`, `MODERATE`, or `HIGH_IMPACT`. Typing in Antigravity without submit is `MODERATE`; submitting is `HIGH_IMPACT`. Unknown tools default to Deny.
- **FR-009** (*Must | P1 | IMPLEMENTED-UNTESTED*): Formulate confirmations as one short sentence: `"<Action>. Confirm?"` (<= 15 words).
- **FR-010** (*Must | P1 | IMPLEMENTED-UNTESTED*): Accept spoken yes/no with Enter/Esc fallback; default strictly to NO on 5.0 s timeout.
- **FR-011** (*Must | P1 | IMPLEMENTED-UNTESTED*): Classify LLM-drafted text as LLM-composed, requiring spoken read-back and confirmation.

### 6.4 Intent Parsing & Tool Registry
- **FR-012** (*Must | P1 | VERIFIED-UNIT*): Deterministic fast-path regex routing (< 50 ms target; baseline p50 = 0.038 ms in `backend/scripts/benchmark_brain.py`).
- **FR-013** (*Must | P1 | IMPLEMENTED-UNTESTED*): Support romanized Telugu phrasing (*"Notepad theruvu"*).
- **FR-014** (*Must | P1 | IMPLEMENTED-UNTESTED*): Validate tool arguments via Pydantic before permission checks.
- **FR-015** (*Must | P1 | IMPLEMENTED-UNTESTED*): Structured intent parser uses local Ollama as primary; Gemini intent parsing requires `cloud_intent_parsing=true` (no phone numbers/contacts). Gemini remains default chat LLM.

### 6.5 Contact Management & Disambiguation
- **FR-016** (*Must | P2 | IMPLEMENTED-UNTESTED*): Hierarchy: canonical > alias > relationship > fuzzy (prompts disambiguation).
- **FR-017** (*Must | P2 | IMPLEMENTED-UNTESTED*): Validate and store all telephone numbers strictly in E.164 international format.
- **FR-018** (*Must | P2 | IMPLEMENTED-UNTESTED*): Enforce voice confirmation including last 2 digits for first-time recipients.
- **FR-019** (*Must | P2 | IMPLEMENTED-UNTESTED*): In "Bujji" commands, consume wake word first, then evaluate contact alias.

### 6.6 Computer & Browser Automation
- **FR-020** (*Must | P3B | IMPLEMENTED-UNTESTED*): Persistent Chrome instance using dedicated profile across restarts.
- **FR-021** (*Must | P3B | IMPLEMENTED-UNTESTED*): Encapsulate web data into `UntrustedText` as an indirect prompt injection mitigation, blocking arguments to protected tools (effective Phase 3B; does not block every injection form).
- **FR-022** (*Must | P3B | IMPLEMENTED-UNTESTED*): Store web selectors in registry with `verified` boolean defaulting False.
- **FR-023** (*Must | P3C | VERIFIED-INTEGRATION*): Launch desktop apps strictly through allowlisted executables (`shell=False`).

### 6.7 Workflows: Messaging, AI Chat, Search
- **FR-024** (*Must | P4B | IMPLEMENTED-UNTESTED*): Verify pre-send DOM header and text before clicking send on WhatsApp.
- **FR-024B** (*Must | P4B | IMPLEMENTED-UNTESTED*): Send ledger and rate limit: individual messages only, max 10/hr. No bulk/auto.
- **FR-025** (*Must | P4B | IMPLEMENTED-UNTESTED*): Verify post-send delivery ticks or outgoing bubble within 3.0 s.
- **FR-026** (*Must | P4C | IMPLEMENTED-UNTESTED*): Type prompts into Claude/ChatGPT composers without submit unless commanded.
- **FR-027** (*Should | P4C | IMPLEMENTED-UNTESTED*): Navigate directly to parameterized search URLs for YouTube and Google.

### 6.8 Feasibility Spikes (Reports Only)
- **FR-028** (*Should | P3C | NOT IMPLEMENTED*): Feasibility spike evaluating programmatic input to Antigravity IDE (CDP vs UI Automation).
- **FR-029** (*Could | P3C | NOT IMPLEMENTED*): Feasibility spike evaluating WhatsApp Desktop voice calling via Windows UI Automation.

### 6.9 Compound Planning & Orchestration
- **FR-030** (*Should | P5 | IMPLEMENTED-UNTESTED*): Construct sequential linear plans validated against schemas without cycles.
- **FR-031** (*Must | P5 | IMPLEMENTED-UNTESTED*): Evaluate plan permissions upfront; confirm highest risk step.
- **FR-032** (*Must | P5 | IMPLEMENTED-UNTESTED*): Never auto-retry failed side-effect steps of unknown outcome.

---

## 7. Non-Functional Requirements

### 7.1 Latency Targets (Targets, Not Guarantees)
- **NFR-001**: Fast-path regex latency < 50 ms (target: p50 <= 10 ms; baseline p50 = 0.038 ms, p95 = 0.065 ms, N = 1000).
- **NFR-002**: Local structured-intent parsing (Ollama 7b) latency 0.5 to 1.5 s (target).
- **NFR-003**: End-to-end WhatsApp messaging execution 3.0 to 6.0 s (target).
- **NFR-004**: English voice synthesis (XTTS-v2 first chunk) time-to-first-audio < 1.2 s (target).
- **NFR-005**: Telugu neural speech synthesis (Edge-TTS) time-to-first-audio < 800 ms (target).

### 7.2 System Reliability & Resource Budgets
- **NFR-006**: Total runtime resident set size (RSS) of Python backend process <= 2.5 GB target (unmeasured target; baseline ~1.82 GB).
- **NFR-007**: Recover gracefully from external process crashes without crashing voice loop.
- **NFR-008**: SQLite database connections operate with Write-Ahead Logging (`PRAGMA journal_mode=WAL`).

### 7.3 Observability & Privacy-Preserving Logging
- **NFR-009**: Every log entry generated during command handling carries active `[task_id=...]`.
- **NFR-010**: All telephone numbers redacted in logs to show only last 2 digits (`+91 ******10`).
- **NFR-011**: Full message contents and drafted prompt bodies NOT logged at `INFO` level.
- **NFR-012**: API keys, bearer tokens, passwords, and cookies strictly masked by logging filters.

---

## 8. Security and Privacy Requirements

### 8.1 Permission Policy Matrix
- **SAFE (Auto-Execute)**: Local app launch, window focus, system clock queries, battery check, local alarms/timers.
- **MODERATE (Spoken Confirmation)**: Outgoing WhatsApp messages, initiating calls, typing prompts into Claude/ChatGPT/Antigravity without submitting, running tests.
- **HIGH-IMPACT (Strict Confirmation)**: Submitting prompts in Antigravity/Claude/ChatGPT, deleting local files, git reset/push, clearing database stores, arbitrary shell scripts.

### 8.2 Untrusted Content Boundary & Cloud Privacy
- Web content fetched from external domains is treated as hostile `UntrustedText` and never executed directly.
- **Gemini Data Minimization (Decision D3)**: Send only raw utterance and output schema. Never send phone numbers or the contacts memory category to Gemini. Relationships are excluded by default with an explicit config option (`include_relationships_in_cloud`) required to enable them.
- **Network Binding**: Active server binds strictly to `127.0.0.1`. Binding to `0.0.0.0` is forbidden without authentication.

---

## 9. Constraints, Assumptions, and Dependencies

### 9.1 Platform & Runtime Constraints
- OS: Windows 10/11 64-bit (`win32`). Python 3.11.5 in isolated virtual environment (`backend/venv`). DirectSound/WASAPI audio.

### 9.2 Key Software Dependencies
| Dependency | Version Specification | Operational Purpose |
|:---|:---|:---|
| `faster-whisper` | >= 1.0.0 | Local CPU STT inference (int8). |
| `coqui-tts` | >= 0.25.0 | Local XTTS-v2 English voice cloning. |
| `torch`/`torchaudio`| == 2.5.1+cpu | PyTorch CPU runtime pinned. |
| `edge-tts` | >= 6.0.0 | Cloud Telugu neural speech. |
| `google-genai` | Current SDK | Gemini 3.8 Flash API client. |
| `ollama` | >= 0.3.0 | Local LLM client. |
| `fastapi` | >= 0.111.0 | Local REST and WebSocket server. |
| `chromadb` | >= 0.5.0 | Local vector database. |
| `sounddevice` | >= 0.4.6 | Low-latency audio I/O. |
| `pydantic` | 2.13.4 | Schema validation. |

---

## 10. Risk Management

| Risk ID | Risk Description | Likelihood | Impact | Mitigation Strategy | Owner Phase |
|:---|:---|:---:|:---:|:---|:---:|
| **RSK-001** | Web DOM changes break selectors. | High | High | Versioned selector registry with alerts. | Phase 3B/4B |
| **RSK-002** | Anti-bot detects browser automation.| Medium | High | Persistent Chrome profile; no auto-logins. | Phase 3B |
| **RSK-003** | STT misrecognizes contact name. | High | Critical | Voice confirmation; read-back name + digits.| Phase 2 |
| **RSK-004** | Cloud LLM leaks personal data. | Medium | High | Intent parser receives only utterance+schema.| Phase 1 |
| **RSK-005** | Local REST API exposure. | Low | High | Token auth, WebSocket Origin, CORS in Phase 3A; fail-closed secrets in Phase 1. | Phase 3A |
| **RSK-006** | Echo loops from own TTS speech. | High | High | Echo suppression: mute input during TTS playback. | Phase 1 |
| **RSK-007** | LLM hallucinates non-existent tools.| Medium | Low | Pydantic validation on all tool arguments. | Phase 1 |
| **RSK-008** | WhatsApp Desktop calling fails. | High | Medium | Experimental spike; unproven until live test. | Phase 3C |

---

## 11. Verification Strategy & Honesty Taxonomy

### 11.1 Test Taxonomy
- `UNIT`: Isolated unit test in memory (< 100 ms).
- `MOCK`: Multi-module test with mocked system dependencies.
- `INTEGRATION`: Local integration test against real SQLite or local models.
- `LIVE MANUAL`: End-to-end verification involving real hardware or external accounts. **Automated tests NEVER execute real external side effects.**

### 11.2 Honesty Status Labels
1. `IMPLEMENTED-UNTESTED`: Implemented in code but not yet verified by automated test suites.
2. `VERIFIED-UNIT`: Verified passing by isolated unit tests in memory.
3. `VERIFIED-MOCK`: Verified passing with mocked system dependencies.
4. `VERIFIED-INTEGRATION`: Verified passing against real local subsystems.
5. `VERIFIED-LIVE`: Verified passing by manual live test with owner confirmation. Never apply without owner verification.
6. `NOT IMPLEMENTED`: Not yet implemented or planned for future phase.

---

## 12. Engineering Roadmap & Exit Criteria

- **Gate 0: Security Verification & Documentation Reconciliation** — *Completed* (Secret rotation verified NO MATCH, port/process audit, documentation reconciled with decisions D1–D7, 9 baseline suites passing).
- **Phase 1: Core Skeleton, Structured Errors & Safety Gates** — *Completed* (`TaskState`, `BujjiError` hierarchy with bilingual spoken messages, PII logging, `PermissionPolicy`, voice confirmation gate with Enter/Esc fallback, echo suppression, `StructuredToolRegistry`, deterministic fast path, characterization suite, fail-closed secret validation, 100% test pass).
- **Phase 2: Contact Resolution & Recipient Safety** — ONLY contacts and recipient safety (Prompt 2 of Fast-Track Plan v2). Not a comms agent. SQLite contacts outside git tracking, E.164 phone formatting, non-auto-fuzzy matching with spoken disambiguation, "Bujji" contact collision handling, first-time recipient voice confirmation rule (read back contact name + last 2 digits before sending), Gemini memory exclusion list (`contacts` and `relationships` excluded by default, relationships toggleable in config). Exit: Ambiguous contacts prompt operator; first-time recipients require voice confirmation; unit/mock tests pass.
- **Phase 3A: Local API Token Auth & CORS Hardening** — Local API token authentication middleware, WebSocket Origin check, strict localhost CORS. Exit: Unauthorized requests rejected; authenticated local requests succeed.
- **Phase 3B: Browser/Desktop Foundation & UntrustedText** — Dedicated Chrome profile manager, `UntrustedText` boundary wrapper, selector registry with `verified` flag, desktop foundation. Exit: Browser attaches cleanly; unverified selectors reject blind dispatch; untrusted text blocked from protected tools.
- **Phase 3C: Feasibility Spikes** — Desktop agent feasibility spikes: Antigravity IDE control report, WhatsApp Desktop calling feasibility report. Exit: Spike reports delivered; zero unproven claims.
- **Phase 4A: Voice Integration & Audio Pipeline** — Integrated voice loop with wake-word detector, push-to-talk tuning, audio preprocessor pipeline verification, physical microphone buffer muting during TTS speech playback. Exit: Hands-free activation stable; zero audio feedback loops.
- **Phase 4B: Verified WhatsApp Web Messaging** — DOM-verified WhatsApp messaging, send ledger, rate limiter (max 10/hr, individual only, no bulk/auto). Exit: Passing `VERIFIED-LIVE` tests on "Message yourself"; delivery tick verified in DOM.
- **Phase 4C: AI Chat Drafting & Read-Back Workflow** — Gemini prompt drafting, spoken read-back, voice confirmation, Playwright typing into Claude/ChatGPT without submission. Exit: Full read-back enforced; typing verified without auto-submit.
- **Milestone 2 (M2): Agent Runtime** — Compound-task planner & linear DAG, dynamic model router, learning from outcomes (deferred), specialist-agent coordination (deferred). Exit: Multi-step plans execute and recover cleanly with partial progress reporting.




---

## 13. Target Success Metrics

| Metric ID | Description | Target Value | Measurement Method |
|:---|:---|:---:|:---|
| **MET-001** | Fast-path routing latency | < 50 ms (Target) | `backend/scripts/benchmark_brain.py` (baseline p50 = 0.038 ms, < 1 ms in-memory CPU run conditions). |
| **MET-002** | WhatsApp dispatch success | >= 95% (Target) | Over N >= 20 dispatches to "Message yourself". |
| **MET-003** | Confirmation false-positives | 0.0% (Target) | Actions executed without required confirmation. |
| **MET-004** | Telugu STT accuracy | >= 90% (Target) | Recognized Telugu contacts/phrases. |
| **MET-005** | Silent failures | 0 (Target) | All failures audibly reported. |

---

## 14. Open Questions & Document Discrepancies

### 14.1 Open Questions
1. `DECIDED (D2)`: Single operator mode confirmed. Legacy `api/server.py` and PostgreSQL auth retired; family profiles deferred.
2. `DECIDED (D3)`: Never send phone numbers or contacts memory category to Gemini. Relationships excluded by default with explicit config option to enable.
3. `TODO-CONFIRM` (Audio Hardware): Far-field directional microphone array or standard near-field mic?

### 14.2 Document Discrepancies (Repo Code vs Legacy Docs)
- **Primary LLM Provider**: Docs said Ollama-only; repo configures **Gemini API (`gemini-3.8-flash`)** as primary default in `backend/llm/config.py`, with Ollama fallback.
- **Database Engine**: Legacy root references PostgreSQL (`asyncpg`); active backend uses **SQLite** (`data/bujji_memory.db`) and **ChromaDB**.
- **Whisper Model**: `config/settings.py` specifies `medium`; active `backend/voice_loop.py` uses `small` (int8 CPU) for RAM limits.

---

## 15. Glossary & Command Appendix

### 15.1 Glossary
- **Fast Path**: Deterministic regex router (< 50 ms) bypassing LLMs for unambiguous actions.
- **Executive Brain**: Central orchestrator for parsing, plans, and agent dispatch.
- **UntrustedText**: Type wrapper sandboxing web/document data from side-effect tool arguments.
- **LLM-Composed**: Model-generated text requiring spoken read-back and confirmation before send.
- **Spoken Confirmation**: Single-sentence verbal yes/no prompt (Enter/Esc fallback; cancel on silence).

### 15.2 Appendix: 25 Representative Voice Commands

| # | Spoken Utterance | Category | Target Routing | Phase | Status |
|:---:|:---|:---|:---|:---:|:---:|
| 1 | *"Open Notepad"* | App Launch | `launch_app` | P1 | `VERIFIED-INTEGRATION` |
| 2 | *"Launch Calculator"* | App Launch | `launch_app` | P1 | `VERIFIED-INTEGRATION` |
| 3 | *"Set a timer for 10 minutes"* | Timer | `set_timer` | P1 | `VERIFIED-INTEGRATION` |
| 4 | *"Wake me up at 7 AM tomorrow"* | Alarm | `set_alarm` | P1 | `VERIFIED-INTEGRATION` |
| 5 | *"What time is it?"* | System Info | `datetime_tool` | P1 | `VERIFIED-INTEGRATION` |
| 6 | *"How much battery is left?"* | System Info | `battery_tool` | P1 | `VERIFIED-INTEGRATION` |
| 7 | *"What is 25 times 14?"* | Calculation | `calculator_tool` | P1 | `VERIFIED-INTEGRATION` |
| 8 | *"Lock the PC"* | System Action | `lock_screen` | P1 | `VERIFIED-INTEGRATION` |
| 9 | *"Take a screenshot"* | System Action | `take_screenshot` | P1 | `VERIFIED-INTEGRATION` |
| 10 | *"Play Telugu songs on YouTube"* | Media | `play_music` | P1 | `VERIFIED-INTEGRATION` |
| 11 | *"Notepad theruvu"* | Telugu App Launch | `fast_path` | P1 | `IMPLEMENTED-UNTESTED` |
| 12 | *"7 AM ki alarm pettu"* | Telugu Alarm | `fast_path` | P1 | `IMPLEMENTED-UNTESTED` |
| 13 | *"Message Hello to Contact A on WhatsApp"* | Comms | `whatsapp_wf` | P4B | `IMPLEMENTED-UNTESTED` |
| 14 | *"Tell my brother I am running 15 minutes late"*| Comms Alias | `whatsapp_wf` | P4B | `IMPLEMENTED-UNTESTED` |
| 15 | *"Message Contact B hello on WhatsApp"* | Disambiguation | `contacts` | P2 | `IMPLEMENTED-UNTESTED` |
| 16 | *"Call Bujji on WhatsApp"* | Name Collision | `contacts` | P2 | `IMPLEMENTED-UNTESTED` |
| 17 | *"Open Claude and type a prompt about photosynthesis"* | AI Chat Prompt | `chat_prompt_wf` | P4C | `IMPLEMENTED-UNTESTED` |
| 18 | *"Open ChatGPT and type an email requesting leave"* | AI Chat Prompt | `chat_prompt_wf` | P4C | `IMPLEMENTED-UNTESTED` |
| 19 | *"Open ChatGPT and ask it to summarize my notes"* | AI Chat Submit | `chat_prompt_wf` | P4C | `IMPLEMENTED-UNTESTED` |
| 20 | *"Open Antigravity and type a prompt about unit tests"*| IDE Automation | `antigravity_wf` | P3C | `NOT IMPLEMENTED` |
| 21 | *"Call Contact A on WhatsApp"* | Comms Call | `whatsapp_call_wf`| P3C | `NOT IMPLEMENTED` |
| 22 | *"Search Google for Python Playwright docs"* | Web Search | `search_wf` | P4C | `IMPLEMENTED-UNTESTED` |
| 23 | *"Search YouTube for Hindustani classical music"* | Web Search | `search_wf` | P4C | `IMPLEMENTED-UNTESTED` |
| 24 | *"Open ChatGPT, explain recursion, then open VS Code"*| Compound Plan | `planner` | P5 | `IMPLEMENTED-UNTESTED` |
| 25 | *"Explain how quantum computing works"* | Knowledge | `GeminiLLM` | P1 | `VERIFIED-INTEGRATION` |
