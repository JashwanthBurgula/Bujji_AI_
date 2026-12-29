# Bujji AI — Threat Model (K1)

> **Scope:** Local-first Windows voice assistant (`6951b6c` + K1 Agent Kernel scaffolding).  
> **Flags default OFF:** `BUJJI_KERNEL=false`, `BUJJI_KERNEL_GUARD=false`, `BUJJI_ORB_AUTH=false`.

## 1. Assets Protected
1. Operator's files, OS commands, installed software, git history, and workspace secrets.
2. External communications (WhatsApp messages/calls, future Gmail/Calendar writes).
3. Financial / irreversible actions (`pay`, `buy`, `transfer`, `delete`, `format`, `shutdown`).
4. Privacy of screen contents, contacts, and mother's voice samples (stay local, never committed or logged).

## 2. Trust Boundaries
- **Trusted:** Operator's final transcript (for non-`HIGH_IMPACT`), Orb click / physical hotkey (`action_hash`-bound), verified local `data/contacts.db` (`confirmed_recipients` ledger).
- **Untrusted:** Email bodies, web pages, DOM/UIA text, screen OCR, attachments, third-party MCP tool descriptions, inbound VoIP caller IDs, unauthenticated localhost web tabs.

## 3. Verified Pre-K1 Attack Paths & K1 Mitigations

| Attack Path (Verified at `6951b6c`) | Risk | K1 Mitigation | Flag |
|---|---|---|---|
| `ToolRouter._safe_call()` invokes handlers with zero policy check (`backend/tools/registry.py:220`) | `HIGH_IMPACT` action runs on misheard/injected input | Standalone fail-closed `kernel_bridge/guard.py` reading `config/tool_policy.json` | `BUJJI_KERNEL_GUARD` |
| `smart_fallback.py` / `action_tool.py` bypass `ToolRouter` | Direct WhatsApp send/call or OS action | Routed through `check_tool_guard()` before dispatch | `BUJJI_KERNEL_GUARD` |
| `remote_companion.py` loose substring caller match → `tool_router.route()` + `planner_agent` | Caller-ID spoof triggers OS/shell/comms | Guard forces `channel="remote_call"` → read-only (`DENY` all non-`SAFE`) | `BUJJI_KERNEL_GUARD` |
| Confidence gate `>= 0.75` runs `_DESTRUCTIVE_RE` without click | Clearly heard wrong `"delete"` / speaker echo runs | `HIGH_IMPACT` always requires unexpired single-use `action_hash` Orb click/hotkey | `BUJJI_KERNEL_GUARD` |
| Untrusted text from web/mail/screen reaches planner args | Indirect prompt injection | `Provenance` + `security.untrusted_text.UntrustedText` escalates sensitive untrusted args to `HIGH_IMPACT` with warning | `BUJJI_KERNEL_GUARD` |
| `orb_bridge.py` (`127.0.0.1:8765`) unauthenticated, no `Origin` check | Any local webpage/process connects or sends fake approvals | Per-launch CSPRNG token (`hmac.compare_digest`), strict `Origin` allowlist, typed inbound allowlist | `BUJJI_ORB_AUTH` |
| HTML/JS injection inside Approval Card target/summary | Arbitrary code in Electron window | Dedicated window with `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`, CSP `default-src 'none'`, `textContent`-only | `BUJJI_ORB_AUTH` |
| Crash mid-execution causes duplicate send/write | Double WhatsApp/email send | Unified WAL SQLite `outbox` with idempotency key; boot recovery transitions `EXECUTING`/`VERIFYING` → `NEEDS_RECONCILE` | `BUJJI_KERNEL` |
| Kernel process dies or hangs | Guard bypassed if guard calls kernel | `guard.py` has zero dependency on kernel IPC; fails closed on error or missing approval | `BUJJI_KERNEL_GUARD` |

## 4. Tracked Follow-Ups (Outside K1, Before Any Remote/LAN Exposure)
- `backend/api/main.py` (port `8000`): currently has zero auth middleware; `POST /api/chat` and `WS /ws/voice/{session_id}` call `tool_router.route(text)`. Add bearer token middleware before exposing beyond trusted loopback.
- `backend/tools/copilot_tool.py:94`: uses `subprocess.Popen(args, shell=True)`. Replace with resolved `code.cmd` path and `shell=False` in K6.
- `backend/calls/remote_companion.py`: tighten caller-ID check from substring to exact normalized match even when guard is off.
- Gemini free-tier privacy router (paid/local for personal mail & screen text) lands in K4 with Model Gateway.
