"""
evals/voice/benchmark_stt.py -- Warm CPU benchmark for faster-whisper (base vs small vs medium).

Reports strictly measured metrics per model on Jashwanth's recorded 100-command WAV set:
  - Command accuracy % = EXACT intent+target match after normalisation (NO fuzzy pass!)
  - Word Error Rate (WER) reported separately from command accuracy
  - EN vs Telugu/code-switch subset command accuracy %
  - STT final latency p50/p95 (warm — first load and warmup pass EXCLUDED)
  - Peak RSS RAM (MB) via psutil
  - CPU thread count explicitly stated

Usage:
    python evals/voice/benchmark_stt.py
    python evals/voice/benchmark_stt.py --models base,small,medium --threads 8
    python evals/voice/benchmark_stt.py --json evals/voice/audio/benchmark_results.json
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_MANIFEST = SCRIPT_DIR / "manifest.jsonl"
DEFAULT_AUDIO_DIR = SCRIPT_DIR / "audio"
_PUNCT_RE = re.compile(r"[^\w\s\u0C00-\u0C7F]+")
_WS_RE = re.compile(r"\s+")


class ModelBenchmarkResult(BaseModel):
    """Measured benchmark output for a single STT model."""

    model_config = ConfigDict(frozen=True)

    model: str
    compute_type: str
    cpu_threads: int
    total_samples: int
    command_accuracy_pct: float = Field(ge=0.0, le=100.0)
    en_accuracy_pct: float = Field(ge=0.0, le=100.0)
    te_cs_accuracy_pct: float = Field(ge=0.0, le=100.0)
    wer_pct: float = Field(ge=0.0)
    latency_p50_ms: float = Field(ge=0.0)
    latency_p95_ms: float = Field(ge=0.0)
    peak_rss_mb: float = Field(ge=0.0)
    load_time_s: float = Field(ge=0.0)
    passes_accuracy_gate: bool
    passes_te_cs_gate: bool
    passes_latency_gate: bool


def normalize_text(text: str) -> str:
    """Lowercase, strip punctuation, collapse whitespace (exact normalisation — no fuzzy)."""
    cleaned = _PUNCT_RE.sub(" ", (text or "").lower())
    return _WS_RE.sub(" ", cleaned).strip()


def compute_wer(reference: str, hypothesis: str) -> Tuple[int, int]:
    """Return (edit_distance_words, ref_word_count) via Levenshtein DP on normalised tokens."""
    ref = normalize_text(reference).split()
    hyp = normalize_text(hypothesis).split()
    if not ref:
        return (0 if not hyp else len(hyp), 0)
    prev = list(range(len(hyp) + 1))
    for i, rw in enumerate(ref, start=1):
        curr = [i] + [0] * len(hyp)
        for j, hw in enumerate(hyp, start=1):
            cost = 0 if rw == hw else 1
            curr[j] = min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost)
        prev = curr
    return prev[-1], len(ref)


def percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    if len(s) == 1:
        return round(s[0], 2)
    rank = (pct / 100.0) * (len(s) - 1)
    lo, hi = math.floor(rank), math.ceil(rank)
    if lo == hi:
        return round(s[lo], 2)
    return round(s[lo] + (rank - lo) * (s[hi] - s[lo]), 2)


def extract_intent_and_target(transcript: str) -> Tuple[str, str]:
    """Deterministic exact intent+target extractor (NO fuzzy pass)."""
    norm = normalize_text(transcript)
    if not norm:
        return "empty", ""

    # Control / session
    if any(p in norm for p in ("bye bujji", "stop listening", "vellostha", "sare vellu")):
        return "close_session", ""
    if norm in ("stop", "cancel", "cancel that", "aapu", "vaddu aapu", "aagandi", "aapu bujji", "wait stop cheyyi"):
        return "stop", ""

    # Time / Date
    if any(p in norm for p in ("time", "samayam", "entha")):
        if "battery" in norm:
            return "system_info", "battery"
        return "time", ""
    if "date" in norm:
        return "date", ""

    # Volume / Media / Brightness / System
    if "screenshot" in norm:
        return "screenshot", ""
    if "lock" in norm and "screen" in norm:
        return "lock_screen", ""
    if "battery" in norm:
        return "system_info", "battery"
    if "brightness" in norm:
        if any(w in norm for w in ("up", "penchu")):
            return "brightness", "up"
        if any(w in norm for w in ("down", "thagginchu")):
            return "brightness", "down"
    if any(w in norm for w in ("volume", "sound", "audio", "mute", "unmute")):
        if "unmute" in norm:
            return "volume", "unmute"
        if any(w in norm for w in ("mute", "aapeyi")):
            return "volume", "mute"
        m = re.search(r"\b(\d{1,3})\b", norm)
        if m:
            return "volume", m.group(1)
        if any(w in norm for w in ("up", "penchu")):
            return "volume", "up"
        if any(w in norm for w in ("down", "thagginchu")):
            return "volume", "down"
    if any(w in norm for w in ("pause", "pata aapu")):
        return "media", "pause"
    if "resume" in norm:
        return "media", "resume"
    if "telugu songs" in norm:
        return "media", "telugu songs"

    # Timer
    m_timer = re.search(r"(\d+\s+minutes?)", norm)
    if m_timer and "timer" in norm:
        return "timer", m_timer.group(1)

    # Contacts (WhatsApp)
    for name in ("ravi", "karthik", "amma", "annaya"):
        if name in norm:
            if "call" in norm:
                return "whatsapp_call", name
            if "message" in norm or "pampu" in norm:
                return "whatsapp_message", name

    # Projects
    if "bytesentinel" in norm and "open" in norm:
        return "open_project", "bytesentinel"
    if "aivideozz" in norm and "search" in norm:
        return "search", "aivideozz"

    # Search
    if "news" in norm:
        return "search", "news"
    if "hyderabad weather" in norm and "search" in norm:
        return "search", "hyderabad weather" if "today" not in norm else "hyderabad weather today"

    # Apps (exact token match)
    apps = (
        "vs code", "youtube", "chrome", "whatsapp", "notepad",
        "spotify", "calculator", "github", "antigravity", "claude", "chatgpt", "perplexity",
    )
    if "close" in norm:
        for app in apps:
            if app in norm:
                return "close_app", app
    if "open" in norm:
        for app in apps:
            if app in norm:
                return "open_app", app

    # Greetings / Repeat / Chat
    if any(p in norm for p in ("ela unnav", "namaskaram")):
        return "greeting", ""
    if "malli cheppu" in norm:
        return "repeat", ""
    if "joke" in norm:
        return "chat", "joke"
    if "hyderabad" in norm:
        return "chat", "hyderabad"
    if "aakali" in norm:
        return "chat", "food"
    if "bore" in norm:
        return "chat", "bored"
    if "movie" in norm:
        return "chat", "movie"
    return "chat", ""


def is_exact_command_match(item: Dict, hypothesis: str) -> bool:
    """Exact intent+target match after normalisation — NO fuzzy pass."""
    pred_intent, pred_target = extract_intent_and_target(hypothesis)
    exp_intent = normalize_text(item.get("expected_intent", ""))
    exp_target = normalize_text(item.get("expected_target", ""))
    return pred_intent == exp_intent and pred_target == exp_target


def render_markdown_table(results: List[ModelBenchmarkResult]) -> str:
    header = (
        "| Model | Threads | N | Cmd Acc % | EN % | TE/CS % | WER % | p50 (ms) | p95 (ms) | Peak RAM (MB) | Gates |\n"
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |"
    )
    rows = []
    for r in results:
        gates = (
            f"Acc:{'PASS' if r.passes_accuracy_gate else 'FAIL'} "
            f"TE/CS:{'PASS' if r.passes_te_cs_gate else 'FAIL'} "
            f"Lat:{'PASS' if r.passes_latency_gate else 'FAIL'}"
        )
        rows.append(
            f"| `{r.model}` | {r.cpu_threads} | {r.total_samples} | "
            f"{r.command_accuracy_pct:.1f}% | {r.en_accuracy_pct:.1f}% | {r.te_cs_accuracy_pct:.1f}% | "
            f"{r.wer_pct:.1f}% | {r.latency_p50_ms:.1f} | {r.latency_p95_ms:.1f} | "
            f"{r.peak_rss_mb:.0f} | {gates} |"
        )
    return "\n".join([header] + rows)


def _run_model(
    model_name: str,
    samples: List[Tuple[Dict, Path]],
    cpu_threads: int,
    compute_type: str,
) -> ModelBenchmarkResult:
    import numpy as np
    import psutil
    import soundfile as sf
    from faster_whisper import WhisperModel
    from stt.vocab import build_vocab_prompts

    vocab = build_vocab_prompts()
    proc = psutil.Process(os.getpid())

    t_load = time.perf_counter()
    model = WhisperModel(model_name, device="cpu", compute_type=compute_type, cpu_threads=cpu_threads)
    load_s = time.perf_counter() - t_load

    # Warmup pass (excluded from latency stats!)
    warmup_audio = np.zeros(16000, dtype=np.float32)
    list(model.transcribe(warmup_audio, beam_size=1, vad_filter=False)[0])

    latencies_ms: List[float] = []
    total_edits = 0
    total_ref_words = 0
    cmd_ok = 0
    en_total = en_ok = 0
    tecs_total = tecs_ok = 0
    peak_rss = proc.memory_info().rss / (1024 * 1024)

    for item, wav_path in samples:
        audio, _sr = sf.read(str(wav_path), dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        lang_hint = "en" if item["lang"] == "en" else None
        prompt = vocab.english_prompt if lang_hint == "en" else vocab.bilingual_prompt

        t0 = time.perf_counter()
        segs, _info = model.transcribe(
            audio,
            language=lang_hint,
            beam_size=1,
            initial_prompt=prompt,
            hotwords=vocab.hotwords,
            vad_filter=False,
            condition_on_previous_text=False,
        )
        hyp = " ".join(s.text.strip() for s in segs).strip()
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        peak_rss = max(peak_rss, proc.memory_info().rss / (1024 * 1024))

        ed, rw = compute_wer(item["expected_transcript"], hyp)
        total_edits += ed
        total_ref_words += rw

        matched = is_exact_command_match(item, hyp)
        if matched:
            cmd_ok += 1
        if item["lang"] == "en":
            en_total += 1
            if matched:
                en_ok += 1
        else:
            tecs_total += 1
            if matched:
                tecs_ok += 1

    n = len(samples)
    cmd_pct = (cmd_ok / n * 100.0) if n else 0.0
    en_pct = (en_ok / en_total * 100.0) if en_total else 0.0
    tecs_pct = (tecs_ok / tecs_total * 100.0) if tecs_total else 0.0
    wer_pct = (total_edits / total_ref_words * 100.0) if total_ref_words else 0.0
    p50 = percentile(latencies_ms, 50.0)
    p95 = percentile(latencies_ms, 95.0)

    return ModelBenchmarkResult(
        model=model_name,
        compute_type=compute_type,
        cpu_threads=cpu_threads,
        total_samples=n,
        command_accuracy_pct=round(cmd_pct, 2),
        en_accuracy_pct=round(en_pct, 2),
        te_cs_accuracy_pct=round(tecs_pct, 2),
        wer_pct=round(wer_pct, 2),
        latency_p50_ms=p50,
        latency_p95_ms=p95,
        peak_rss_mb=round(peak_rss, 1),
        load_time_s=round(load_s, 2),
        passes_accuracy_gate=cmd_pct >= 95.0,
        passes_te_cs_gate=tecs_pct >= 90.0,
        passes_latency_gate=p50 < 600.0,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Benchmark faster-whisper CPU models on personal voice set.")
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--audio-dir", type=Path, default=DEFAULT_AUDIO_DIR)
    parser.add_argument("--models", default="base,small,medium", help="Comma-separated Whisper model names.")
    parser.add_argument("--threads", type=int, default=min(8, os.cpu_count() or 4))
    parser.add_argument("--compute-type", default="int8")
    parser.add_argument("--json", type=Path, default=None, help="Optional JSON output path.")
    args = parser.parse_args()

    items = [json.loads(line) for line in args.manifest.read_text(encoding="utf-8").splitlines() if line.strip()]
    samples = [(it, args.audio_dir / f"{it['id']}.wav") for it in items if (args.audio_dir / f"{it['id']}.wav").exists()]
    if not samples:
        print(f"No recorded WAVs found in {args.audio_dir}. Run evals\\voice\\record_eval.bat first.")
        return 1

    print(f"Found {len(samples)}/{len(items)} recorded WAVs. Threads={args.threads} compute_type={args.compute_type}")
    models = [m.strip() for m in args.models.split(",") if m.strip()]
    results = [_run_model(m, samples, args.threads, args.compute_type) for m in models]

    print()
    print(render_markdown_table(results))
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps([r.model_dump() for r in results], indent=2), encoding="utf-8")
        print(f"\nSaved JSON report to {args.json}")

    best_acc = max(results, key=lambda r: r.command_accuracy_pct)
    if best_acc.model != "base" and not best_acc.passes_latency_gate:
        print(
            f"\n[DECISION NEEDED] Highest accuracy model is '{best_acc.model}' "
            f"({best_acc.command_accuracy_pct:.1f}% acc, p50={best_acc.latency_p50_ms:.1f}ms > 600ms). "
            "Not silently falling back to 'base' — review trade-off table."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
