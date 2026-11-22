"""
backend/tests/test_characterization_tool_router.py -- Characterization tests for ToolRouter.

Records the baseline routing behaviour of ToolRouter across 32 sample utterances,
covering direct fast-path tools, OS device actions, scheduled events, and conversational fallthrough.
All external side effects and LLMs are mocked.
"""
from __future__ import annotations

import pathlib
import sys
import pytest

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa: F401

from tools.registry import Tool, ToolRouter, tool_router
from tools.os_assistant import ACTION_ENGINE_KEYWORDS
from memory.reminders import ReminderStore
from platform_adapters.task_scheduler import InMemoryTaskScheduler, set_task_scheduler


@pytest.fixture(scope="module")
def setup_router():
    """Ensure standard runtime tools are registered for characterization using isolated stub handlers."""
    import shutil
    import tempfile

    # 1. Enforce in-memory scheduler
    set_task_scheduler(InMemoryTaskScheduler())

    # 2. Enforce isolated temporary database (never touch data/bujji_memory.db)
    temp_dir = tempfile.mkdtemp(prefix="char_test_")
    temp_db = pathlib.Path(temp_dir) / "test_memory.db"
    test_store = ReminderStore(user_id="test_user", db_path=temp_db)

    def stub_action_handler(text: str) -> str:
        lower = text.lower()
        if any(w in lower for w in ("timer", "alarm", "reminder")):
            return "[action_tool]: scheduler intent"
        return f"Action handled: {text}"

    # 3. Register action_engine and scheduler with isolated stub handlers to avoid real OS/handler side effects
    tool_router._tools = [t for t in tool_router._tools if t.name not in ("action_engine", "scheduler")]
    tool_router.register(Tool(
        name="action_engine",
        description="Device assistant",
        keywords=ACTION_ENGINE_KEYWORDS,
        handler=stub_action_handler,
        priority=25,
    ))
    tool_router.register(Tool(
        name="scheduler",
        description="Scheduler",
        keywords=[
            r"\bremind\s+me\b",
            r"\bset\s+(?:an?\s+)?alarm\b",
            r"\balarm\s+(?:at|for|in|after|tomorrow)\b",
            r"\bwake\s+me\s+up\b",
            r"\bset\s+(?:a\s+)?timer\b",
            r"\btimer\s+for\b",
            r"\bstart\s+(?:a\s+)?timer\b",
            r"\blist\s+(?:my\s+)?(?:alarm|reminder|timer)s?\b",
            r"\bcancel\s+(?:all\s+)?(?:alarm|reminder|timer)s?\b",
            r"\bhow\s+(?:much\s+)?time\s+(?:is\s+)?(?:left|remaining)\b",
            r"\breminder\b",
        ],
        handler=lambda text: f"Schedule handled: {text}",
        priority=20,
    ))

    yield tool_router

    # Cleanup temporary database
    test_store.close()
    try:
        shutil.rmtree(temp_dir)
    except Exception:
        pass


CHARACTERIZATION_SAMPLES = [
    # Category 1: System Time & Date (datetime)
    ("what time is it", "datetime", True),
    ("what is the date today", "datetime", True),
    ("current time", "datetime", True),
    ("what's the date", "datetime", True),

    # Category 2: Hardware Battery (battery)
    ("how much battery is left", "battery", True),
    ("battery level", "battery", True),
    ("battery status", "battery", True),

    # Category 3: Deterministic Math (calculator)
    ("calculate 25 * 14", "calculator", True),
    ("what is 10 plus 20", "calculator", True),
    ("calculate 100 / 4", "calculator", True),

    # Category 4: Volume Controls (action_engine at priority 25 takes volume up / mute; volume tool takes set volume to X)
    ("volume up", "action_engine", True),
    ("mute volume", "action_engine", True),
    ("set volume to 50", "volume", True),

    # Category 5: Clipboard (clipboard)
    ("what is on the clipboard", "clipboard", True),
    ("copy to clipboard", "clipboard", True),

    # Category 6: Application Launching (action_engine)
    ("open notepad", "action_engine", True),
    ("launch calculator", "action_engine", True),
    ("open chrome", "action_engine", True),
    ("open paint", "action_engine", True),

    # Category 7: Media & Music (action_engine)
    ("play some music", "action_engine", True),
    ("pause the music", "action_engine", True),
    ("next song", "action_engine", True),

    # Category 8: System Actions (action_engine)
    ("lock the screen", "action_engine", True),
    ("take a screenshot", "action_engine", True),

    # Category 9: Alarms & Timers (scheduler)
    ("set an alarm for 7 AM", "scheduler", True),
    ("wake me up at 6:30 AM", "scheduler", True),
    ("set a timer for 10 minutes", "scheduler", True),
    ("start a timer for 5 minutes", "scheduler", True),

    # Category 10: Fallthrough / No Tool Matched (returns None -> conversational LLM)
    ("explain how photosynthesis works", None, False),
    ("what is quantum computing", None, False),
    ("tell me a funny joke", None, False),
    ("who wrote hamlet", None, False),
    ("translate hello to telugu", None, False),
    ("what is the capital of France", None, False),
    ("how does a rocket engine work", None, False),
]


@pytest.mark.parametrize("utterance,expected_tool,should_match", CHARACTERIZATION_SAMPLES)
def test_characterization_utterance_routing(setup_router, utterance: str, expected_tool: str | None, should_match: bool):
    """Verify each characterization utterance routes to expected tool or falls through."""
    result = setup_router.route(utterance)
    if should_match:
        assert result is not None, f"Expected match for '{utterance}', got None"
        matched_name, _ = result
        assert matched_name == expected_tool, f"Expected tool '{expected_tool}' for '{utterance}', got '{matched_name}'"
    else:
        assert result is None, f"Expected fallthrough (None) for '{utterance}', got {result}"


def test_characterization_sample_count():
    """Ensure baseline test covers at least 30 sample utterances."""
    assert len(CHARACTERIZATION_SAMPLES) >= 30, f"Expected >= 30 samples, got {len(CHARACTERIZATION_SAMPLES)}"
