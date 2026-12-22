"""
evals/run_eval.py -- Full-pipeline command-routing evaluation harness for Bujji AI.

Evaluates sample utterances from evals/commands.jsonl side-by-side through:
  1. IntentEngine.parse() standalone
  2. Full deterministic routing pipeline (ToolRouter priorities + intent/parser.py + IntentEngine)
     with zero OS/network/LLM side effects.

Usage:
    python evals/run_eval.py
    python evals/run_eval.py --show-misses
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
BACKEND = ROOT / "backend"
for p in (str(ROOT), str(BACKEND)):
    if p not in sys.path:
        sys.path.insert(0, p)

from actions.models import ActionType  # noqa: E402
from brain.intent_engine import IntentEngine  # noqa: E402
from brain.task_state import TaskType  # noqa: E402
from intent.parser import parse_intent  # noqa: E402
import tools as tools_pkg  # noqa: E402
from tools.registry import Tool, ToolRouter  # noqa: E402


_ACTION_TO_LABEL: dict[str, str] = {
    ActionType.OPEN_APP: "app_launch",
    ActionType.OPEN_CAMERA: "app_launch",
    ActionType.COMPOUND_OPEN: "compound_plan",
    ActionType.OPEN_URL: "url_navigation",
    ActionType.SEARCH_WEB: "url_navigation",
    ActionType.SEARCH_YOUTUBE: "url_navigation",
    ActionType.BROWSER_NAV: "url_navigation",
    ActionType.SEARCH_CHATGPT: "chatgpt_automation",
    ActionType.PLAY_TRACK: "media_control",
    ActionType.PLAY_MUSIC: "media_control",
    ActionType.PLAY_SOUNDTRACK: "media_control",
    ActionType.PAUSE_MUSIC: "media_control",
    ActionType.RESUME_MUSIC: "media_control",
    ActionType.NEXT_TRACK: "media_control",
    ActionType.PREVIOUS_TRACK: "media_control",
    ActionType.CHANGE_VOLUME: "system_action",
    ActionType.MUTE_AUDIO: "system_action",
    ActionType.UNMUTE_AUDIO: "system_action",
    ActionType.LOCK_SCREEN: "system_action",
    ActionType.TAKE_SCREENSHOT: "system_action",
    ActionType.CLOSE_APP: "system_action",
    ActionType.SYSTEM_ACTION: "system_action",
    ActionType.WINDOW_CONTROL: "system_action",
    ActionType.SCROLL: "system_action",
    ActionType.BRIGHTNESS: "system_action",
    ActionType.TYPE_TEXT: "computer_action",
    ActionType.SET_TIMER: "direct_tool",
    ActionType.CANCEL_TIMER: "direct_tool",
    ActionType.GET_TIMER_STATUS: "direct_tool",
    ActionType.SET_ALARM: "direct_tool",
    ActionType.CANCEL_ALARM: "direct_tool",
    ActionType.LIST_ALARMS: "direct_tool",
    ActionType.READ_NOTIFICATIONS: "direct_tool",
    ActionType.MAKE_CALL: "whatsapp_call",
}


def _build_dry_run_router(engine: IntentEngine) -> ToolRouter:
    """Clone real ToolRouter priorities/keywords with side-effect-free classification handlers."""
    router = ToolRouter()
    registered = {t.name: t for t in tools_pkg.tool_router._tools}

    def _skip(name: str) -> str:
        return f"[{name}]: skip"

    def _classify_call(text: str) -> str:
        task = engine.parse(text)
        if task.task_type == TaskType.WHATSAPP_CALL:
            return "LABEL:whatsapp_call"
        return _skip("whatsapp_call")

    def _classify_brain(text: str) -> str:
        task = engine.parse(text)
        if task.task_type in (
            TaskType.WHATSAPP_MESSAGE,
            TaskType.WHATSAPP_CALL,
            TaskType.CHATGPT_AUTOMATION,
            TaskType.BROWSER_WORKFLOW,
            TaskType.COMPOUND_PLAN,
            TaskType.APP_LAUNCH,
            TaskType.MEDIA_CONTROL,
            TaskType.URL_NAVIGATION,
            TaskType.SYSTEM_ACTION,
            TaskType.COMPUTER_ACTION,
        ):
            # If IntentEngine thinks it's generic APP_LAUNCH for a known web target
            # let action_engine / parse_intent refine URL vs app.
            if task.task_type == TaskType.APP_LAUNCH:
                action = parse_intent(text)
                if action is not None and action.intent in _ACTION_TO_LABEL:
                    return f"LABEL:{_ACTION_TO_LABEL[action.intent]}"
            return f"LABEL:{task.task_type.value}"
        return _skip("super_brain")

    def _classify_action(text: str) -> str:
        action = parse_intent(text)
        if action is not None and action.intent in _ACTION_TO_LABEL:
            return f"LABEL:{_ACTION_TO_LABEL[action.intent]}"
        return _skip("action_engine")

    def _direct(label: str):
        return lambda _text: f"LABEL:{label}"

    # Register in exact priority parity with backend/tools/__init__.py
    if "whatsapp_call" in registered:
        t = registered["whatsapp_call"]
        router.register(Tool(name=t.name, description=t.description, keywords=t.keywords, handler=_classify_call, priority=t.priority))
    if "super_brain" in registered:
        t = registered["super_brain"]
        router.register(Tool(name=t.name, description=t.description, keywords=t.keywords, handler=_classify_brain, priority=t.priority))

    # action_engine (priority 25, matching voice_loop registration)
    router.register(Tool(
        name="action_engine",
        description="Deterministic OS action fast-path parser",
        keywords=[r"."],
        handler=_classify_action,
        priority=25,
    ))

    for name, label in (
        ("datetime", "direct_tool"),
        ("battery", "direct_tool"),
        ("system_info", "direct_tool"),
        ("calculator", "direct_tool"),
        ("weather", "direct_tool"),
        ("clipboard", "direct_tool"),
        ("volume", "system_action"),
    ):
        if name in registered:
            t = registered[name]
            router.register(Tool(name=t.name, description=t.description, keywords=t.keywords, handler=_direct(label), priority=t.priority))

    return router


def _predict_full_pipeline(router: ToolRouter, engine: IntentEngine, utterance: str) -> str:
    res = router.route(utterance)
    if res is not None:
        _, out = res
        if isinstance(out, str) and out.startswith("LABEL:"):
            return out[len("LABEL:"):]
    # Direct fallback check on intent/parser.py & IntentEngine before LLM
    action = parse_intent(utterance)
    if action is not None and action.intent in _ACTION_TO_LABEL:
        return _ACTION_TO_LABEL[action.intent]
    task = engine.parse(utterance)
    if task.task_type not in (TaskType.UNKNOWN, TaskType.KNOWLEDGE_QUERY):
        return task.task_type.value
    return "knowledge_query"


def _report(title: str, rows: list[dict], preds: list[str], latencies_ms: list[float], show_misses: bool) -> None:
    correct = 0
    per_class_total: Counter[str] = Counter()
    per_class_ok: Counter[str] = Counter()
    misses: list[tuple[str, str, str]] = []

    for row, pred in zip(rows, preds):
        exp = row["expected"]
        per_class_total[exp] += 1
        if pred == exp:
            correct += 1
            per_class_ok[exp] += 1
        else:
            misses.append((row["utterance"], exp, pred))

    total = len(rows)
    acc = (correct / total * 100.0) if total else 0.0
    lat_sorted = sorted(latencies_ms)
    p50 = lat_sorted[len(lat_sorted) // 2] if lat_sorted else 0.0
    p95 = lat_sorted[int(len(lat_sorted) * 0.95)] if lat_sorted else 0.0

    print(f"=== {title} ===")
    print(f"Accuracy: {correct}/{total} ({acc:.1f}%)")
    print(f"Latency : p50={p50:.3f} ms | p95={p95:.3f} ms")
    print("Per-class accuracy:")
    for cls in sorted(per_class_total):
        ok = per_class_ok[cls]
        n = per_class_total[cls]
        print(f"  {cls:22s} {ok:2d}/{n:2d}  ({ok / n * 100.0:5.1f}%)")
    if show_misses and misses:
        print(f"Misses ({len(misses)}):")
        for utt, exp, pred in misses:
            print(f"  [{exp} -> {pred}] {utt}")
    print()


def run_eval(dataset_path: Path, show_misses: bool = False) -> int:
    engine = IntentEngine()
    router = _build_dry_run_router(engine)
    rows = [
        json.loads(line)
        for line in dataset_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    ie_preds: list[str] = []
    ie_lats: list[float] = []
    fp_preds: list[str] = []
    fp_lats: list[float] = []

    for row in rows:
        utt = row["utterance"]

        t0 = time.perf_counter()
        ie_preds.append(engine.parse(utt).task_type.value)
        ie_lats.append((time.perf_counter() - t0) * 1000.0)

        t1 = time.perf_counter()
        fp_preds.append(_predict_full_pipeline(router, engine, utt))
        fp_lats.append((time.perf_counter() - t1) * 1000.0)

    print(f"Dataset: {dataset_path.name} ({len(rows)} commands)\n")
    _report("IntentEngine (standalone)", rows, ie_preds, ie_lats, show_misses)
    _report("Full Pipeline (ToolRouter + intent/parser + IntentEngine)", rows, fp_preds, fp_lats, show_misses)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Evaluate Bujji command routing (standalone + full pipeline).")
    ap.add_argument("--dataset", default=str(Path(__file__).resolve().parent / "commands.jsonl"))
    ap.add_argument("--show-misses", action="store_true")
    args = ap.parse_args()
    return run_eval(Path(args.dataset), show_misses=args.show_misses)


if __name__ == "__main__":
    raise SystemExit(main())
