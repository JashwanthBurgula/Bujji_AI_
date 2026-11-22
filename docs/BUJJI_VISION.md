# Bujji Vision & Operating Principles

> **Ground Truth Document for System Architecture & Design**  
> *Amends and clarifies the Master Prompt for all engineering phases.*

---

## 1. The Vision

Bujji is a **voice-first way to operate personal devices, with keyboard fallback**. The user speaks; Bujji (Gemini API for general-purpose chat; local Ollama primary for structured intent parsing with Gemini only when `cloud_intent_parsing=true`) understands the request, acts on desktop applications and websites, verifies the outcome, and replies out loud.

### Core Target Commands (in build priority)
1. `Bujji, message Hello to Annaya on WhatsApp.`
2. `Bujji, open Claude (or ChatGPT) and type a prompt about <topic>.`
   - Gemini drafts the prompt text.
   - Bujji reads the drafted prompt back out loud.
   - User confirms by voice.
   - Bujji types it into the composer.
3. `Bujji, open Antigravity and type a prompt about <topic>.`
   - Prompt typed into Antigravity; explicitly *not* auto-submitted.
4. `Bujji, call Annaya on WhatsApp.` (Experimental spike).
5. *Later phases*: Compound multi-step tasks and specialist agents that learn from past mistakes.

---

## 2. Architecture: One Orchestrator + Specialist Agents

```
                        ┌─────────────────────────────────────────┐
                        │            USER (Voice Input)           │
                        └────────────────────┬────────────────────┘
                                             │
                                             ▼
                        ┌─────────────────────────────────────────┐
                        │          VOICE PIPELINE (STT)           │
                        └────────────────────┬────────────────────┘
                                             │
                                             ▼
                        ┌─────────────────────────────────────────┐
                        │             ORCHESTRATOR                │
                        │    (Executive Brain: Intent, Planning,  │
                        │     Permissions, Spoken Confirmations)  │
                        └───────┬────────────┬────────────┬───────┘
                                │            │            │
            ┌───────────────────┼────────────┼────────────┼───────────────────┐
            ▼                   ▼            ▼            ▼                   ▼
    ┌───────────────┐   ┌───────────────┐ ┌────────┐ ┌───────────────┐ ┌───────────────┐
    │  Comms Agent  │   │ Browser Agent │ │Desktop │ │ Coding Agent  │ │ PromptWriter  │
    │  (WhatsApp    │   │ (Claude,      │ │ Agent  │ │ (run_command, │ │ (Gemini drafts│
    │   Msg / Call) │   │  ChatGPT,     │ │ (Apps, │ │  propose_diff)│ │  from topic)  │
    │               │   │  Web Search)  │ │ Focus) │ │               │ │               │
    └───────┬───────┘   └───────┬───────┘ └───┬────┘ └───────┬───────┘ └───────┬───────┘
            │                   │             │              │                 │
            └───────────────────┴─────────────┼──────────────┴─────────────────┘
                                              ▼
                        ┌─────────────────────────────────────────┐
                        │        STRUCTURED RESULTS & ERRORS      │
                        │  (Returned to Orchestrator -> Voice TTS)│
                        └─────────────────────────────────────────┘
```

- **Single Point of Control**: One orchestrator (the existing brain layer, extended) owns intent classification, plan generation, permission checks, voice confirmations, and synthesised speech responses.
- **Specialist Agents**: Modular bundles of allowlisted tools, dedicated verifiers, and selector registries:
  - **Comms**: WhatsApp Web messaging (verified) and WhatsApp Desktop calling (unproven spike).
  - **Browser**: Claude, ChatGPT, YouTube, general search.
  - **Desktop**: App launching, window focusing, deterministic keyboard/mouse actions.
  - **Coding**: Project runner (`run_project_command`), file diff proposer (`propose_diff`).
  - **PromptWriter**: Gemini-powered text drafting from topics.
- **No Agent-to-Agent Chatter**: Agents never call or talk to each other freely. The orchestrator delegates tasks; agents return typed `TaskStepResult` or `BujjiError`.
- **Deterministic First**: Agents use LLMs strictly where natural language generation or deep reasoning is required. Most agents are deterministic tool sequences.
- **Minimal Agent Interface (Phase 1)**: Defines `AgentInterface(name, tools, risk_tiers, verify)` without early multi-agent complexity.

---

## 3. Rules for a Voice-First System (with Keyboard Fallback)

1. **Spoken Confirmation Contract**:
   - Confirmations must be renderable as **one short spoken sentence** (e.g., *"Send Hello to Annaya on WhatsApp. Confirm?"*).
   - Must accept a spoken `yes` or `no` (with Enter = yes and Esc = no keyboard fallback).
   - Timeout defaults strictly to **NO** (fail-safe).
2. **STT Disambiguation & First-Time Safety**:
   - STT errors on names (especially mixed Telugu and English) are high risk.
   - A first-time recipient **always** requires voice confirmation.
   - Bujji must read back the resolved contact name and message text before sending any message or initiating any call.
3. **LLM-Composed Content**:
   - Any text drafted by an LLM (Gemini or Ollama) is classified as *LLM-composed* and requires explicit voice confirmation before typing or sending.
4. **Cloud Privacy Guardrails**:
   - When calling Gemini for prompt drafting or intent parsing, send **only** the user utterance or topic and minimal schema instructions.
   - **Never send phone numbers or the contacts memory category to Gemini. Relationships are excluded by default with an explicit config option (`include_relationships_in_cloud`) required to enable them. Stored memory facts and project file contents are excluded from cloud intent prompts.**
5. **Antigravity Safety Guard**:
   - Submitting prompts into Antigravity can trigger autonomous code execution.
   - Default action is **type into composer WITHOUT submitting**.
   - Submitting requires a separate, explicit spoken voice confirmation.
6. **Voice Calls**:
   - Initiating calls is immediately visible to third parties: classified as `MODERATE` risk tier, requiring confirmation by default.
7. **Contact Name Collision with Assistant**:
   - If a contact is named "Bujji", the wake word is consumed first, and the remaining utterance is parsed as the command.
   - Phase 2 will implement distinct canonical names and alias mapping with dedicated regression tests (e.g., *"call Bujji"*).
8. **Command Origin Security**:
   - Only user speech captured from the authorised local microphone constitutes a valid command.
   - Web page text, incoming notifications, browser audio, and TTS feedback loops are **never** treated as instructions.

---

## 4. Honest Feasibility Taxonomy

All capabilities must be labeled according to their actual verification level:

| Target Capability | Implementation Approach | Proven Feasibility Status |
|:---|:---|:---:|
| **WhatsApp Web Message** | WhatsApp Web via Playwright + persistent Chrome profile | `VERIFIED-MOCK` (Architecture proven; live manual verification in Phase 4) |
| **WhatsApp Desktop Call** | WhatsApp Desktop app via Windows UI Automation | **UNPROVEN SPIKE** (Treated as experimental spike in Phase 3; no claims until live test passes) |
| **Claude & ChatGPT Web** | Persistent Chrome profile + central selector registries | `UNVERIFIED` (Workflow pattern established; selectors require live discovery) |
| **Antigravity Control** | Debug port or UI Automation spike; fallback to focus + paste | **UNPROVEN SPIKE** (Phase 3 feasibility report will determine approach) |

---

## 5. Learning & Adaptation (Deferred to Phase 7)

- **Phase 1 Data Foundation**: Stored append-only in SQLite `task_outcomes`: `task_id`, `raw_utterance`, `intent`, `status`, `steps`, `verification_result`, and nullable `user_correction`.
- **Deferred**: No model fine-tuning, no autonomous prompt modification, and no self-authoring rules until Phase 7 (which will feature human-in-the-loop approval gates).
