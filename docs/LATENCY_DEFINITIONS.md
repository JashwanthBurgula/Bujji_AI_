# Latency Stage Definitions — Bujji AI

Every timing recorded in SQLite (`data/turn_metrics.db`, table `turn_latency_metrics`) uses `time.perf_counter()` monotonic clocks so intervals are immune to wall-clock adjustments.

## Stage Definitions

| Stage column | Start event (`t0`) | End event (`t1`) | Target (laptop live) | Notes |
| --- | --- | --- | --- | --- |
| `first_partial_ms` | Streaming STT session started | First non-empty partial transcript emitted (also pushed to Orb live pill) | `< 300 ms` | Populated when a streaming partial engine (e.g. Vosk) is active. |
| `endpoint_ms` | Last detected speech frame (`last_speech_ended_monotonic`) via Silero VAD ONNX (`EnergyVAD` fallback) | Recording finalized (`last_finalized_monotonic`) | `~silence_duration_s` (+0.6s grace after EN/TE connectors `and`/`mariyu`/`kani`) | **Does NOT include** idle wait before speech or the user's speaking duration. |
| `stt_final_ms` | Recording finalized | Final transcript returned by STT (before confidence gate) | `< 600 ms` p50 target (P1.6) | Includes audio preprocessing, vocab-biased Whisper decoding, and excludes warmup pass. |
| `route_ms` | Transcript accepted by confidence gate | Priority tool router finished | `< 5 ms` (fast path `0.038 ms` p50) | Zero LLM wait for deterministic commands. |
| `llm_first_token_ms` | Transcript accepted (when LLM path runs) | Reply text ready (or first streamed token) | `< 1500 ms` | `0.0 ms` when handled by deterministic fast-path tool or confidence gate. |
| `first_audio_ms` | Endpoint finalized (`last_finalized_monotonic`) | First audible audio sample written to output stream | **`< 2500 ms` p50** | End-to-end perceived wait from user finishing speaking to hearing Bujji start replying. Includes STT + route/LLM + sentence-1 TTS synthesis. |
| `barge_in_stop_ms` | Barge-in speech detected (`LiveBargeInMonitor.detected_monotonic`) | Synthesis queue drained and output stream aborted | **`< 300 ms`** | Covers interrupts during **both** synthesis and playback. |
| `total_turn_ms` | Endpoint finalized (`last_finalized_monotonic`) | Turn completed or interrupted | Measured | Crashed, empty, and zero-duration `session_closed:*` records are excluded from `p50`/`p95` summaries and counted in `excluded_turns`. |

## Inspecting Measured Percentiles

```powershell
cd D:\AI_Bujji\Bujji_AI\backend
.\venv\Scripts\python.exe -m voice.metrics_store --limit 50
```

Add `--json` for machine-readable output.
