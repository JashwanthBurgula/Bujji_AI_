# P1.6 STT Benchmark — Bujji AI (Ears)

## Status
**Benchmark skipped by owner decision (2026-12-25).**
No benchmark numbers are invented or claimed here.

## Scope Decision (2026-12-25)
- **Active scope:** English-first (`BUJJI_LANGUAGE=en`) in Jashwanth's mother's recorded voice (preserved untouched, additive changes only, local voice samples gitignored).
- **Default STT model:** `BUJJI_WHISPER_MODEL=small` (`int8` CPU) with English command vocabulary biasing via `config/stt_vocab.json` and `backend/stt/vocab.py`.
- **Telugu paths:** Preserved as-is in the codebase; not optimized or gated in this phase.
- **100-command recording set:** `evals/voice/manifest.jsonl`, `record_set.py`, `record_eval.bat`, and `benchmark_stt.py` remain committed and ready if the owner decides to run the benchmark later.

## Hardware & Method (if run later)
- **Laptop CPU:** 13th Gen Intel(R) Core(TM) i7-1355U (10 cores / 12 logical processors)
- **RAM:** 15.7 GB
- **Compute mode:** `cpu`, `compute_type=int8`, explicit `--threads` (default `min(8, os.cpu_count()) = 8`)
- **Warm measurement:** each model runs a 1-second silent warmup pass **before** timing; load time and warmup are **excluded** from `p50`/`p95` latencies.

## Exact Metric Definitions (if run later)
- **Command accuracy % (strict — NO fuzzy pass):** Percentage of utterances where the deterministically extracted `(intent, target)` pair from the STT transcript **exactly matches** `(expected_intent, expected_target)` in `evals/voice/manifest.jsonl` after lowercasing, punctuation stripping, and whitespace collapsing. No fuzzy string similarity is allowed.
- **Word Error Rate (WER %):** Reported **separately** from command accuracy: `(sum of word-level Levenshtein edits) / (total reference words) * 100`.
- **EN % / TE/CS %:** Command accuracy computed separately on the 40 English prompts (`en_*`) vs the 60 Telugu + code-switch prompts (`te_*`, `cs_*`).
- **Peak RSS RAM (MB):** Process resident set size measured via `psutil.Process().memory_info().rss`.

## Recorded Benchmark Results
*Skipped by owner decision — no measurements recorded.*

| Model | Threads | N | Cmd Acc % | EN % | TE/CS % | WER % | p50 (ms) | p95 (ms) | Peak RAM (MB) | Gates |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| `base` | — | 0 | *skipped by owner decision* | — | — | — | — | — | — | — |
| `small` *(default)* | — | 0 | *skipped by owner decision* | — | — | — | — | — | — | — |
| `medium` | — | 0 | *skipped by owner decision* | — | — | — | — | — | — | — |
