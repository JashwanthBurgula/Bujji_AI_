# Phase 2 Architecture Mapping & Test Integrity Note

> **Document Status**: Complete & Verified  
> **Target Branch**: `phase-2-contacts`  
> **Python Interpreter**: `backend/venv/Scripts/python.exe` (Python 3.11.5, pytest 9.1.1)

---

## 1. Contacts & Recipient Safety Architecture

Phase 2 implements the identity, relationship, and recipient safety layer for Bujji. It is strictly scoped to contact models, resolver safety, and privacy boundaries. It does not implement a comms agent or send real messages/calls.

```
[User Utterance] "Bujji, message Annaya" / "Bujji, call Bujji"
      │
      ▼
[Wake Word Stripping] strip_wake_word()
      │ (Consumes leading 'Bujji' without colliding with target contact name)
      ▼
[Target Query] "Annaya" / "Bujji" / "my brother"
      │
      ▼
ContactResolver.resolve(query)
      │
      ├──> Step 1: Exact Canonical Match
      │     └── c.canonical_name.lower() == query -> MATCH (canonical)
      │
      ├──> Step 2: Relationship Match (Kinship terms: brother, mother, father, etc.)
      │     ├── Single match -> MATCH (relationship)
      │     └── Multiple matches -> AMBIGUOUS (candidates populated, asks clarification)
      │
      ├──> Step 3: Exact Alias Match
      │     ├── Single match -> MATCH (alias)
      │     └── Multiple matches -> AMBIGUOUS (candidates populated, asks clarification)
      │
      ├──> Step 4: Prefix / Substring Match
      │     ├── Single match -> MATCH (prefix)
      │     └── Multiple matches -> AMBIGUOUS (candidates populated, asks clarification)
      │
      ├──> Step 5: Fuzzy Match (difflib cutoff >= 0.7)
      │     └── NEVER AUTO-RESOLVES -> AMBIGUOUS (candidates populated, asks clarification)
      │
      └──> Step 6: Not Found
            └── NOT_FOUND (clarification question returned)
```

---

## 2. Key Components & Implementation Details

### 2.1 Contact Model & E.164 Phone Normalization (`backend/contacts/models.py`)
- **Strict E.164 Format**: Enforces `^\+[1-9]\d{6,14}$`.
- **Normalization Rules**:
  - 10-digit Indian numbers (`9876543210`) -> `+919876543210`.
  - 11-digit numbers with leading zero (`09876543210`) -> `+919876543210`.
  - Punctuation stripped: spaces, hyphens, brackets, dots.
  - Fail-closed validation: Invalid strings, short numbers, or illegal characters raise `ValueError`.
- **Safe Error Reporting**: Exception messages mask phone numbers (`+91 ******10`) and never print raw unmasked numbers to logs or console.
- **Privacy Masking**: `mask_phone_number()` formats any number as `+91 ******10`, revealing only country code and the last 2 digits.
- **Recipient Verification Tracking**: Tracks `first_seen_at`, `verified_at`, and `send_count`.
  - `is_first_time_recipient()` returns `True` when `send_count == 0` or `verified_at is None`.
  - `mark_sent()` increments `send_count` and updates `verified_at`.

### 2.2 Dual Persistence & Resolver (`backend/contacts/contact_resolver.py`)
- **SQLite Primary Storage**: Default storage is `data/contacts.db` using WAL mode (`PRAGMA journal_mode=WAL;`).
  - Table schema: `contacts` (canonical_name PRIMARY KEY, phone, aliases, relationship, whatsapp_available, email, notes, first_seen_at, verified_at, send_count).
  - Indexed by `relationship` for fast kinship lookup.
- **Legacy JSON Fallback**: If initialized with a `.json` storage path, operates in JSON mode to maintain backward compatibility with legacy tests.
- **Wake Word Collision**: `strip_wake_word("Bujji, call Bujji")` cleanly consumes the leading wake word, returning `(True, "call Bujji")`, enabling contacts named "Bujji" to resolve without infinite loops or wake-word conflicts.
- **First-Time Confirmation Prompt**:
  - `format_recipient_confirmation_prompt()` generates a single-sentence voice prompt guaranteed $\le 15$ words.
  - First-time recipients: `"First-time recipient <Name> at <+91 ******10>. Confirm send?"`
  - Returning recipients: `"Confirm send message to <Name>?"`

### 2.3 Gemini Privacy Exclusion List (`config/settings.py`, `backend/memory/long_term.py`)
- **Decision D3 & ADR-008 Compliance**:
  - `settings.gemini_excluded_memory_categories = ["contacts", "relationships"]`
  - `settings.include_relationships_in_cloud: bool = False` (default)
- **Runtime Filtering**:
  - `LongTermMemory.load_context()` strips all memories matching `excluded_categories` before injecting context into LLM prompts.
  - When `include_relationships_in_cloud` is explicitly enabled by the operator, `relationships` is included while `contacts` remains strictly excluded.

---

## 3. Baseline Test Integrity Note

### 3.1 Disclosed Test Count & Suite Composition
The project maintains a 9-suite regression harness invoked via `backend/tests/test_all_suites.py`. While pytest reports 9 top-level suite items, an inspection of the underlying scripts reveals **220 real underlying tests and assertions**:

| Baseline Suite File | Execution Mode | Real Underlying Test/Assertion Count | Key Areas Exercised |
|:---|:---:|:---:|:---|
| `test_actions.py` | Standalone assertion script | 55 assertions | App launching, action router, system commands |
| `test_integration.py` | Standalone assertion script | 32 tests | End-to-end intent to action routing |
| `test_music_intent.py` | Standalone assertion script | 34 tests | Music query parsing and YouTube matching |
| `test_notifications.py` | Standalone assertion script | 7 tests | Toast notification dispatch and fallbacks |
| `test_os_alarms.py` | Standalone assertion script | 19 tests | Alarm scheduling and time parsing |
| `test_scheduler.py` | Standalone assertion script | 54 tests | Task scheduling, recurrence, cancellation |
| `test_contact_resolver.py` | Pytest test file | 5 tests | Contact resolution, canonical, alias, ambiguous |
| `test_super_brain.py` | Pytest test file | 8 tests | Multi-turn brain execution, recovery, compound |
| `test_device_actions_fastpath.py` | Pytest test file | 6 tests | Fast-path system volume, brightness, date/time |
| **Total** | — | **220 underlying tests** | Complete legacy baseline coverage |

### 3.2 Historical Side Effects vs. Current Sandboxing
In earlier revisions of the codebase, running the test suites generated real OS side effects:
1. **Windows Scheduled Tasks**: `test_os_alarms.py` and `test_scheduler.py` previously executed real `schtasks.exe /create` commands, creating real Windows alarms under `BujjiAlarm_*`.
2. **WinRT Notifications**: `test_notifications.py` triggered real Windows desktop Toast notifications via WinRT APIs.
3. **Application Launches**: `test_actions.py` called real `os.startfile` and `subprocess.Popen` invocations.
4. **File System Pollution**: Direct writes into the live `data/` directory.

**Current Test Sandboxing & Leak Guards**:
- **Zero Modifications to Baseline Files**: In strict compliance with instructions, **none** of the nine original test files were edited.
- **Session-Scoped Scheduled Task Leak Guard**: Added `scheduled_task_leak_guard` in `backend/tests/conftest.py`. It inspects `schtasks.exe /query /fo csv /nh` before and after test sessions and will fail the session if any new scheduled task starting with `Bujji` is created.
- **Baseline Verification**: Running `test_all_suites.py` produced 9/9 passed in 47.25s with **zero** scheduled task leaks. Existing scheduled tasks (`BujjiAlarm_5`) remained unchanged.
