# Phase 1 Manual Smoke Test Runbook

This runbook guides verification of Bujji Phase 1 capabilities before starting Phase 2.
Run these 12 commands with `bujji_core_enabled=false` (Baseline) and then with `bujji_core_enabled=true` (Phase 1 Core Engine).

---

## Configuration Setup

### Run A: Flag OFF (Baseline)
In `config/settings.py` (or shell environment):
```python
bujji_core_enabled = False
cloud_intent_parsing = False
```
Command to run live loop or test harness:
```powershell
backend\venv\Scripts\python.exe backend\voice_loop.py
```

### Run B: Flag ON (Phase 1 Core Engine)
In `config/settings.py` (or shell environment):
```python
bujji_core_enabled = True
cloud_intent_parsing = False
```
Or set in PowerShell:
```powershell
$env:BUJJI_CORE_ENABLED = "true"
backend\venv\Scripts\python.exe backend\voice_loop.py
```

---

## 12 Smoke Test Commands & Verification Matrix

Record your findings in the **Actual Result** column.

| # | Spoken / Text Command | Category | Flag OFF Expected Outcome | Flag ON Expected Outcome | Actual Result (OFF / ON) | Pass / Fail |
|---|----------------------|----------|---------------------------|--------------------------|--------------------------|-------------|
| 1 | `what time is it` | System Time | Handled by legacy `datetime_tool` via regex keyword | Matched by `FastPathParser` (`system.time`), executed via `StructuredToolRegistry` with `DateTimeArgs` | [ ] / [ ] | [ ] |
| 2 | `ippudu time entha` | Romanised Telugu Time | Unrecognized by legacy regex, falls through to LLM | Matched by `FastPathParser` (`system.time`), executed via `StructuredToolRegistry` with zero LLM latency | [ ] / [ ] | [ ] |
| 3 | `today's date` | System Date | Handled by legacy `datetime_tool` | Matched by `FastPathParser` (`system.date`), returns current formatted date | [ ] / [ ] | [ ] |
| 4 | `battery status` | Hardware Battery | Handled by legacy `battery_tool` | Matched by `FastPathParser` (`system.battery`), returns battery level & charging state | [ ] / [ ] | [ ] |
| 5 | `volume up` | Volume Up | Dispatched to `action_engine` / `volume_tool` | Matched by `FastPathParser` (`device.volume`, action: up), permission verified as SAFE, volume stepped up | [ ] / [ ] | [ ] |
| 6 | `sound penchu` | Romanised Telugu Volume | Falls through to LLM (unrecognized) | Matched by `FastPathParser` (`device.volume`, action: up), volume stepped up immediately | [ ] / [ ] | [ ] |
| 7 | `set volume to 50` | Volume Set | Dispatched to `volume_tool` | Matched by `FastPathParser` (`device.volume`, level: 50), validated by `VolumeArgs`, volume set to 50% | [ ] / [ ] | [ ] |
| 8 | `open notepad` | App Launcher | Dispatched to `actions.app_launcher` | Matched by `FastPathParser` (`desktop.open`, app: notepad), permission verified, launched via safe process | [ ] / [ ] | [ ] |
| 9 | `notepad open cheyyi` | Romanised Telugu App | Falls through to LLM | Matched by `FastPathParser` (`desktop.open`, app: notepad), launched via safe process | [ ] / [ ] | [ ] |
| 10| `open whatsapp` | Desktop Messaging App | Dispatched to legacy action engine | Matched by `FastPathParser` (`desktop.open`, app: whatsapp), permission evaluated, launched | [ ] / [ ] | [ ] |
| 11| `stop` | System Stop / Cancel | Unhandled or fallthrough | Matched by `FastPathParser` (`system.stop`), stops active speaking and audio playback | [ ] / [ ] | [ ] |
| 12| `explain how black holes work` | Conversational Knowledge (Unmatched) | Handled by conversational LLM | `FastPathParser` returns `NO_MATCH` (confidence 0.0), structured intent returns fallback, falls through cleanly to conversational LLM without crashing | [ ] / [ ] | [ ] |

---

## Verification Criteria Checklist

Before signing off Phase 1, ensure:
- [ ] No unhandled exceptions or stack traces in terminal during execution.
- [ ] No telephone numbers or full quoted messages appear in terminal logs or `data/task_outcomes.db`.
- [ ] When Ollama is offline and `cloud_intent_parsing` is `False`, Command #12 falls through cleanly to knowledge generation rather than crashing.
- [ ] All 12 commands execute with appropriate voice feedback or console logs.
