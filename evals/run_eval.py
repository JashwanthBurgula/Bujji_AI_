"""
evals/run_eval.py -- Command-routing evaluation harness for Bujji AI.

Runs sample utterances from evals/commands.jsonl through IntentEngine.parse()
(deterministic fast path) and reports real overall & per-class accuracy.

Usage:
    python evals/run_eval.py
    python evals/run_eval.py --show-misses
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
for p in (str(ROOT), str(BACKEND)):
    if p not in sys.path:
        sys.path.insert(0, p)

from brain.intent_engine import IntentEngine  # noqa: E402


def run_eval(dataset_path: Path, show_misses: bool = False) -> int:
    engine = IntentEngine()
    rows = [
        json.loads(line)
        for line in dataset_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    correct = 0
    per_class_total: Counter[str] = Counter()
    per_class_ok: Counter[str] = Counter()
    latencies_ms: list[float] = []
    misses: list[tuple[str, str, str]] = []
    confusion: dict[str, Counter[str]] = defaultdict(Counter)

    for row in rows:
        utterance = row["utterance"]
        expected = row["expected"]

        t0 = time.perf_counter()
        task = engine.parse(utterance)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        predicted = task.task_type.value
        per_class_total[expected] += 1
        if predicted == expected:
            correct += 1
            per_class_ok[expected] += 1
        else:
            misses.append((utterance, expected, predicted))
            confusion[expected][predicted] += 1

    total = len(rows)
    acc = (correct / total * 100.0) if total else 0.0
    lat_sorted = sorted(latencies_ms)
    p50 = lat_sorted[len(lat_sorted) // 2] if lat_sorted else 0.0
    p95 = lat_sorted[int(len(lat_sorted) * 0.95)] if lat_sorted else 0.0

    print(f"Dataset : {dataset_path.name} ({total} commands)")
    print(f"Accuracy: {correct}/{total} ({acc:.1f}%)")
    print(f"Latency : p50={p50:.3f} ms | p95={p95:.3f} ms")
    print("\nPer-class accuracy:")
    for cls in sorted(per_class_total):
        ok = per_class_ok[cls]
        n = per_class_total[cls]
        print(f"  {cls:22s} {ok:2d}/{n:2d}  ({ok / n * 100.0:5.1f}%)")

    if show_misses and misses:
        print(f"\nMisses ({len(misses)}):")
        for utt, exp, pred in misses:
            print(f"  [{exp} -> {pred}] {utt}")

    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Evaluate Bujji IntentEngine command routing.")
    ap.add_argument("--dataset", default=str(Path(__file__).resolve().parent / "commands.jsonl"))
    ap.add_argument("--show-misses", action="store_true")
    args = ap.parse_args()
    return run_eval(Path(args.dataset), show_misses=args.show_misses)


if __name__ == "__main__":
    raise SystemExit(main())
