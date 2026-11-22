"""
backend/benchmarks/benchmark_phase3b.py -- Reproducible Latency Benchmarks and Resource Measurements for Phase 3B.

Measurements & Standards (Step D):
- D1: Sum of RSS across entire Bujji Chrome process tree, matched strictly by Bujji profile path in cmdline.
      System free RAM before starting, while active, and after shutting down.
      5 repetitions for `about:blank` and 5 repetitions for a heavier local fixture page.
- D2: Cold startup timing (5 runs). "Ready" condition defined as:
      Browser context initialized, navigation completed to local fixture, document.readyState == 'complete',
      and key DOM interactive element is attached and visible.
- D3: RAM safety checks: Real-time psutil virtual_memory queries before/after every trial. No 7B model loaded.
- D4: Explicit documentation that real-site browser memory (e.g. WhatsApp Web) remains `not measured` in Phase 3B.
"""
from __future__ import annotations

import http.server
import json
import logging
import os
import socketserver
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import psutil

_BACKEND = Path(__file__).resolve().parent.parent
_ROOT = _BACKEND.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from computer.session_manager import BrowserSessionManager
from computer.browser_primitives import BrowserPrimitives
from computer.desktop_agent import DesktopAgent

logging.basicConfig(level=logging.WARNING)


class BenchmarkHttpHandler(http.server.BaseHTTPRequestHandler):
    """Localhost HTTP server serving benchmark fixture pages."""

    def log_message(self, format, *args):
        pass  # Suppress logging

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()

        if self.path == "/heavy":
            rows = "".join(f"<tr><td>Item {i}</td><td>Value {i*7}</td><td><button id='btn-{i}'>Action</button></td></tr>" for i in range(100))
            html = f"""<!DOCTYPE html><html><body>
                <h1>Heavy Benchmark Fixture Page</h1>
                <input id="test-input" type="text" placeholder="Type here" />
                <button id="test-btn" onclick="document.getElementById('out').innerText='Clicked!';">Click Me</button>
                <div id="out">Initial Text Content For Benchmark Testing</div>
                <table id="heavy-table">{rows}</table>
            </body></html>"""
        else:
            html = """<!DOCTYPE html><html><body>
                <h1>Standard Benchmark Page</h1>
                <input id="test-input" type="text" />
                <button id="test-btn" onclick="document.getElementById('out').innerText='Clicked!';">Click Me</button>
                <div id="out">Initial Text Content For Benchmark Testing</div>
            </body></html>"""
        self.wfile.write(html.encode("utf-8"))


def get_free_ram_mb() -> float:
    """Returns current available system RAM in megabytes."""
    return psutil.virtual_memory().available / (1024.0 * 1024.0)


def measure_bujji_chrome_rss(profile_dir: Path) -> Tuple[float, int, List[int]]:
    """
    Measures the sum of resident memory (RSS) across ONLY Bujji-owned Chrome processes.
    Matches processes containing Bujji's specific profile directory in their command line.
    Unrelated user Chrome sessions are strictly ignored.
    """
    prof_needle = str(profile_dir).lower()
    prof_name = profile_dir.name.lower()
    total_rss_bytes = 0
    pids: List[int] = []

    for p in psutil.process_iter(['pid', 'name', 'cmdline', 'memory_info']):
        try:
            if p.info['name'] and 'chrome' in p.info['name'].lower():
                cmdline = ' '.join(p.info['cmdline'] or []).lower()
                if prof_needle in cmdline or prof_name in cmdline:
                    total_rss_bytes += p.info['memory_info'].rss
                    pids.append(p.info['pid'])
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass

    return (total_rss_bytes / (1024.0 * 1024.0), len(pids), pids)


def percentile(data: List[float], p: float) -> float:
    if not data:
        return 0.0
    sorted_d = sorted(data)
    idx = int(len(sorted_d) * (p / 100.0))
    idx = min(idx, len(sorted_d) - 1)
    return sorted_d[idx]


def run_phase3b_benchmarks() -> Dict[str, Any]:
    ram_start = get_free_ram_mb()
    print(f"[*] Initial free system RAM: {ram_start:.2f} MB")

    # Start local fixture server
    server = socketserver.TCPServer(("127.0.0.1", 0), BenchmarkHttpHandler)
    port = server.server_address[1]
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    base_url = f"http://127.0.0.1:{port}"
    heavy_url = f"{base_url}/heavy"

    print("[*] Running Step D1: Chrome Process-Tree Memory (5 trials about:blank, 5 trials heavy fixture)...")
    blank_memory_trials: List[Dict[str, Any]] = []
    heavy_memory_trials: List[Dict[str, Any]] = []

    # D1.1 Five repetitions for about:blank
    for i in range(5):
        with tempfile.TemporaryDirectory() as td:
            prof_dir = Path(td) / f"bench_d1_blank_{i}"
            quar_dir = Path(td) / "quar"
            ram_before = get_free_ram_mb()
            mgr = BrowserSessionManager(profile_dir=prof_dir, quarantine_dir=quar_dir, headless=True, channel="chrome")
            prim = BrowserPrimitives(session_manager=mgr)
            prim.open_url("about:blank")
            time.sleep(0.5)

            rss_mb, proc_count, pids = measure_bujji_chrome_rss(prof_dir)
            ram_during = get_free_ram_mb()
            mgr.close()
            time.sleep(0.3)
            ram_after = get_free_ram_mb()

            trial = {
                "trial": i + 1,
                "page_type": "about:blank",
                "process_count": proc_count,
                "chrome_tree_rss_mb": rss_mb,
                "free_ram_before_mb": ram_before,
                "free_ram_during_mb": ram_during,
                "free_ram_after_mb": ram_after,
                "net_ram_delta_mb": ram_after - ram_before,
            }
            blank_memory_trials.append(trial)
            print(f"  [about:blank #{i+1}] Procs: {proc_count}, Tree RSS: {rss_mb:.2f} MB, Free RAM during: {ram_during:.2f} MB")

    # D1.2 Five repetitions for heavy local fixture
    for i in range(5):
        with tempfile.TemporaryDirectory() as td:
            prof_dir = Path(td) / f"bench_d1_heavy_{i}"
            quar_dir = Path(td) / "quar"
            ram_before = get_free_ram_mb()
            mgr = BrowserSessionManager(profile_dir=prof_dir, quarantine_dir=quar_dir, headless=True, channel="chrome")
            prim = BrowserPrimitives(session_manager=mgr)
            prim.open_url(heavy_url)
            prim.wait_for("#heavy-table")
            time.sleep(0.5)

            rss_mb, proc_count, pids = measure_bujji_chrome_rss(prof_dir)
            ram_during = get_free_ram_mb()
            mgr.close()
            time.sleep(0.3)
            ram_after = get_free_ram_mb()

            trial = {
                "trial": i + 1,
                "page_type": "heavy_fixture",
                "process_count": proc_count,
                "chrome_tree_rss_mb": rss_mb,
                "free_ram_before_mb": ram_before,
                "free_ram_during_mb": ram_during,
                "free_ram_after_mb": ram_after,
                "net_ram_delta_mb": ram_after - ram_before,
            }
            heavy_memory_trials.append(trial)
            print(f"  [heavy_fixture #{i+1}] Procs: {proc_count}, Tree RSS: {rss_mb:.2f} MB, Free RAM during: {ram_during:.2f} MB")

    # D2: Five cold launch trials to defined "ready" state
    print("[*] Running Step D2: Cold Startup Timing (5 trials to 'ready' condition)...")
    cold_launch_trials: List[Dict[str, Any]] = []
    for i in range(5):
        with tempfile.TemporaryDirectory() as td:
            prof_dir = Path(td) / f"bench_cold_launch_{i}"
            quar_dir = Path(td) / "quar"
            ram_before = get_free_ram_mb()

            t0 = time.perf_counter()
            mgr = BrowserSessionManager(profile_dir=prof_dir, quarantine_dir=quar_dir, headless=True, channel="chrome")
            prim = BrowserPrimitives(session_manager=mgr)
            # Define 'ready': browser launched, navigated to local fixture, and interactive element verified ready
            res = prim.open_url(base_url)
            assert res.success, f"Cold launch trial {i+1} navigation failed"
            res_wait = prim.wait_for("#test-btn", timeout_ms=5000)
            cold_time_ms = (time.perf_counter() - t0) * 1000.0

            ram_during = get_free_ram_mb()
            rss_mb, proc_count, _ = measure_bujji_chrome_rss(prof_dir)
            mgr.close()
            time.sleep(0.3)
            ram_after = get_free_ram_mb()

            trial = {
                "trial": i + 1,
                "startup_to_ready_ms": cold_time_ms,
                "process_count": proc_count,
                "chrome_tree_rss_mb": rss_mb,
                "free_ram_before_mb": ram_before,
                "free_ram_after_mb": ram_after,
            }
            cold_launch_trials.append(trial)
            print(f"  [Cold Launch #{i+1}] Startup to Ready: {cold_time_ms:.2f} ms (RSS: {rss_mb:.2f} MB)")

    # D1/D2 Warm Primitives Benchmarks (N=20)
    print("[*] Running Warm Primitives Latency Benchmarks (N=20)...")
    nav_times: List[float] = []
    type_times: List[float] = []
    click_times: List[float] = []
    read_times: List[float] = []
    desktop_times: List[float] = []

    with tempfile.TemporaryDirectory() as td:
        prof_dir = Path(td) / "bench_warm_session"
        quar_dir = Path(td) / "quar"
        mgr = BrowserSessionManager(profile_dir=prof_dir, quarantine_dir=quar_dir, headless=True, channel="chrome")
        prim = BrowserPrimitives(session_manager=mgr)
        desktop = DesktopAgent()

        # Warm navigation
        for _ in range(20):
            t0 = time.perf_counter()
            res = prim.open_url(base_url)
            dur = (time.perf_counter() - t0) * 1000.0
            if res.success:
                nav_times.append(dur)

        # Type text
        for idx in range(20):
            t0 = time.perf_counter()
            res = prim.type_text("#test-input", f"SampleText{idx}")
            dur = (time.perf_counter() - t0) * 1000.0
            if res.success:
                type_times.append(dur)

        # Click
        for _ in range(20):
            t0 = time.perf_counter()
            res = prim.click("#test-btn")
            dur = (time.perf_counter() - t0) * 1000.0
            if res.success:
                click_times.append(dur)

        # Read page
        for _ in range(20):
            t0 = time.perf_counter()
            res = prim.read_page("#out")
            dur = (time.perf_counter() - t0) * 1000.0
            if res.success:
                read_times.append(dur)

        # Desktop allowlist resolution
        for _ in range(20):
            t0 = time.perf_counter()
            app = desktop.resolve_app("notepad")
            dur = (time.perf_counter() - t0) * 1000.0
            if app:
                desktop_times.append(dur)

        mgr.close()

    server.shutdown()
    server.server_close()

    ram_end = get_free_ram_mb()
    print(f"[*] Final free RAM: {ram_end:.2f} MB (Total session delta: {ram_end - ram_start:+.2f} MB)")

    blank_rss_vals = [t["chrome_tree_rss_mb"] for t in blank_memory_trials]
    heavy_rss_vals = [t["chrome_tree_rss_mb"] for t in heavy_memory_trials]
    cold_time_vals = [t["startup_to_ready_ms"] for t in cold_launch_trials]

    payload: Dict[str, Any] = {
        "timestamp": time.time(),
        "free_ram_before_benchmark_mb": ram_start,
        "free_ram_after_benchmark_mb": ram_end,
        "overall_delta_mb": ram_end - ram_start,
        "ready_state_definition": "Browser launched, navigated to local fixture, document complete, and button interactive",
        "d1_chrome_process_tree_memory": {
            "about_blank": {
                "trials": blank_memory_trials,
                "mean_rss_mb": sum(blank_rss_vals) / len(blank_rss_vals) if blank_rss_vals else 0.0,
                "p50_rss_mb": percentile(blank_rss_vals, 50),
                "p95_rss_mb": percentile(blank_rss_vals, 95),
            },
            "heavy_fixture": {
                "trials": heavy_memory_trials,
                "mean_rss_mb": sum(heavy_rss_vals) / len(heavy_rss_vals) if heavy_rss_vals else 0.0,
                "p50_rss_mb": percentile(heavy_rss_vals, 50),
                "p95_rss_mb": percentile(heavy_rss_vals, 95),
            },
        },
        "d2_cold_startup_timing": {
            "trials": cold_launch_trials,
            "mean_startup_to_ready_ms": sum(cold_time_vals) / len(cold_time_vals) if cold_time_vals else 0.0,
            "p50_startup_to_ready_ms": percentile(cold_time_vals, 50),
            "p95_startup_to_ready_ms": percentile(cold_time_vals, 95),
        },
        "warm_primitives_latency": {
            "warm_navigation": {
                "n": len(nav_times),
                "p50_ms": percentile(nav_times, 50),
                "p95_ms": percentile(nav_times, 95),
            },
            "type_operation": {
                "n": len(type_times),
                "p50_ms": percentile(type_times, 50),
                "p95_ms": percentile(type_times, 95),
            },
            "click_operation": {
                "n": len(click_times),
                "p50_ms": percentile(click_times, 50),
                "p95_ms": percentile(click_times, 95),
            },
            "read_operation": {
                "n": len(read_times),
                "p50_ms": percentile(read_times, 50),
                "p95_ms": percentile(read_times, 95),
            },
            "desktop_resolution": {
                "n": len(desktop_times),
                "p50_ms": percentile(desktop_times, 50),
                "p95_ms": percentile(desktop_times, 95),
            },
        },
        "component_budget": {
            "chrome_playwright_local_fixture": {
                "status": "measured",
                "resident_memory_blank_mean_mb": sum(blank_rss_vals) / len(blank_rss_vals) if blank_rss_vals else 0.0,
                "resident_memory_heavy_mean_mb": sum(heavy_rss_vals) / len(heavy_rss_vals) if heavy_rss_vals else 0.0,
                "cold_startup_mean_ms": sum(cold_time_vals) / len(cold_time_vals) if cold_time_vals else 0.0,
            },
            "chrome_real_sites_whatsapp_web": {
                "status": "not measured",
                "reason": "Idle local fixtures do not establish memory use on real sites. Real-site browser memory remains not measured during Phase 3B.",
            },
            "faster_whisper": {
                "status": "not measured",
                "reason": "Host RAM stability protection; ML speech recognition deferred to Phase 4A.",
            },
            "coqui_xtts_v2": {
                "status": "not measured",
                "reason": "Host RAM stability protection; TTS voice synthesis deferred to Phase 4A.",
            },
            "ollama_7b": {
                "status": "not measured",
                "reason": "Explicit user constraint: do not load 7B model during Phase 3B resource benchmarks.",
            },
        },
    }

    out_file = _BACKEND / "benchmarks" / "results_phase3b.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    with open(out_file, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)

    print(f"[*] Benchmark results written to {out_file}")
    return payload


if __name__ == "__main__":
    run_phase3b_benchmarks()
