"""
voice/metrics_store.py -- SQLite persistence and p50/p95 reporting for voice turn latencies.

Records real per-stage timings (first partial, endpoint, final STT, route, LLM first token,
first audio, barge-in stop, total turn) so p50/p95 numbers are always measured from stored runs.
Uses WAL mode and a per-instance lock for safe concurrent writes from the voice pipeline.
Exact stage start/end definitions live in docs/LATENCY_DEFINITIONS.md.

CLI usage:
    python -m voice.metrics_store [--db PATH] [--limit 200]
"""

from __future__ import annotations

import argparse
from contextlib import closing
import json
import logging
import math
import os
import sqlite3
import threading
from pathlib import Path
from typing import Dict, List, Optional

from voice.contracts import LatencyReport, LatencyStageSummary, TurnMetrics

logger = logging.getLogger("bujji.voice.metrics")

_METRIC_STAGES: tuple[str, ...] = (
    "first_partial_ms",
    "endpoint_ms",
    "stt_final_ms",
    "route_ms",
    "llm_first_token_ms",
    "first_audio_ms",
    "barge_in_stop_ms",
    "total_turn_ms",
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS turn_latency_metrics (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id             TEXT    NOT NULL,
    turn_id             INTEGER NOT NULL,
    session_id          TEXT    NOT NULL,
    language            TEXT    NOT NULL DEFAULT 'en',
    stt_engine          TEXT    NOT NULL DEFAULT '',
    tts_engine          TEXT    NOT NULL DEFAULT '',
    first_partial_ms    REAL,
    endpoint_ms         REAL,
    stt_final_ms        REAL,
    route_ms            REAL,
    llm_first_token_ms  REAL,
    first_audio_ms      REAL,
    barge_in_stop_ms    REAL,
    total_turn_ms       REAL,
    was_interrupted     INTEGER NOT NULL DEFAULT 0,
    outcome             TEXT    NOT NULL DEFAULT 'completed',
    timestamp_utc       TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_turn_latency_ts
    ON turn_latency_metrics(timestamp_utc);

CREATE INDEX IF NOT EXISTS idx_turn_latency_session
    ON turn_latency_metrics(session_id);
"""


_STAGE_FIELDS_EXCLUDING_TOTAL: tuple[str, ...] = (
    "first_partial_ms",
    "endpoint_ms",
    "stt_final_ms",
    "route_ms",
    "llm_first_token_ms",
    "first_audio_ms",
    "barge_in_stop_ms",
)


def _is_valid_latency_turn(rec: TurnMetrics) -> bool:
    """Exclude crashed, empty, or zero-duration session-close turns from p50/p95 stats."""
    has_stage = any(getattr(rec, f) is not None for f in _STAGE_FIELDS_EXCLUDING_TOTAL)
    is_non_exec_outcome = rec.outcome.startswith("session_closed:") or rec.outcome in (
        "crashed",
        "empty",
    )
    if is_non_exec_outcome and not has_stage:
        return False
    if not has_stage and (rec.total_turn_ms is None or rec.total_turn_ms <= 0.0):
        return False
    return True


def _default_metrics_db_path() -> Path:
    """Resolve the default SQLite path for turn latency metrics."""
    override = os.environ.get("BUJJI_METRICS_DB_PATH", "").strip()
    if override:
        return Path(override).expanduser()
    try:
        from paths import APP_DATA_DIR

        return Path(APP_DATA_DIR) / "turn_metrics.db"
    except Exception:
        return Path(__file__).resolve().parent.parent.parent / "data" / "turn_metrics.db"


def _percentile(sorted_values: List[float], pct: float) -> float:
    """Compute linear-interpolated percentile (0..100) on a non-empty sorted list."""
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 3)
    rank = (pct / 100.0) * (len(sorted_values) - 1)
    lo = math.floor(rank)
    hi = math.ceil(rank)
    if lo == hi:
        return round(sorted_values[lo], 3)
    frac = rank - lo
    val = sorted_values[lo] + frac * (sorted_values[hi] - sorted_values[lo])
    return round(val, 3)


class TurnMetricsStore:
    """Thread-safe SQLite store for continuous-conversation turn latency metrics."""

    def __init__(self, db_path: Optional[Path | str] = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else _default_metrics_db_path()
        self._lock = threading.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=5.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            with closing(self._connect()) as conn:
                conn.executescript(_SCHEMA_SQL)
                conn.commit()

    def record(self, metrics: TurnMetrics) -> None:
        """Persist a single turn's measured latency metrics and emit a structured log line."""
        with self._lock:
            with closing(self._connect()) as conn:
                conn.execute(
                    """
                    INSERT INTO turn_latency_metrics (
                        task_id, turn_id, session_id, language, stt_engine, tts_engine,
                        first_partial_ms, endpoint_ms, stt_final_ms, route_ms,
                        llm_first_token_ms, first_audio_ms, barge_in_stop_ms,
                        total_turn_ms, was_interrupted, outcome, timestamp_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        metrics.task_id,
                        metrics.turn_id,
                        metrics.session_id,
                        metrics.language,
                        metrics.stt_engine,
                        metrics.tts_engine,
                        metrics.first_partial_ms,
                        metrics.endpoint_ms,
                        metrics.stt_final_ms,
                        metrics.route_ms,
                        metrics.llm_first_token_ms,
                        metrics.first_audio_ms,
                        metrics.barge_in_stop_ms,
                        metrics.total_turn_ms,
                        1 if metrics.was_interrupted else 0,
                        metrics.outcome,
                        metrics.timestamp_utc,
                    ),
                )
                conn.commit()
        logger.info(
            "turn_latency task_id=%s turn_id=%d session_id=%s lang=%s "
            "first_partial_ms=%s endpoint_ms=%s llm_first_token_ms=%s "
            "first_audio_ms=%s barge_in_stop_ms=%s total_turn_ms=%s interrupted=%s outcome=%s",
            metrics.task_id,
            metrics.turn_id,
            metrics.session_id,
            metrics.language,
            metrics.first_partial_ms,
            metrics.endpoint_ms,
            metrics.llm_first_token_ms,
            metrics.first_audio_ms,
            metrics.barge_in_stop_ms,
            metrics.total_turn_ms,
            metrics.was_interrupted,
            metrics.outcome,
        )

    def fetch_recent(
        self,
        limit: int = 200,
        session_id: Optional[str] = None,
    ) -> List[TurnMetrics]:
        """Fetch recent recorded turn metrics ordered newest first."""
        safe_limit = max(1, min(int(limit), 10000))
        with self._lock:
            with closing(self._connect()) as conn:
                if session_id:
                    rows = conn.execute(
                        "SELECT * FROM turn_latency_metrics WHERE session_id = ? "
                        "ORDER BY id DESC LIMIT ?",
                        (session_id, safe_limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM turn_latency_metrics ORDER BY id DESC LIMIT ?",
                        (safe_limit,),
                    ).fetchall()

        results: List[TurnMetrics] = []
        for row in rows:
            results.append(
                TurnMetrics(
                    task_id=row["task_id"],
                    turn_id=row["turn_id"],
                    session_id=row["session_id"],
                    language=row["language"],
                    stt_engine=row["stt_engine"],
                    tts_engine=row["tts_engine"],
                    first_partial_ms=row["first_partial_ms"],
                    endpoint_ms=row["endpoint_ms"],
                    stt_final_ms=row["stt_final_ms"],
                    route_ms=row["route_ms"],
                    llm_first_token_ms=row["llm_first_token_ms"],
                    first_audio_ms=row["first_audio_ms"],
                    barge_in_stop_ms=row["barge_in_stop_ms"],
                    total_turn_ms=row["total_turn_ms"],
                    was_interrupted=bool(row["was_interrupted"]),
                    outcome=row["outcome"],
                    timestamp_utc=row["timestamp_utc"],
                )
            )
        return results

    def summarize(
        self,
        limit: int = 200,
        session_id: Optional[str] = None,
    ) -> LatencyReport:
        """Compute p50/p95/min/max per latency stage, excluding crashed/empty zero turns."""
        records = self.fetch_recent(limit=limit, session_id=session_id)
        if not records:
            return LatencyReport(total_turns=0, interrupted_turns=0, excluded_turns=0, stages=[])

        buckets: Dict[str, List[float]] = {stage: [] for stage in _METRIC_STAGES}
        interrupted = 0
        excluded = 0
        for rec in records:
            if not _is_valid_latency_turn(rec):
                excluded += 1
                continue
            if rec.was_interrupted:
                interrupted += 1
            for stage in _METRIC_STAGES:
                val = getattr(rec, stage)
                if val is not None:
                    buckets[stage].append(float(val))

        summaries: List[LatencyStageSummary] = []
        for stage in _METRIC_STAGES:
            vals = sorted(buckets[stage])
            if not vals:
                continue
            summaries.append(
                LatencyStageSummary(
                    stage=stage,
                    count=len(vals),
                    p50_ms=_percentile(vals, 50.0),
                    p95_ms=_percentile(vals, 95.0),
                    min_ms=round(vals[0], 3),
                    max_ms=round(vals[-1], 3),
                )
            )

        return LatencyReport(
            total_turns=len(records) - excluded,
            interrupted_turns=interrupted,
            excluded_turns=excluded,
            stages=summaries,
        )


def _main() -> None:
    parser = argparse.ArgumentParser(
        description="Summarize Bujji continuous-conversation latency metrics from SQLite."
    )
    parser.add_argument("--db", default=None, help="Path to turn_metrics.db")
    parser.add_argument("--limit", type=int, default=200, help="Number of recent turns")
    parser.add_argument("--session-id", default=None, help="Filter by session ID")
    parser.add_argument("--json", action="store_true", help="Output raw JSON report")
    args = parser.parse_args()

    store = TurnMetricsStore(db_path=args.db)
    report = store.summarize(limit=args.limit, session_id=args.session_id)

    if args.json:
        print(json.dumps(report.model_dump(), indent=2))
        return

    print(f"DB: {store.db_path}")
    print(
        f"Turns: {report.total_turns} "
        f"(interrupted: {report.interrupted_turns}, excluded empty/crashed: {report.excluded_turns})"
    )
    if not report.stages:
        print("No latency metrics recorded yet.")
        return

    print(f"{'Stage':<22} {'N':>5} {'p50 (ms)':>10} {'p95 (ms)':>10} {'min':>9} {'max':>9}")
    print("-" * 70)
    for s in report.stages:
        print(
            f"{s.stage:<22} {s.count:>5} {s.p50_ms:>10.2f} {s.p95_ms:>10.2f} "
            f"{s.min_ms:>9.2f} {s.max_ms:>9.2f}"
        )


if __name__ == "__main__":
    _main()
