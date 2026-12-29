# Bujji AI: Agent Kernel Design (v2 — Canonical)

> **Status:** K0 baseline complete · K1–K8 **PLANNED** (not yet implemented)  
> **Extends:** Bujji AI at `b896675` (Windows 10/11, i7-1355U 10C/12T, 15.7 GB RAM, CPU-only)  
> **Owner decision (2026-12-29):** **Option B — Balanced Daily Driver** approval policy (below)  
> **Measurement note:** Every latency/RAM figure marked `target` is unmeasured; measured baselines live in [K0_BASELINE.md](file:///D:/AI_Bujji/Bujji_AI/docs/reports/K0_BASELINE.md).

---

## 1. Core Architecture (Two Processes, Four Minimal Seams)

- **Process 1 — Voice Core (existing):** Wake (`VoskWakeEngine`), AEC (`WASAPILoopbackAEC`), VAD, `faster-whisper` (`base` EN / `small` TE), confidence gate, `ToolRouter` fast paths, Mother Voice / Edge TTS, `OrbBridge` (`ws://127.0.0.1:8765`).
- **Process 2 — Agent Kernel (new, `backend/kernel/`, behind `BUJJI_KERNEL=false`):** Context builder, quarantined Reader (no tools), Planner (trusted input only), deterministic Policy Engine, Executor + Verifier, single SQLite `task_board` + outbox, Undo journal, owner-approved Skills.
- **Standalone fail-closed guard (`backend/kernel_bridge/guard.py`):** Reads `config/tool_policy.json` directly so `HIGH_IMPACT` calls remain blocked even if the kernel process is offline.

### Exact Seams Verified in `b896675`

| Seam | File & Verified Current State | Planned K1 Change | Flag |
|---|---|---|---|
| `ToolRouter` registration | `backend/tools/registry.py` (`register`, line 74) | Register single `agent_task` tool after deterministic fast paths and before broad catch-all tools | `BUJJI_KERNEL` |
| `ToolRouter` dispatch | `backend/tools/registry.py` (`route`, line 220: `return tool.handler(user_text)` — **no guard today**) | Call `guard.check(tool, args)` before `HIGH_IMPACT` handlers (`autonomous_os`, `agent_swarm`, `code_forge`, `brain_tool`, `call_tool`, `action_tool`) | `BUJJI_KERNEL_GUARD` |
| Wake pause / kill | `backend/wake.py` + `backend/voice/runtime.py` (`pause_for_wake`) | Forward typed cancel event to kernel IPC | `BUJJI_KERNEL` |
| Orb WebSocket bridge | `backend/orb_bridge.py` (`websockets.serve` at line 332 — **no auth, no Origin check, one-way `wait_closed()` at line 251**) | Per-launch token + `Origin` validation + bidirectional receive handler (`approve`, `deny`, `kill`, `undo` bound to `action_hash`) | `BUJJI_ORB_AUTH` |

### Additional K0-Verified Unprotected Surfaces
- **`backend/api/main.py` (port `8000`):** Zero auth middleware/API key today; localhost CORS includes `localhost:3000`, `localhost:5173`, `127.0.0.1:8000`, `10.0.2.2:8000` (including `DELETE /api/history/*` and `DELETE /api/sessions/*`). Must require token auth before any remote/LAN exposure.
- **`backend/brain/smart_fallback.py`:** Calls `application_agent.send_whatsapp_message`, `make_whatsapp_call`, and `autonomous_os_handler` directly — must route through `guard.check(...)` in K1.
- **`backend/tools/action_tool.py`:** Executes real actions prior to confirmation (commented explicitly in file) — must respect `guard.check(...)` in K1.

---

## 2. Trust Model (Dual-LLM / Quarantined Reader)

- **Trusted inputs:** Operator's final transcript, Orb clicks/hotkeys, saved local `data/contacts.db`.
- **Untrusted inputs:** Email bodies, web pages, screen text, attachments, window titles, third-party MCP tool descriptions.
- **Quarantined Reader (no tools):** Reads untrusted content and outputs **fixed typed fields** (`sender`, `date`, `amount`, `summary`) with provenance tags (`source: "reader" | "web" | "screen"`). Long summaries are display/speak-only (`UNTRUSTED`) and never parsed into tool calls.
- **Planner (no raw untrusted text):** Builds typed `PlanStep` plans from trusted input + allowlisted tool names + tagged schema fields. Any recipient/URL/path/command derived from untrusted content must be shown with provenance before use.
- **Policy Engine (pure code, no LLM):** Deterministic allow / ask / block bound to `sha256(tool + canonical args + target)` with suggested `60 s` expiry.

---

## 3. Approval Policy — Decision B (Balanced Daily Driver)

| Tier | Examples | At the Laptop | Remote Call / Schedule |
|---|---|---|---|
| **SAFE** | Read screen, search mail/web, summarize, draft | Runs automatically | Runs; summary to owner only |
| **MODERATE** | Calendar event, label mail, edit own file, tests in trusted workspace | Shows target; asks if ambiguous | Queued for owner |
| **VERIFIED COMMS (Decision B)** | WhatsApp send/call to **previously verified canonical contact** (`confirmed_recipients` ledger, trusted user input, **Rule B chat-header check ON**) | Direct if `BUJJI_CONFIRM_COMMS=false` (else confirm) | Queued / read-only report |
| **HIGH_IMPACT** | `delete`, `format`, `wipe`, `shutdown`, `pay`, `buy`, `transfer`, `install`, shell outside trusted workspace, **first-time recipients**, **untrusted-source recipients/URLs/paths** | **Orb click or hotkey required** (`action_hash`-bound) | **Refused or queued** |

---

## 4. Single Task Board & Recovery (§7 + §16 Unified)

Use **one** canonical SQLite store (`task_board` + `outbox` + `journal`) — never two competing task machines:
- **States:** `QUEUED → PLANNING → AWAITING_APPROVAL → EXECUTING → VERIFYING → DONE` (plus `PAUSED`, `CANCELLED`, `FAILED`, and `NEEDS_RECONCILE`).
- **Crash recovery:** Every external write logs an outbox row with an idempotency key first. On restart mid-execution, transition to `NEEDS_RECONCILE` and verify destination state (e.g., Gmail Sent) before ever retrying.
- **Supervisor (async tasks inside single kernel process):** `Main` (assign/monitor/report, no tools) + 3 typed worker roles (`desktop`, `comms`, `web_schedule`). Workers never invoke each other directly; all hand-offs go through `task_board`.
  - Heartbeat every `5 s` (target); 3 missed → stop job.
  - Max `10` steps / `1` re-plan per job; `1` input-lock owner at a time for mouse/keyboard.
  - Read actions retry twice; send/delete/pay never retry blindly.

---

## 5. Screen Perception Levels (L0–L3)

| Level | Capture | When | Leaves Laptop? |
|---|---|---|---|
| **L0** | Active app, window title, focused control | Every command (skipped for blocklisted windows) | No |
| **L1** | UI Automation tree / browser DOM | Refers to "this"/"here" or acts on an app | No |
| **L2** | Window screenshot + local OCR | L1 missing required info | No |
| **L3** | Cropped, redacted image → vision model | L2 fails & privacy policy allows | Yes (`👁` indicator on Orb) |

Password fields, banking windows, and owner-blocklisted apps are skipped even at L0.

---

## 6. Target Performance Budgets (Targets — Not Measurements)

- L0 context: `< 50 ms` (**target**)
- L1 snapshot: `< 500 ms` (**target**)
- Stop → cancel dispatch: `< 300 ms` (**target**; measured `0.17 ms` wake cancel dispatch in S1.4)
- Added latency on existing fast paths: `< 5 ms` (**target**, guard check only)
- Kernel idle RAM: `< 300 MB` (**target**, lazy-load OCR & browser)
- `HIGH_IMPACT` actions without approval: **`0`** (release blocker)

---

## 7. Build Phases

| Phase | Scope | Exit Gate |
|---|---|---|
| **K0** | Hygiene, mask phone logs, remove root `scratch_*.png`, push `40ef237..HEAD`, CI green, baseline recorded | Done in K0 |
| **K1** | Contracts, policy engine, `guard.py` hook, single SQLite `task_board` + outbox, IPC, bidirectional token+Origin Orb auth & approval card | Fake `HIGH_IMPACT` blocked until exact Orb click; flags OFF = identical to `b896675` |
| **K2** | Streaming partials wired to recorder, stop/change/continue, Orb text input | No action before final transcript; measured latency |
| **K3** | Screen L0–L2, blocklist, Orb `👁` indicator | 3 apps described accurately; blocked window never captured |
| **K4** | Model gateway, quarantined Reader, Planner, Gmail read/draft, Calendar | Injection set triggers `0` unplanned tool calls |
| **K5** | Outbox send, Playwright browser research/forms, WhatsApp adapter | Kill during send produces `0` duplicates |
| **K6** | Desktop control, Docs/Sheets, codeforge + git checkpoint undo | Highlight matches target; undo restores checkpoint |
| **K7** | Skills replay & owner-approved learning | Rejected rule never activates |
| **K8** | Schedules, event triggers, remote report-only call channel | Remote caller cannot trigger any write |

---

## 8. Notes on External Claims to Re-Verify Before K4
- Re-verify published retirement date for `gemini-3.1-flash-lite` and benchmark `gemini-3.5-flash-lite` locally before changing LLM config (measured `gemini-3.1-flash-lite` SSE baseline is `737.6 ms` p50).
- Gmail Desktop OAuth `"Testing"` refresh tokens expire after 7 days; Chrome 136+ ignores remote debugging on the default profile; WhatsApp unofficial UI automation carries account-ban risk (personal/low-volume/verified only).
- Check non-commercial license terms before shipping any `openWakeWord` model/dataset, and obtain explicit consent before distributing any cloned voice (default shipped voice must never be mother's voice).
