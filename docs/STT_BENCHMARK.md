# P1.6 STT Benchmark — Bujji AI (Ears)

## Status
**Pending Jashwanth's recorded 100-command WAV set (`evals/voice/audio/`).**
No benchmark numbers are invented here. Once recorded, run `evals/voice/benchmark_stt.py` and paste the measured table below to lock `BUJJI_WHISPER_MODEL`.

## Hardware & Method
- **Laptop CPU:** 13th Gen Intel(R) Core(TM) i7-1355U (10 cores / 12 logical processors)
- **RAM:** 15.7 GB
- **Compute mode:** `cpu`, `compute_type=int8`
- **CPU threads:** explicit (`--threads`, default `min(8, os.cpu_count()) = 8`)
- **Warm measurement:** each model runs a 1-second silent warmup pass **before** timing; model load time and warmup pass are **excluded** from `p50`/`p95` latencies.
- **Models compared (default):** `base`, `small`, `medium` *(all cached locally in `~/.cache/huggingface/hub`; `distil-large-v3` is English-only and excluded from the default bilingual table — pass `--models distil-large-v3` separately for EN-only contrast).*
- **Vocabulary biasing:** `config/stt_vocab.json` via `backend/stt/vocab.py` (`initial_prompt` + `hotwords`, including `Bujji`, `ByteSentinel`, `AiVideozz`, `Hyderabad`, `YouTube`, and Telugu command lexicon `ippudu`, `entha`, `cheyyi`, `aapu`, `cheppu`).

## Exact Metric Definitions
- **Command accuracy % (strict — NO fuzzy pass):** Percentage of utterances where the deterministically extracted `(intent, target)` pair from the STT transcript **exactly matches** `(expected_intent, expected_target)` in `evals/voice/manifest.jsonl` after lowercasing, punctuation stripping, and whitespace collapsing. No fuzzy string similarity is allowed.
- **Word Error Rate (WER %):** Reported **separately** from command accuracy: `(sum of word-level Levenshtein edits) / (total reference words) * 100`.
- **EN % / TE/CS %:** Command accuracy computed separately on the 40 English prompts (`en_*`) vs the 60 Telugu + code-switch prompts (`te_*`, `cs_*`).
- **STT final latency (`p50`/`p95` ms):** Monotonic wall time from `model.transcribe(...)` entry to final segment text assembled.
- **Peak RSS RAM (MB):** Process resident set size measured via `psutil.Process().memory_info().rss`.

## Acceptance Gates
- Overall command accuracy **`>= 95.0%`** on Jashwanth's 100-command set.
- Telugu + code-switch subset accuracy **`>= 90.0%`**.
- STT final latency **`p50 < 600 ms`** on laptop CPU.
- **Trade-off rule:** If `small` or `medium` wins accuracy but `p50 >= 600 ms`, **report the trade-off table and STOP for Jashwanth's decision** — never silently fall back to `base`.

## Recorded Benchmark Results
*To be populated after running:*

```powershell
cd D:\AI_Bujji\Bujji_AI
backend\venv\Scripts\python.exe evals\voice\benchmark_stt.py --models base,small,medium --threads 8 --json evals\voice\audio\benchmark_results.json
```

| Model | Threads | N | Cmd Acc % | EN % | TE/CS % | WER % | p50 (ms) | p95 (ms) | Peak RAM (MB) | Gates |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| *(pending recording)* | — | — | — | — | — | — | — | — | — | — |

## Winner Justification
*(To be completed once real measurements are recorded above.)*
