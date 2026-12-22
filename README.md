# Bujji AI

[![CI](https://github.com/JashwanthBurgula/Bujji_AI_/actions/workflows/ci.yml/badge.svg)](https://github.com/JashwanthBurgula/Bujji_AI_/actions/workflows/ci.yml)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](https://www.python.org/downloads/release/python-3110/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**A local-first, voice-operated personal AI assistant for Windows — in English and Telugu.**

Bujji listens, understands, acts on your computer, and speaks back. Common commands (open apps, set alarms, control media, check battery) run through deterministic fast paths that bypass the LLM entirely; open-ended conversation and complex tasks route to a local Ollama model or Google Gemini. A specialist-agent layer handles desktop control, browser workflows, messaging, and coding tasks — with permission tiers and spoken confirmation before external side effects.

<!-- TODO: add demo GIF -->
> **Demo:** *Coming soon — voice command → desktop action → spoken reply.*

---

## Why Bujji?

Most voice assistants are cloud API wrappers. Bujji is built on six engineering principles:

- **Local-first** — audio capture, DSP, speech-to-text, deterministic routing, and memory execute on your machine. Cloud calls are the exception, not the default.
- **Deterministic fast paths** — common actions match regex intents in sub-millisecond time instead of waiting on an LLM round-trip.
- **Verified actions** — workflows check DOM state, chat headers, process handles, or filesystem attributes before reporting success. No "done" on invocation alone.
- **Permission tiers** — actions are classified `SAFE`, `MODERATE`, or `HIGH_IMPACT`; external side effects and destructive operations require spoken confirmation (`backend/security/permissions.py`).
- **Cloud data minimisation** — when a cloud LLM is used, contact/relationship categories are excluded from context (`config/settings.py`), phone numbers are masked, and logs pass through `PIIRedactionFilter`.
- **Untrusted-content boundary** — web and document text is isolated to block indirect prompt injection (`backend/computer/browser_primitives.py`).

---

## Features

### Voice pipeline
- Offline wake-word detection (`--wake`, Vosk Indian English acoustic model), hotkey (`Ctrl+B`), or push-to-talk (`--push-to-talk`)
- 16 kHz capture with pre-roll/tail buffers and audio preprocessing
- Faster-Whisper (`small`, int8, CPU) speech-to-text, restricted to English and Telugu (`auto`, `en`, `te`)
- Phonetic ASR normalizer (`backend/brain/wake_normalizer.py`) repairing common Indian-English misrecognitions
- Hybrid TTS: Coqui XTTS-v2 voice cloning for English and Edge neural TTS (`te-IN-ShrutiNeural`) for Telugu

### Brain & agents
- Priority `ToolRouter` with regex dispatch (zero LLM overhead for known intents)
- `ExecutiveBrain` orchestrator and `AgentCoordinator` dispatching across specialist agents in `backend/agents/`:
  - `CompanionAgent`, `LaptopControlAgent`, `WebSearchAgent`, `LifestyleBookingAgent`, `CodeForgeAgent`, plus autonomous OS planning (`backend/brain/planner_agent.py`) and WhatsApp telephony (`backend/calls/`)
- LLM provider factory supporting local Ollama (`qwen2.5:7b`) or Google Gemini (with multi-key rotation in `backend/llm/api_pool.py`)
- Language policy enforced across STT and prompt layers

### Memory
- Rolling session memory with automatic overflow summarisation
- Long-term memory in SQLite (`data/bujji_memory.db`) + ChromaDB vector search
- Gated memory extraction with regex fallback
- Reminders, alarms, and timers persisted in SQLite and mirrored to Windows Task Scheduler

### Desktop control
- App launching (`shell=False`, allowlisted paths + Start Menu discovery)
- Browser automation via Playwright with a persistent profile
- WhatsApp Desktop messaging (verified chat header + focused composer check, fail-closed) and calling pipeline
- Media controls, volume, clipboard, screenshots, notifications, and window control
- Electron orb overlay UI (`orb/`) and VS Code companion extension (`vscode-extension/`)

### Safety
- Three-tier permission policy (`SAFE` / `MODERATE` / `HIGH_IMPACT`) with fail-closed secret checks
- `PIIRedactionFilter` masking phone numbers, API keys, bearer/JWT tokens, and message bodies at `INFO` level
- Non-auto-resolving contact resolution (prefix/substring and fuzzy matches always ask for confirmation)
- Typed error hierarchy (`BujjiError`) so failures are surfaced clearly instead of swallowed silently

---

## Architecture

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
        Gemini["Google Gemini"]
        EdgeTTS["Edge Neural TTS (te-IN)"]
    end

    User -->|"Push-to-Talk / Wake"| Mic -->|"16 kHz PCM"| VoiceLoop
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

Full architecture and risk analysis: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) · Engineering trade-offs: [docs/DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md)

---

## Benchmarks

Measured on CPU, in-memory dispatch (`backend/scripts/benchmark_brain.py`, recorded in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)):

| Path | p50 latency |
| :--- | :---: |
| Regex intent parsing (fast path) | **0.038 ms** |
| Tool registry dispatch | **0.056 ms** |

Common device commands never wait on an LLM round-trip.

---

## Tech stack

| Layer | Technology |
| :--- | :--- |
| Language | Python 3.11, TypeScript (VS Code extension), JavaScript (Electron orb) |
| STT | Faster-Whisper, Vosk, Silero VAD, openWakeWord |
| TTS | Coqui XTTS-v2, Edge TTS |
| LLM | Ollama (`qwen2.5:7b`), Google Gemini |
| Memory | SQLite, ChromaDB, sentence-transformers |
| API | FastAPI, Uvicorn, WebSockets |
| Automation | Playwright, pywinauto, pyautogui, Windows Task Scheduler |
| Testing | pytest (37 test modules in `backend/tests/`) |

---

## Quickstart

> **Windows 10/11 only.** Bujji uses Windows APIs (`pywin32`, `pywinauto`, `schtasks.exe`, WASAPI) by design.

**Prerequisites:** Windows 10/11, Python 3.11 (added to `PATH`), optional Node.js 18+ for the Electron orb, optional Ollama for offline LLM inference.

```powershell
git clone https://github.com/JashwanthBurgula/Bujji_AI_.git
cd Bujji_AI_
python -m venv backend\venv
backend\venv\Scripts\activate
pip install -r requirements.txt
pip install -r requirements-dev.txt       # optional: pytest + ruff for testing/linting
copy backend\.env.example backend\.env   # edit backend\.env with your settings
python backend\run.py --help
```

### Run modes (`backend/run.py`)

```powershell
python backend\run.py                     # default: Ctrl+B hotkey voice loop
python backend\run.py --push-to-talk      # press Enter to start/stop recording
python backend\run.py --wake              # hands-free Vosk "Bujji" wake word + Orb bridge
python backend\run.py --serve             # FastAPI HTTP/WebSocket server on 127.0.0.1:8000
python backend\run.py --lang te           # force Telugu (auto | en | te)
python backend\run.py --model qwen2.5:3b  # smaller local Ollama model for lower RAM
```

### Key configuration (`backend/.env`)

See [backend/.env.example](backend/.env.example) for the complete annotated template.

| Variable | Purpose |
| :--- | :--- |
| `LLM_PROVIDER` | `ollama` (local, default privacy) or `gemini` (cloud) |
| `OLLAMA_MODEL` | Local Ollama model name (default `qwen2.5:7b`) |
| `GEMINI_API_KEY` | Only needed when `LLM_PROVIDER=gemini` |
| `BUJJI_LANGUAGE` | `auto` (English + Telugu), `en`, or `te` |
| `BUJJI_ENV` | `dev` or `production` (strict secret validation) |

---

## Project structure

```text
backend/
  run.py            # canonical CLI entry point
  voice_loop.py     # capture → STT → route → TTS loop
  stt/ tts/         # speech pipeline (Faster-Whisper, Vosk, XTTS, Edge TTS)
  brain/ agents/    # ExecutiveBrain + specialist agents
  tools/            # priority ToolRouter + fast-path tools
  actions/          # Windows action engine & Task Scheduler alarms
  computer/         # desktop, browser (Playwright), and WhatsApp workflows
  contacts/         # contact resolution & recipient safety ledger
  memory/           # session + SQLite/ChromaDB long-term memory, reminders
  llm/              # provider factory (Ollama / Gemini + key pool)
  security/         # permission policy, voice confirmation, PII redaction
  api/              # FastAPI REST + WebSocket endpoints
  tests/            # pytest suites
config/             # settings, permissions, relationship terms, selectors
docs/               # architecture, roadmap, phase reports
orb/                # Electron overlay UI
vscode-extension/   # VS Code companion extension
scripts/            # installer & autostart scripts
```

*Note:* Root `api/`, `core/`, `database/`, and `frontend/` are retired legacy v1/v2 directories kept temporarily for compatibility — see the `LEGACY.md` file inside each.

---

## Testing

Run the test suites from the repository root with both the root and `backend/` on `PYTHONPATH`:

```powershell
$env:PYTHONPATH="$PWD;$PWD\backend"
$env:BUJJI_TEST_MODE="1"
$env:BUJJI_DISABLE_OS_SCHEDULER="1"
backend\venv\Scripts\pytest.exe backend\tests --ignore=backend\tests\test_all_suites.py --ignore=backend\tests\test_real_world_acceptance.py
```

Suites cover the agent swarm, tool-router characterisation, scheduler safety regressions, contact resolution, PII redaction, permission policy, WhatsApp call/send safety, and runtime gap checks.

---

## Status & roadmap

Bujji is developed in documented phases (see [docs/reports/](docs/reports/) and [docs/BUJJI_ROADMAP.md](docs/BUJJI_ROADMAP.md)):

- **LIVE (verified unit/mock/integration):** voice loop & fast-path routing, SQLite + ChromaDB memory, OS alarm/timer scheduling, permission policy & PII redaction, non-auto-fuzzy contact resolution, multi-key Gemini pool, fail-closed WhatsApp chat header guard.
- **IN PROGRESS / PLANNED:** live-verified WhatsApp Web DOM messaging (`Phase 4B`), AI chat drafting & read-back (`Phase 4C`), learning loop (`Phase 7`), and recording a full end-to-end demo GIF.

---

## Author

**Jashwanth Burugula** — final-year B.Tech, AI & ML (2027) · Hyderabad  
[GitHub](https://github.com/JashwanthBurgula) · [LinkedIn](https://www.linkedin.com/in/jashwanth-burgula)

## Licence

This project is licensed under the [MIT License](LICENSE).
