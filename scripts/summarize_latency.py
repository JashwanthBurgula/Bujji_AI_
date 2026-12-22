"""
scripts/summarize_latency.py -- Summarize p50/p95 per-stage turn latencies from Bujji logs.

Parses structured [LATENCY] lines emitted by backend/voice_loop.py:
    [LATENCY] turn=1 stt_ms=420.1 tool_ms=0.2 tts_ms=310.5 play_ms=1200.0 total_ms=1930.8

Usage:
    python scripts/summarize_latency.py
    python scripts/summarize_latency.py Bujji/logs/bujji.log
"""
from __future__ import annotations

import argparse
import re
from collections import defaultdict
from pathlib import Path

_METRIC_RE = re.compile(r"\b([a-z_]+)_ms=(\d+(?:\.\d+)?)")


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(round((pct / 100.0) * (len(s) - 1)))))
    return s[idx]


def summarize(log_path: Path) -> int:
    if not log_path.exists():
        print(f"Log file not found: {log_path}")
        return 1

    buckets: dict[str, list[float]] = defaultdict(list)
    turns = 0
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "[LATENCY]" not in line:
            continue
        turns += 1
        for k, v in _METRIC_RE.findall(line):
            buckets[k].append(float(v))

    if not turns:
        print(f"No [LATENCY] entries found in {log_path}. Run Bujji for at least one voice turn.")
        return 0

    print(f"Parsed {turns} turn(s) from {log_path}")
    print(f"{'Stage':<16} {'N':>4} {'p50 (ms)':>10} {'p95 (ms)':>10} {'max (ms)':>10}")
    print("-" * 54)
    for stage in sorted(buckets):
        vals = buckets[stage]
        print(
            f"{stage:<16} {len(vals):>4} "
            f"{percentile(vals, 50):>10.1f} "
            f"{percentile(vals, 95):>10.1f} "
            f"{max(vals):>10.1f}"
        )
    return 0


def main() -> int:
    default_log = Path(__file__).resolve().parent.parent / "Bujji" / "logs" / "bujji.log"
    ap = argparse.ArgumentParser(description="Summarize Bujji voice turn latency logs.")
    ap.add_argument("log_file", nargs="?", default=str(default_log))
    args = ap.parse_args()
    return summarize(Path(args.log_file))


if __name__ == "__main__":
    raise SystemExit(main())
