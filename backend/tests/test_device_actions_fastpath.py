"""
tests/test_device_actions_fastpath.py -- Verification for Device Alarms, Specific Song Playback,
Fast-Path LLM Bypass, and ToolRouter Fallthrough.
"""
from __future__ import annotations
import os, pathlib, sys
from unittest.mock import MagicMock, patch
import pytest

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa: F401

from brain.intent_engine import IntentEngine
from brain.task_state import TaskType, TaskStatus
from brain.planner import Planner
from brain.executive_brain import ExecutiveBrain
from tools.registry import Tool, ToolRouter


def test_play_specific_song_intent():
    engine = IntentEngine()
    task = engine.parse("Play Kesariya on Spotify")
    assert task.task_type == TaskType.MEDIA_CONTROL
    assert task.action == "music.play"
    assert task.target == "Kesariya"
    assert task.parameters["app"].lower() == "spotify"

    task2 = engine.parse("Bujji, play Kesariya")
    assert task2.task_type == TaskType.MEDIA_CONTROL
    assert task2.action == "music.play"
    assert "Kesariya" in task2.target


def test_alarm_device_intent():
    engine = IntentEngine()
    task = engine.parse("Set an alarm for 7 AM")
    assert task.task_type == TaskType.DIRECT_TOOL
    assert task.action == "scheduler.set_alarm"
    assert "7 AM" in task.target or "7 am" in task.target.lower()


def test_timer_device_intent():
    engine = IntentEngine()
    task = engine.parse("Set a timer for 10 minutes")
    assert task.task_type == TaskType.DIRECT_TOOL
    assert task.action == "scheduler.set_timer"
    assert "10 minutes" in task.target


def test_compound_with_music():
    engine = IntentEngine()
    planner = Planner()
    task = engine.parse("Open Notepad, then play Kesariya")
    assert task.task_type == TaskType.COMPOUND_PLAN
    assert len(task.parameters["sub_commands"]) == 2

    steps = planner.plan(task)
    assert len(steps) == 2
    assert steps[0].tool_or_action == "os.launch_app"
    assert steps[1].tool_or_action == "music.play"


def test_tool_router_fallthrough_on_skip():
    router = ToolRouter()

    # Tool 1 matches keyword "test" but declines by returning None
    def handler1(text: str):
        return None

    # Tool 2 matches keyword "test" but returns a skip marker
    def handler2(text: str):
        return "[tool2]: skipped"

    # Tool 3 matches keyword "test" and returns a real result
    def handler3(text: str):
        return "Tool 3 handled successfully!"

    router.register(Tool(name="tool1", description="t1", keywords=[r"\btest\b"], handler=handler1, priority=30))
    router.register(Tool(name="tool2", description="t2", keywords=[r"\btest\b"], handler=handler2, priority=20))
    router.register(Tool(name="tool3", description="t3", keywords=[r"\btest\b"], handler=handler3, priority=10))

    result = router.route("run test")
    assert result is not None
    tool_name, output = result
    assert tool_name == "tool3"
    assert output == "Tool 3 handled successfully!"


def test_tool_router_full_fallthrough():
    router = ToolRouter()

    def handler_skip(text: str):
        return None

    router.register(Tool(name="tool_none", description="none", keywords=[r"\bhello\b"], handler=handler_skip, priority=10))
    # Should fall through to None so LLM handles it
    assert router.route("hello there") is None


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
