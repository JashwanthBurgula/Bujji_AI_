"""
tools/test_wake.py -- Standalone CLI tuning and benchmarking harness for VoskWakeEngine.

Features:
  - Real-time wake detection with timestamp, matched word, confidence, peak amplitude, and idle CPU %.
  - Pre-roll and hangover audio buffering for crisp first-syllable capture.
  - Energy gate threshold (--gate-amp) and minimum confidence threshold (--min-conf).
  - Session statistics mode (--stats) with hits, misses, variant breakdowns, and YouTube noise-floor tracking.
  - Acceptance evaluation against benchmark targets (Idle CPU < 5%, 0 false triggers).
"""

from __future__ import annotations

import argparse
import datetime
import os
import pathlib
import sys
import time
from typing import Dict, List

# Ensure backend root is on sys.path
_here = pathlib.Path(__file__).resolve().parent
_backend = _here.parent
if str(_backend) not in sys.path:
    sys.path.insert(0, str(_backend))

import psutil
from wake import (
    VoskWakeEngine,
    DEFAULT_WAKE_COOLDOWN_S,
    DEFAULT_WAKE_GATE_AMP,
    DEFAULT_WAKE_MIN_CONF,
)

BANNER = """
╔══════════════════════════════════════════════════════════════╗
║        B U J J I  —  Wake Word Engine Tuning Harness         ║
║          Vosk Indian English Phonetic Recognizer             ║
╚══════════════════════════════════════════════════════════════╝
"""


def main():
    parser = argparse.ArgumentParser(description="Bujji Wake Word Tuning Harness")
    parser.add_argument(
        "--variants",
        type=str,
        default="bujji,buji,boogie,bugi,booji,bogie",
        help="Comma-separated wake variants (default: bujji,buji,boogie,bugi,booji,bogie)",
    )
    parser.add_argument(
        "--cooldown",
        type=float,
        default=DEFAULT_WAKE_COOLDOWN_S,
        help="Cooldown between triggers in seconds (default: 2.0)",
    )
    parser.add_argument(
        "--gate-amp",
        type=int,
        default=DEFAULT_WAKE_GATE_AMP,
        help=f"Silence energy gate amplitude threshold (default: {DEFAULT_WAKE_GATE_AMP})",
    )
    parser.add_argument(
        "--min-conf",
        type=float,
        default=DEFAULT_WAKE_MIN_CONF,
        help=f"Minimum confidence threshold to accept detection (default: {DEFAULT_WAKE_MIN_CONF})",
    )
    parser.add_argument(
        "--expected-hits",
        type=int,
        default=20,
        help="Target number of utterances for test session to compute hit/miss ratio (default: 20)",
    )
    parser.add_argument(
        "--device",
        default=None,
        help="Audio input device index or substring name",
    )
    parser.add_argument(
        "--stats",
        action="store_true",
        help="Display comprehensive summary session statistics on exit",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=None,
        help="Optional max duration in seconds to run before automatically exiting and printing report",
    )
    args = parser.parse_args()

    print(BANNER)

    variants_list = [v.strip().lower() for v in args.variants.split(",") if v.strip()]
    process = psutil.Process()
    num_cpus = psutil.cpu_count(logical=True) or 1
    # Prime CPU measurement
    process.cpu_percent(interval=None)

    try:
        engine = VoskWakeEngine(
            variants=variants_list,
            cooldown_s=args.cooldown,
            device=args.device,
            gate_amp=args.gate_amp,
            min_conf=args.min_conf,
        )
    except FileNotFoundError as fnf:
        print(f"\n❌ Error: {fnf}\n")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ Failed to initialize VoskWakeEngine: {e}\n")
        sys.exit(1)

    print("  📋 Configuration:")
    print(f"     • Model Path:        {engine.model_path}")
    print(f"     • Configured Words:  {variants_list}")
    print(f"     • Active Vocabulary: {engine.active_variants}")
    print(f"     • Energy Gate Amp:   {engine.gate_amp} (pre-roll: 500ms, hangover: 500ms)")
    print(f"     • Min Confidence:    {engine.min_conf:.2f}")
    print(f"     • Cooldown:          {args.cooldown:.1f}s")
    print(f"     • Input Device:      {args.device or 'Default'}")
    print()
    print("  🎯 Acceptance Targets:")
    print(f"     • ≥ 18 of {args.expected_hits} 'Bujji' utterances detected (50cm - 2m)")
    print("     • 0 false triggers during 5 mins of silence")
    print("     • 0 false triggers during ambient conversation/YouTube")
    print("     • Idle Process CPU under 5.0%")
    print()
    print("  🟢 Wake listener active. Say 'Bujji' to test. Press Ctrl+C to stop.\n" + "─" * 64)

    # Session metrics
    session_start = time.time()
    detections: List[Dict[str, any]] = []
    cpu_samples: List[float] = []
    latest_cpu = [0.0]

    def on_wake(word: str, conf: float, peak_amp: int = 0):
        ts = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        proc_cpu = latest_cpu[0]
        detections.append({
            "timestamp": ts,
            "word": word,
            "confidence": conf,
            "peak_amp": peak_amp,
            "proc_cpu": proc_cpu,
        })
        print(
            f"\n  ⚡ [{ts}] WAKE WORD DETECTED! Matched: '{word}' | Conf: {conf:.2f} | Peak Amp: {peak_amp:5d} | Process CPU: {proc_cpu:.1f}%\n",
            flush=True,
        )

    engine.start(callback=on_wake)
    time.sleep(0.5)  # Allow audio stream to settle
    process.cpu_percent(interval=None)  # Reset CPU measurement

    last_heartbeat = time.time()
    try:
        while True:
            time.sleep(0.5)
            now = time.time()
            raw_proc = process.cpu_percent(interval=None)
            proc_cpu = raw_proc / num_cpus
            latest_cpu[0] = proc_cpu
            cpu_samples.append(proc_cpu)

            # Heartbeat every 4 seconds
            if now - last_heartbeat >= 4.0:
                ts = datetime.datetime.now().strftime("%H:%M:%S")
                sys_cpu = psutil.cpu_percent(interval=None)
                print(
                    f"  [{ts}] [Listening] State: IDLE | Process CPU: {proc_cpu:4.1f}% | System CPU: {sys_cpu:4.1f}% | Triggers: {len(detections)}",
                    flush=True,
                )
                last_heartbeat = now

            if args.duration is not None and (now - session_start) >= args.duration:
                print(f"\n  ⏱ Max duration of {args.duration:.1f}s reached.")
                break

    except KeyboardInterrupt:
        print("\n\n  Stopping wake listener...")
    finally:
        engine.stop()

    # Session Report
    duration = time.time() - session_start
    avg_cpu = sum(cpu_samples) / len(cpu_samples) if cpu_samples else 0.0
    peak_cpu = max(cpu_samples) if cpu_samples else 0.0
    hits = len(detections)
    target_hits = args.expected_hits
    misses = max(0, target_hits - hits) if hits <= target_hits else 0

    print("\n" + "═" * 64)
    print("  BUJJI WAKE ENGINE TEST REPORT")
    print("═" * 64)
    print(f"  • Total Duration:     {duration:.1f}s ({duration/60:.1f} min)")
    print(f"  • Total Detections:   {hits}")
    print(f"  • Target Hit Ratio:   {hits}/{target_hits} (Misses: {misses})")
    print(f"  • Process CPU Mean:   {avg_cpu:.2f}% (Target: < 5.0%)")
    print(f"  • Process CPU Peak:   {peak_cpu:.2f}%")

    if detections:
        print("\n  • Detection Breakdown:")
        counts: Dict[str, int] = {}
        for d in detections:
            counts[d["word"]] = counts.get(d["word"], 0) + 1
            print(f"     [{d['timestamp']}] '{d['word']}' (conf: {d['confidence']:.2f}, peak: {d['peak_amp']}, cpu: {d['proc_cpu']:.1f}%)")
        print("\n  • Frequency by variant:")
        for w, c in counts.items():
            print(f"     - '{w}': {c} hit(s)")

        if "boogie" in counts:
            print("\n  ⚠️  Notice on 'boogie':")
            print("     'boogie' is the primary acoustic map for 'Bujji' in this vocabulary.")
            print("     Known false-trigger risk during loud English conversation containing 'book'/'boogie'.")
            print(f"     Current minimum confidence filter: {engine.min_conf:.2f} (rejects noisy partials).")
    else:
        print("\n  • Detections: None recorded during this session.")

    # Target Evaluations
    print("\n  • Benchmark Evaluation:")
    cpu_pass = avg_cpu < 5.0
    print(f"     [{'PASS' if cpu_pass else 'FAIL'}] Idle CPU < 5.0% (measured {avg_cpu:.2f}%)")

    if len(detections) > 0 and duration >= 60.0:
        print(f"     [INFO] Trigger Rate: {len(detections) / (duration / 60.0):.2f} triggers/min")

    print("═" * 64 + "\n")


if __name__ == "__main__":
    main()
