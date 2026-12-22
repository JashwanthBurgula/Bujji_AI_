# Bujji AI — Key Design Decisions

This document records the core engineering trade-offs behind Bujji AI, drawn directly from [docs/ARCHITECTURE.md](ARCHITECTURE.md), [docs/BUJJI_ROADMAP.md](BUJJI_ROADMAP.md), and phase reports in [docs/reports/](reports/).

---

## 1. Regex fast-paths before LLM routing

**Decision:** Incoming utterances are evaluated by deterministic regex matchers (`ToolRegistry` priority queue and `IntentEngine`) *before* any local or cloud LLM call.

**Why:**
- Common desktop actions (`open Notepad`, `what time is it`, `check battery`, `play music`, `set timer`) do not require generative reasoning.
- Calling an LLM adds hundreds of milliseconds to seconds of latency, costs API quota, and introduces non-deterministic parsing errors.
- Measured baseline (`backend/scripts/benchmark_brain.py`, recorded in `docs/ARCHITECTURE.md`):
  - Fast-path regex intent parsing: **p50 = 0.038 ms**
  - Tool registry dispatch: **p50 = 0.056 ms**

**Trade-off:** Regex patterns require maintenance for new phrasings and phonetic ASR slips (addressed with `backend/brain/wake_normalizer.py` and the `SmartActionFallback` layer only when deterministic routing does not match).

---

## 2. Local-first architecture (Decision D2)

**Decision:** Audio capture, DSP, Faster-Whisper STT, deterministic routing, SQLite long-term memory (`data/bujji_memory.db`), ChromaDB vector search, and offline wake-word detection run locally on the operator's Windows workstation.

**Why:**
- Continuous microphone audio should never stream to external cloud servers.
- Local SQLite avoids operating a separate PostgreSQL daemon for a single-operator workstation. Accordingly, `api/server.py` and PostgreSQL auth were formally retired (Decision D2 in `docs/reports/gate-0-report.md`).
- When a cloud LLM (`gemini`) is enabled, `config/settings.py` defaults to excluding `contacts` and `relationships` from cloud prompt context (`gemini_excluded_memory_categories`).

**Trade-off:** CPU inference (Faster-Whisper `small` int8, optional Ollama `qwen2.5:7b` / `3b`) consumes local RAM and CPU. Users can lower memory footprint with `--model qwen2.5:3b --num-ctx 1024`.

---

## 3. Three-tier permission policy & fail-closed checks

**Decision:** Tool actions are classified into `SAFE`, `MODERATE`, and `HIGH_IMPACT` tiers in `config/permissions.json` and enforced by `backend/security/permissions.py`. Unknown actions fail closed (`DENY`).

**Why:**
- A voice assistant that executes arbitrary shell commands or messages contacts on a misheard syllable is unsafe.
- Context elevation matters: drafting text in an IDE/chat is `MODERATE`, while submitting it (`submit=True`) elevates to `HIGH_IMPACT`.
- Production secret validation (`validate_startup_secrets` / `validate_auth_secrets`) fails closed if placeholder or empty values are present when `BUJJI_ENV=production`.

**Trade-off:** Adds an extra confirmation turn for external side effects (`MODERATE` / `HIGH_IMPACT`), keeping routine `SAFE` commands instant.

---

## 4. What failed and what changed (from audit & phase reports)

| Early Issue / Finding | Root Cause | Change Made |
| :--- | :--- | :--- |
| **Blind WhatsApp sends** (`phase-0-report.md`) | `application_agent.py` used fixed `sleep` + `Ctrl+F` → `Down` → `Enter` without checking which chat had focus, and marked `verified=True` if the window existed. | Removed blind fallback; required UIA chat header verification (`verify_chat_header`) and focused composer check (never Search box) before pressing `Enter`. Fail closed if unverified. |
| **Fuzzy contact auto-resolution** (`BUJJI_CURRENT_ARCHITECTURE.md` §10) | Single substring/fuzzy matches auto-resolved, risking messages to the wrong person. | Enforced strict hierarchy in `backend/contacts/contact_resolver.py`: exact canonical → exact alias → unique relationship → suggestions only (`resolved=False, status="ambiguous"`). |
| **PII & message bodies in logs** (`phase-0-report.md`) | Raw phone numbers, `whatsapp://send?...&text=...` URIs, and message bodies were logged at `INFO`. | Enhanced `backend/security/redaction.py` (`PIIRedactionFilter`), wired it + `TaskIDFilter` into `backend/voice_loop.py`, and masked phone/URI/body logs in `application_agent.py` and `contact_resolver.py`. |
| **Hardcoded defaults & leaked dump** (`gate-0-report.md`, repo audit) | `config/settings.py` carried placeholder DB URL and JWT/admin defaults; `whatsapp_uia_dump.txt` and `@AutomationLog.txt` were tracked in git; 3.36 GB model weights blocked pushes. | Cleared credential defaults from `config/settings.py`, hardened `.gitignore`, deleted tracked logs/dumps/`tools_OLD/`, moved model files out of git history. |
| **Eager import blocking `--help`** (Phase 4 smoke check) | `backend/run.py` imported `voice_loop` before parsing CLI flags, crashing in a bare venv on missing `dotenv`. | Lazy-imported `voice_loop` inside the execution branches so `python backend/run.py --help` runs instantaneously in any Python 3.11 environment. |
