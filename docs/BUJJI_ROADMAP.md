# Bujji Adapted Engineering Roadmap (Phases 0.5 to 8)

> **Principle**: Incremental, verified upgrades inside `D:\AI_Bujji\Bujji_AI\backend`. Every phase sits behind a single feature flag (`BUJJI_SUPER_BRAIN_ENABLED=1`, default `true`, or `0` to disable completely and restore Phase 0 behavior), preserves all 9 existing test suites, and stops for explicit user approval (`APPROVED: Phase N`).

---

## Architecture Scaffolding Reconciliation Table

| Module Directory | Current Status | Imported in Live Path? | Existing Tests? | Roadmap Decision & Rationale |
|:---|:---|:---:|:---:|:---|
| `backend/brain/` | Real code (`executive_brain`, `intent_engine`, `planner`, `task_state`, `model_router`) | **YES** (`brain_tool.py` priority 30 in ToolRouter) | **YES** (`test_super_brain.py`) | **Extend in Phase 1**: Add voice-confirmation contract, `AgentInterface`, and typed errors; reuse existing orchestration without creating duplicate structures. |
| `backend/computer/` | Mixed real/stubs (`computer_agent`, `windows_agent`, `browser_agent`, `application_agent`, `vision_fallback`) | Indirect (instantiated by `ExecutiveBrain`) | **YES** (mocked in `test_super_brain.py`) | **Leave alone in Phase 1; replace/refactor in Phase 3 & 4**: Replace blind keystrokes in `application_agent` with persistent Chrome DOM-verified workflows. |
| `backend/contacts/` | Real code (`contact_resolver`, `models`) | Indirect (instantiated by `ExecutiveBrain`) | **YES** (`test_contact_resolver.py` 5/5 passed) | **Leave alone in Phase 1; extend in Phase 2**: Add strict E.164 validation, non-auto-fuzzy match rules, and 'Bujji' alias collision resolution. |
| `backend/intent/` | Real code (`parser` rule-based `ActionIntent`) | **YES** (`action_tool.py` priority 25 in ToolRouter) | **YES** (`test_actions.py`, `test_device_actions_fastpath.py`) | **Leave alone in Phase 1**: Serves as baseline fast-path. Characterization tests record its behavior before adding `StructuredIntentParser` alongside. |
| `backend/verification/` | Prototype/stub (`verifier`, `critic`) | **NO** (not wired into live loop) | **NO** (partially mocked) | **Leave alone in Phase 1; adapt in Phase 3 & 4**: Wire DOM snapshot verification into specialist agent workflows. |
| `backend/learning/` | Prototype/stub (`learning_engine`) | **NO** (completely unused) | **NO** | **Leave alone completely (Deferred to Phase 7)**: Do not touch, do not wire into live path. Only store raw task data in Phase 1. |
| `backend/calls/` | Prototype (`manager`, `models`, `adapters`) | **NO** (not wired into live loop) | Minimal mock in `test_actions.py` | **Leave alone in Phase 1; evaluate in Phase 3 spike**: Treat as experimental spike for WhatsApp Desktop calls. |

---

## Complete Phase Roadmap

### Phase 0: Repository Audit (Read-Only) — ✅ COMPLETE
- Documented current architecture, LLM call sites, latency baselines, and safety findings in `docs/reports/phase-0-report.md`.

### Phase 0.5: Baseline Commit & Scaffolding Reconciliation — ✅ COMPLETE
- **Branch**: `baseline-pre-phase-1`
- Clean working tree established via 3 explicit commits: (1) backend source, config, requirements, and secure settings; (2) baseline test suites; (3) legacy root memory package removal.
- `.gitignore` hardened for databases, personal data, browser profiles, audio samples, and scratch files.
- Hardcoded secrets removed from `config/settings.py` and safely moved to `backend/.env`.
- Full 9-suite regression harness passing 100% (`74.35s`).
- Ground truth vision and principles codified in `docs/BUJJI_VISION.md`.

---

### Phase 1: Core Skeleton, Structured Errors & Safety Gates — ✅ COMPLETE
- **Branch**: `phase-1-impl`
- **Delivered**:
  1. `backend/core/errors.py`: Typed `ErrorCode` enum and `BujjiError` hierarchy with bilingual spoken explanations (English & Telugu).
  2. `backend/brain/task_state.py`: Reconciled single source of truth for task lifecycle and `TaskOutcomeStore` in SQLite with privacy masking (`sanitize_for_storage`).
  3. `backend/core/logger.py` & `backend/security/redaction.py`: Task-ID filter and PII redaction filter.
  4. `config/permissions.json` & `backend/security/permissions.py`: Risk tiers (`SAFE`, `MODERATE`, `HIGH_IMPACT`) and fail-closed secret validation.
  5. `backend/security/confirmation.py`: Voice confirmation gate ($\le 15$ words), bilingual responses, Enter/Esc keyboard fallback, echo suppression context.
  6. `backend/core/agent_interface.py`: Minimal `AgentInterface` contract and `EchoTestAgent`.
  7. `backend/tools/registry.py`: `StructuredToolRegistry` enforcing existence -> Pydantic validation -> permission check -> handler.
  8. `backend/intent/parser.py`: Deterministic fast path (<50 ms target) supporting English, romanized Telugu, and mixed phrasing.
  9. `backend/intent/structured_parser.py`: Structured parser with local Ollama primary and Gemini cloud fallback gated by `cloud_intent_parsing`.
  10. Characterization test suite (36 samples) and baseline tests passing 100%.

---

### Phase 2: Contact Resolution & Recipient Safety (Active)
- **Scope**: ONLY contacts and recipient safety (Prompt 2 of Fast-Track Plan v2). It is not a comms agent.
- **Branch**: `phase-2-contacts`
- **Risk Rating**: **LOW-MEDIUM**
- **Core Deliverables**:
  - Local contacts store in SQLite outside git tracking (`data/contacts.db`).
  - Strict E.164 phone number validation (`+91...`).
  - Resolution hierarchy: (1) exact canonical name -> (2) exact alias -> (3) unique relationship -> (4) fuzzy match (returns `AMBIGUOUS` with candidates, **never** auto-resolves).
  - First-time recipient voice confirmation rule: read back resolved contact name and masked phone (`******10`) before dispatch.
  - **"Bujji" Contact Collision Rule**: Consume wake word first; remaining utterance parsed as command. Distinct canonical name with "Bujji" as alias; regression test for *"call Bujji"*.
  - **Gemini Memory Exclusion**: `gemini_excluded_memory_categories` defaults to `contacts` AND `relationships`. Relationships can be switched on in config.

---

### Phase 3A: Local API Token Auth & CORS Hardening
- **Branch**: `phase-3a-api-auth`
- **Risk Rating**: **LOW**
- **Core Deliverables**:
  - Local API token authentication middleware on REST and WebSocket endpoints.
  - WebSocket Origin header validation.
  - Strict localhost CORS enforcement.

---

### Phase 3B: Browser/Desktop Foundation & UntrustedText
- **Branch**: `phase-3b-browser-desktop`
- **Risk Rating**: **MEDIUM**
- **Core Deliverables**:
  - Persistent Chrome session manager with external user profile (`channel="chrome"`).
  - `UntrustedText` security wrapper blocking web page contents from protected tool arguments.
  - Centralized selector registry with `verified: bool` flags (`UNVERIFIED` by default).
  - Desktop foundation: app launch, focus window, deterministic typing (`shell=False`).

---

### Phase 3C: Desktop Agent Feasibility Spikes
- **Branch**: `phase-3c-spikes`
- **Risk Rating**: **LOW** (Spike & Report only)
- **Core Deliverables**:
  - **Feasibility Spike 1: Antigravity Control Report**: Test debug port vs UI Automation; document feasibility in written report. Fallback: focus window + clipboard paste.
  - **Feasibility Spike 2: WhatsApp Desktop Call Report**: Test Windows UI Automation against WhatsApp Desktop; document whether reliable calling is possible without manual intervention.

---

### Phase 4A: Voice Integration & Audio Pipeline
- **Branch**: `phase-4a-voice`
- **Risk Rating**: **MEDIUM**
- **Core Deliverables**:
  - Integrated voice loop with wake-word detector, push-to-talk tuning.
  - Hardware microphone buffer muting during active TTS speech playback to eliminate acoustic feedback.
  - Audio preprocessor pipeline verification.

---

### Phase 4B: Verified WhatsApp Web Messaging
- **Branch**: `phase-4b-whatsapp`
- **Risk Rating**: **MEDIUM-HIGH**
- **Core Deliverables**:
  - **WhatsApp Web Message Workflow**: Pre-send DOM snapshot -> send -> post-send outgoing message + header verification.
  - Rate limiting (max 10/hr, individual user-initiated only, no bulk/auto).
  - Live test validation on "Message yourself" (`VERIFIED-LIVE`).

---

### Phase 4C: AI Chat Drafting & Read-Back Workflow
- **Branch**: `phase-4c-ai-chat`
- **Risk Rating**: **MEDIUM**
- **Core Deliverables**:
  - Gemini drafts prompt text from user topic.
  - Bujji reads drafted prompt back out loud.
  - User confirms by voice.
  - Typed into composer (Claude / ChatGPT / Antigravity); submit *only* on explicit instruction (*"ask it"* vs *"type this"*).
  - Web search deterministic navigation (YouTube & Google).

---

### Milestone 2 (M2): Agent Runtime
- **Branch**: `m2-agent-runtime`
- **Risk Rating**: **MEDIUM**
- **Core Deliverables**:
  - **Compound-Task Planner & Linear DAG**: Multi-step plan generation with upfront permission checks, bounded retries (max 2), tainted data guard.
  - **Dynamic Model Router**: Declarative `models.json` registry, dynamic Ollama/Gemini router based on latency and privacy.
  - **Learning from Outcomes (Deferred)**: Experience log analysis over `task_outcomes` and user corrections with human-in-the-loop approval.
  - **Specialist-Agent Coordination (Deferred)**: Multi-agent task handoffs orchestrated strictly through central orchestrator.
