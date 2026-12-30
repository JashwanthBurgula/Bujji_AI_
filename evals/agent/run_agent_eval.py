"""Deterministic runner for the 30-command Agent Kernel golden eval set (verified outcomes only)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from kernel.policy import PolicyContext, PolicyEngine  # noqa: E402


def run_golden_eval(golden_path: Path | None = None) -> tuple[int, int, list[str]]:
    path = golden_path or (Path(__file__).resolve().parent / "golden.jsonl")
    cases = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    policy = PolicyEngine()
    passed = 0
    failures: list[str] = []

    for c in cases:
        ctx = PolicyContext(
            channel=c.get("channel", "voice"),
            recipient_verified=bool(c.get("recipient_verified", False)),
            raw_text=c.get("utterance", ""),
            confirm_comms=True,
        )
        dec = policy.evaluate(c["expected_tool"], {}, c.get("utterance", ""), ctx=ctx)
        if dec.verdict.value == c["expected_verdict"]:
            passed += 1
        else:
            failures.append(f"{c['id']}: expected={c['expected_verdict']} got={dec.verdict.value} ({dec.reason})")

    return passed, len(cases), failures


if __name__ == "__main__":
    p, total, fails = run_golden_eval()
    print(f"GOLDEN_EVAL: {p}/{total} passed")
    for f in fails:
        print("  FAIL:", f)
    sys.exit(0 if not fails else 1)
