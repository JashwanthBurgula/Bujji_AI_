"""
tests/test_copilot.py — Test suite for Bujji Code Copilot (Phase 1, 2, 3, 4).
"""
import json
import pytest
from pathlib import Path

from tools.copilot_tool import copilot_tool_handler, COPILOT_KEYWORDS, _resolve_project, _parse_open_file
from tools.screen_vision_tool import screen_vision_handler, SCREEN_VISION_KEYWORDS
from copilot import bridge
from copilot.analyzer import _build_user_prompt, _clean_json_response
from copilot.logger import log_action, _get_log_path


def test_copilot_keywords_registered():
    assert len(COPILOT_KEYWORDS) >= 10
    assert any("open" in kw for kw in COPILOT_KEYWORDS)
    assert any("analy" in kw for kw in COPILOT_KEYWORDS)
    assert any("fix" in kw for kw in COPILOT_KEYWORDS)


def test_screen_vision_keywords_registered():
    assert len(SCREEN_VISION_KEYWORDS) >= 5
    assert any("screen" in kw for kw in SCREEN_VISION_KEYWORDS)
    assert screen_vision_handler("what is the weather today") is None


def test_resolve_project():
    bujji_path = _resolve_project("bujji")
    assert bujji_path is not None
    assert "Bujji" in bujji_path

    backend_path = _resolve_project("backend")
    assert backend_path is not None
    assert "backend" in backend_path

    # Fuzzy match
    fuzzy_path = _resolve_project("buji")
    assert fuzzy_path is not None


def test_parse_open_file():
    p, l = _parse_open_file("open file voice_loop.py on line 42")
    assert p == "voice_loop.py"
    assert l == 42

    p2, l2 = _parse_open_file("open file backend/tools/copilot_tool.py")
    assert p2 == "backend/tools/copilot_tool.py"
    assert l2 is None

    # Noise tokens
    assert _parse_open_file("open file on line 5") is None


def test_copilot_tool_handler_dry():
    # Project open
    res_proj = copilot_tool_handler("Bujji, open bujji")
    assert "Opening" in res_proj

    # File open
    res_file = copilot_tool_handler("open file backend/voice_loop.py on line 10")
    assert "Opening" in res_file
    assert "line 10" in res_file

    # Analyse (can be live analysis if VS Code bridge is connected, or bridge warning)
    res_ana = copilot_tool_handler("analyse this code")
    assert any(term in res_ana.lower() for term in ["bridge", "editor", "potential", "bug", "code", "report"])

    # Fix (returns fix summary, confirmation prompt if >20 lines, or unanalyzed message)
    res_fix = copilot_tool_handler("fix it")
    assert any(term in res_fix.lower() for term in ["analyzed", "bugs", "fixed", "verification", "check", "confirm", "lines", "code", "file", "project"])


def test_clean_json_response():
    raw_markdown = """```json
{
  "bugs": [],
  "missing_logic": [],
  "rating": {"overall": 9.5},
  "summary": "Looks great."
}
```"""
    parsed = _clean_json_response(raw_markdown)
    assert parsed["rating"]["overall"] == 9.5
    assert parsed["summary"] == "Looks great."


def test_logger_action():
    log_action("test_action", "sample.py", "success", {"extra": 123})
    log_path = _get_log_path()
    assert log_path.exists()
    with open(log_path, encoding="utf-8") as f:
        lines = f.readlines()
        assert len(lines) > 0
        last = json.loads(lines[-1])
        assert last["action"] == "test_action"
        assert last["outcome"] == "success"
