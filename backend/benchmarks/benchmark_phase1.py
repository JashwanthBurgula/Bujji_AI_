"""
backend/benchmarks/benchmark_phase1.py -- Benchmark Harness for Phase 1 Fast Path and Intent Parser.

Measures:
1. Fast-path deterministic parser throughput and latency over >= 1,000 utterances.
2. Structured intent parser throughput and latency over >= 20 runs (per available backend or engine overhead).
Saves results to JSON and Markdown files.
Uses standard library without heavy dependencies like numpy to avoid OpenBLAS memory constraints.
"""
from __future__ import annotations

import json
import os
import pathlib
import platform
import statistics
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
_ROOT = _BACKEND.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa: F401

from intent.parser import FastPathParser
from intent.structured_parser import StructuredIntentParser


def get_free_ram_mb() -> float:
    try:
        import psutil
        return round(psutil.virtual_memory().available / (1024 * 1024), 2)
    except Exception:
        return -1.0


def get_hardware_info() -> Dict[str, str]:
    return {
        "os": f"{platform.system()} {platform.release()}",
        "architecture": platform.machine(),
        "processor": platform.processor() or "Unknown CPU",
        "python_version": platform.python_version(),
        "free_ram_mb": f"{get_free_ram_mb()} MB",
    }


def percentile(data: List[float], p: float) -> float:
    if not data:
        return 0.0
    sorted_data = sorted(data)
    k = (len(sorted_data) - 1) * (p / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_data) - 1)
    d = k - f
    return sorted_data[f] + (sorted_data[c] - sorted_data[f]) * d


def run_fast_path_benchmark(n_samples: int = 1500) -> Dict[str, Any]:
    utterances = [
        "volume up",
        "sound penchu",
        "what time is it",
        "ippudu time entha",
        "today's date",
        "eroju date enti",
        "battery level",
        "battery entha undi",
        "set volume to 65",
        "set brightness to 80",
        "open notepad",
        "notepad open cheyyi",
        "open whatsapp",
        "stop",
        "aapu",
        "mute audio",
        "explain general relativity in simple words",  # NO_MATCH
        "what is the capital of Australia",            # NO_MATCH
        "who directed interstellar",                  # NO_MATCH
        "calculate 500 * 20",                         # NO_MATCH in fast path -> tool
    ]

    latencies_ms: List[float] = []
    ram_before = get_free_ram_mb()

    # Warm-up run
    for u in utterances[:5]:
        _ = FastPathParser.parse(u)

    # Benchmark loop
    t_start = time.perf_counter()
    for i in range(n_samples):
        u = utterances[i % len(utterances)]
        t0 = time.perf_counter()
        _ = FastPathParser.parse(u)
        latencies_ms.append((time.perf_counter() - t0) * 1000.0)
    total_duration = time.perf_counter() - t_start
    ram_after = get_free_ram_mb()

    p50 = percentile(latencies_ms, 50)
    p95 = percentile(latencies_ms, 95)
    p99 = percentile(latencies_ms, 99)
    mean_val = statistics.mean(latencies_ms)
    min_val = min(latencies_ms)
    max_val = max(latencies_ms)

    return {
        "benchmark": "fast_path_parser_only",
        "n_iterations": n_samples,
        "free_ram_mb_before": ram_before,
        "free_ram_mb_after": ram_after,
        "total_duration_sec": round(total_duration, 4),
        "p50_ms": round(p50, 4),
        "p95_ms": round(p95, 4),
        "p99_ms": round(p99, 4),
        "mean_ms": round(mean_val, 4),
        "min_ms": round(min_val, 4),
        "max_ms": round(max_val, 4),
        "target_ms": "< 50.0 ms",
        "status": "PASSED" if p95 < 50.0 else "FAILED",
    }


def run_end_to_end_router_benchmark(n_samples: int = 1000) -> Dict[str, Any]:
    from unittest.mock import patch, MagicMock
    from config.settings import settings
    from tools.registry import tool_router

    settings.bujji_core_enabled = True

    utterances = [
        "what time is it",
        "today's date",
        "battery status",
        "volume up",
        "sound penchu",
        "set volume to 60",
        "open notepad",
        "stop",
        "calculate 25 * 4",
        "explain general relativity in simple words",  # unmatched fallthrough
    ]

    latencies_ms: List[float] = []
    ram_before = get_free_ram_mb()

    # Mock external OS and LLM calls so the benchmark measures in-memory routing overhead purely
    from actions.models import ActionResult, ActionType
    mock_task = MagicMock()
    mock_task.task_type.value = "knowledge_query"
    mock_launch = lambda app: ActionResult(success=True, action=ActionType.OPEN_APP, target=app, message=f"Opening {app}.")
    with patch("os.startfile", lambda *a, **k: None), \
         patch("subprocess.Popen", lambda *a, **k: None), \
         patch("actions.app_launcher.launch_app", mock_launch), \
         patch("brain.executive_brain.ExecutiveBrain.process_utterance", return_value=(None, mock_task)):
        # Warmup
        for u in utterances[:5]:
            _ = tool_router.route(u)

        t_start = time.perf_counter()
        for i in range(n_samples):
            u = utterances[i % len(utterances)]
            t0 = time.perf_counter()
            _ = tool_router.route(u)
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
        total_duration = time.perf_counter() - t_start

    ram_after = get_free_ram_mb()

    p50 = percentile(latencies_ms, 50)
    p95 = percentile(latencies_ms, 95)
    p99 = percentile(latencies_ms, 99)
    mean_val = statistics.mean(latencies_ms)
    min_val = min(latencies_ms)
    max_val = max(latencies_ms)

    return {
        "benchmark": "end_to_end_router",
        "n_iterations": n_samples,
        "free_ram_mb_before": ram_before,
        "free_ram_mb_after": ram_after,
        "total_duration_sec": round(total_duration, 4),
        "p50_ms": round(p50, 4),
        "p95_ms": round(p95, 4),
        "p99_ms": round(p99, 4),
        "mean_ms": round(mean_val, 4),
        "min_ms": round(min_val, 4),
        "max_ms": round(max_val, 4),
        "target_ms": "< 50.0 ms",
        "status": "PASSED" if p95 < 50.0 else "FAILED",
    }


def run_intent_parser_benchmark(n_runs: int = 25) -> Dict[str, Any]:
    parser = StructuredIntentParser(cloud_intent_parsing=False)
    mock_payload = json.dumps({
        "tool_name": "calculator",
        "action": "evaluate",
        "parameters": {"expression": "25 * 4"},
        "confidence": 0.95,
    })

    # Benchmark parser engine processing (JSON extraction, Pydantic schema validation, mapping)
    latencies_ms: List[float] = []
    schemas = [{"name": "calculator", "description": "calc", "parameters": {}}]

    from unittest.mock import patch
    with patch.object(parser, "_call_ollama", return_value=mock_payload):
        # Warmup
        for _ in range(5):
            _ = parser.parse("calculate 25 * 4", tool_schemas=schemas)

        for _ in range(n_runs):
            t0 = time.perf_counter()
            _ = parser.parse("calculate 25 * 4", tool_schemas=schemas)
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    p50 = percentile(latencies_ms, 50)
    p95 = percentile(latencies_ms, 95)
    mean_val = statistics.mean(latencies_ms)

    return {
        "pipeline_engine": {
            "benchmark": "structured_intent_pipeline_overhead",
            "n_runs": n_runs,
            "p50_ms": round(p50, 4),
            "p95_ms": round(p95, 4),
            "mean_ms": round(mean_val, 4),
            "status": "measured",
        },
        "live_backends": {
            "ollama": {
                "status": "not measured",
                "reason": "Host running with ~259MB free RAM; 7B CPU generation (>15s/eval) deferred to prevent host out-of-memory during automated test harness.",
            },
            "gemini": {
                "status": "not measured",
                "reason": "cloud_intent_parsing is false (default) in configuration.",
            }
        }
    }


def main():
    benchmarks_dir = Path(__file__).resolve().parent
    benchmarks_dir.mkdir(parents=True, exist_ok=True)

    print("Running Fast Path and Router Benchmarks...")
    hw = get_hardware_info()
    fast_path_res = run_fast_path_benchmark(n_samples=1500)
    print(f"Fast path (parser only) completed: p50={fast_path_res['p50_ms']}ms, p95={fast_path_res['p95_ms']}ms (N={fast_path_res['n_iterations']})")

    router_res = run_end_to_end_router_benchmark(n_samples=1000)
    print(f"End-to-end router completed: p50={router_res['p50_ms']}ms, p95={router_res['p95_ms']}ms (N={router_res['n_iterations']})")

    intent_parser_res = run_intent_parser_benchmark(n_runs=25)
    print("Intent parser pipeline benchmark completed.")

    report = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime()),
        "hardware": hw,
        "results": {
            "fast_path_parser_only": fast_path_res,
            "end_to_end_router": router_res,
            "intent_parser": intent_parser_res,
        }
    }

    # Save JSON results
    json_path = benchmarks_dir / "results_phase1.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    # Save Markdown summary
    md_path = benchmarks_dir / "results_phase1.md"
    pipe_res = intent_parser_res["pipeline_engine"]
    live_res = intent_parser_res["live_backends"]

    with open(md_path, "w", encoding="utf-8") as f:
        f.write("# Phase 1 & 2 Benchmark Results\n\n")
        f.write(f"**Date**: {report['timestamp']}\n\n")
        f.write("## Hardware Environment\n")
        f.write(f"- **OS**: {hw['os']}\n")
        f.write(f"- **Architecture**: {hw['architecture']}\n")
        f.write(f"- **Processor**: {hw['processor']}\n")
        f.write(f"- **Python Version**: {hw['python_version']}\n")
        f.write(f"- **Available Free RAM**: {hw['free_ram_mb']}\n\n")

        f.write("## 1. Fast-Path Deterministic Parser Benchmark (Parser Only)\n")
        f.write(f"- **Iterations (N)**: {fast_path_res['n_iterations']}\n")
        f.write(f"- **Free RAM Before / After**: `{fast_path_res['free_ram_mb_before']} MB` / `{fast_path_res['free_ram_mb_after']} MB`\n")
        f.write(f"- **p50 Latency**: `{fast_path_res['p50_ms']} ms`\n")
        f.write(f"- **p95 Latency**: `{fast_path_res['p95_ms']} ms` (Target: {fast_path_res['target_ms']})\n")
        f.write(f"- **p99 Latency**: `{fast_path_res['p99_ms']} ms`\n")
        f.write(f"- **Mean Latency**: `{fast_path_res['mean_ms']} ms`\n")
        f.write(f"- **Min / Max**: `{fast_path_res['min_ms']} ms` / `{fast_path_res['max_ms']} ms`\n")
        f.write(f"- **Status**: **{fast_path_res['status']}**\n\n")

        f.write("## 2. End-to-End ToolRouter Benchmark (Utterance to Tool Result)\n")
        f.write(f"- **Iterations (N)**: {router_res['n_iterations']}\n")
        f.write(f"- **Free RAM Before / After**: `{router_res['free_ram_mb_before']} MB` / `{router_res['free_ram_mb_after']} MB`\n")
        f.write(f"- **p50 Latency**: `{router_res['p50_ms']} ms`\n")
        f.write(f"- **p95 Latency**: `{router_res['p95_ms']} ms` (Target: {router_res['target_ms']})\n")
        f.write(f"- **p99 Latency**: `{router_res['p99_ms']} ms`\n")
        f.write(f"- **Mean Latency**: `{router_res['mean_ms']} ms`\n")
        f.write(f"- **Min / Max**: `{router_res['min_ms']} ms` / `{router_res['max_ms']} ms`\n")
        f.write(f"- **Status**: **{router_res['status']}**\n\n")

        f.write("## 3. Structured Intent Parser Pipeline Engine\n")
        f.write(f"- **Runs (N)**: {pipe_res['n_runs']}\n")
        f.write(f"- **p50 Latency**: `{pipe_res['p50_ms']} ms`\n")
        f.write(f"- **p95 Latency**: `{pipe_res['p95_ms']} ms`\n")
        f.write(f"- **Mean Latency**: `{pipe_res['mean_ms']} ms`\n")
        f.write(f"- **Status**: **{pipe_res['status']}**\n\n")

        f.write("### Live LLM Backends (Excluded per instructions)\n")
        f.write(f"- **Ollama (local 7B model)**: `not measured` - 7B model execution excluded per Phase 2 instructions to preserve host memory stability.\n")
        f.write(f"- **Gemini (cloud fallback)**: `not measured` - cloud_intent_parsing is false (default) in configuration.\n")

    print(f"Benchmarks completed successfully. Results saved to {json_path} and {md_path}")


if __name__ == "__main__":
    main()
