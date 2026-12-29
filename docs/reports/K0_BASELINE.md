# K0 Baseline Report — Bujji AI Agent Kernel v2

- **Date:** 2026-12-29
- **Baseline Commit (pre-K0):** `b896675`
- **Hardware:** Windows 10/11 · Intel Core i7-1355U (10C/12T) · 15.7 GB RAM · CPU-only
- **Approval Policy Decision:** **Option B (Balanced Daily Driver)**

---

## 1. Real Latency Baseline (`data/turn_metrics.db`, 76 total rows)

### Recent S1.2–S1.4 Runs (`N=18`, `base` EN int8, `cpu_threads=10`)
| Stage | N | min (ms) | p50 (ms) | p95 (ms) | max (ms) |
|---|---:|---:|---:|---:|---:|
| `endpoint_ms` | 18 | 648.2 | **650.5** | 652.5 | 652.8 |
| `stt_final_ms` | 18 | 700.5 | **903.8** | 1,037.1 | 1,187.7 |
| `route_ms` | 8 | 1.0 | **120.2** | 19,541.9 | 19,541.9 |
| `llm_first_token_ms` (Gemini SSE) | 4 | 815.8 | **1,033.3** | 1,164.8 | 1,164.8 |
| `first_audio_ms` | 15 | 1,962.0 | **3,508.2** | 18,505.9 | 24,120.9 |
| `barge_in_stop_ms` | 2 | 0.2 | **0.2** | 0.3 | 0.3 |
| `total_turn_ms` | 18 | 1,597.1 | **11,645.7** | 25,618.0 | 31,374.1 |

### Recent 50 Non-Zero Completed/Interrupted Turns (Historical Mix: `small` + `base`)
| Stage | N | min (ms) | p50 (ms) | p95 (ms) | max (ms) |
|---|---:|---:|---:|---:|---:|
| `endpoint_ms` | 50 | 648.2 | 651.3 | 971.6 | 972.2 |
| `stt_final_ms` | 50 | 700.5 | 1,139.2 | 2,871.3 | 3,027.8 |
| `route_ms` | 25 | 1.0 | 22.9 | 19,541.9 | 22,061.0 |
| `llm_first_token_ms` | 14 | 671.8 | 1,137.6 | 2,314.2 | 3,631.4 |
| `first_audio_ms` | 40 | 1,098.1 | 3,790.0 | 18,505.9 | 27,188.6 |
| `barge_in_stop_ms` | 6 | 0.2 | 0.3 | 0.4 | 0.4 |
| `total_turn_ms` | 50 | 1,478.7 | 11,127.9 | 35,456.5 | 47,493.0 |

*(Note: `route_ms` p95 of 19.5–22.1 s came from pre-`b896675` WhatsApp double-search retries; `first_audio_ms` includes full turn delay from endpoint.)*

---

## 2. Startup RAM Baseline (from live `bujji.log` `f64b8d1`)
- Python before model load: **316 MB**
- After `faster-whisper base` load: **444 MB**
- After TTS manager init (XTTS lazy, `edge_tts` direct): **468 MB**
- Ready (ChromaDB + SQLite + Vosk + Scheduler + OrbBridge, before LLM/TTS call): **577 MB**

---

## 3. Security Audit Findings Verified in K0
1. **Orb WebSocket (`backend/orb_bridge.py:332`):** Unauthenticated, no `Origin` check, one-way only (`wait_closed()` at line 251). Scheduled for K1 (`BUJJI_ORB_AUTH`).
2. **REST API (`backend/api/main.py`):** No auth middleware; CORS permits `localhost:3000`, `localhost:5173`, `127.0.0.1:8000`, `10.0.2.2:8000` (including `DELETE /api/history/*`, `DELETE /api/sessions/*`).
3. **Unprotected side-effect paths:** `tools/registry.py:220` (`tool.handler(user_text)` with no pre-dispatch guard), `autonomous_os_tool.py`, `agent_swarm_tool.py`, `brain_tool.py`, `call_tool.py` (only confirms non-canonical), `action_tool.py` (executes before confirmation), `smart_fallback.py`. Scheduled for `guard.py` hook in K1 (`BUJJI_KERNEL_GUARD`).
4. **Raw phone log lines FIXED in K0:** Masked digits with `mask_phone_number()` in `backend/calls/desktop_uia_driver.py` (`_maybe_learn_phone_from_element`) and `backend/tools/call_tool.py`. Added regression test in `test_phase_s1_realtime.py`.

---

## 4. K0 Hygiene Changes
- Removed **16** untracked root `scratch_*.png` debug screenshots (`0` remaining).
- Added [AGENT_KERNEL.md](file:///D:/AI_Bujji/Bujji_AI/docs/AGENT_KERNEL.md) with Decision B and exact repo seams.
- Kept `BUJJI_S1_STREAMING=false`, `CONTINUOUS_MODE=false`, mother's voice untouched, and zero project-code deletions.
- Note: `docs/reports/Bujji_AI_Complete_Architecture_and_System_Design.{docx,pdf}` remain untracked local exports (not pushed unless requested).
