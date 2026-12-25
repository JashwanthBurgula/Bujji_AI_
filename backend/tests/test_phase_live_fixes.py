"""
backend/tests/test_phase_live_fixes.py -- Regression tests from 87s live test video (2026-12-25).

Covers:
  - Intent precedence: tell me a joke / five facts / give me / who-what-why-how NEVER route to open_url
  - Explicit open YouTube / open Gemini / what time / search for X route accurately
  - URL validation rejects prose ('tell me a joke'), spaces, javascript:/file: schemes
  - Honest browser verification rejects unrelated browser windows & ERR_INVALID_URL tabs
  - Focus discipline: explicit open uses show_foreground=True; searches stay background & restore focus
  - Orb 'error' state, compact 180x180 bottom-right corner overlay, persistent state badge
  - Non-blocking mother-voice phrase-bank ack never blocks/crashes when uncached
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from actions import browser_launcher as bl
from actions.models import ActionType
from brain.smart_fallback import (
    _dispatch_action_payload,
    is_conversational_query,
    looks_like_action_request,
)
from intent.parser import parse_intent
from orb_bridge import VALID_ORB_STATES

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


# ---------------------------------------------------------------------------
# 1. Intent Precedence (Conversational NEVER becomes a URL)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "utterance",
    [
        "tell me a joke",
        "Bujji, tell me a joke",
        "tell me five facts about Hyderabad",
        "give me three reasons to learn Python",
        "what is machine learning",
        "why is the sky blue",
        "how does gravity work",
        "who is Alan Turing",
        "explain neural networks",
    ],
)
def test_conversational_queries_never_route_to_action_or_url(utterance):
    assert is_conversational_query(utterance) is True
    assert looks_like_action_request(utterance) is False
    # Even if an LLM hallucinated open_url, hard guard blocks it
    assert _dispatch_action_payload(
        {"action": "open_url", "target": utterance}, utterance
    ) is None


def test_required_six_lines_intent_routing():
    from tools import tool_router

    # 1. What time is it -> time tool, not browser
    with patch("tools.datetime_tool", return_value="It is 12:55 PM."):
        route = tool_router.route("what time is it")
    assert route is not None and route[0] != "action_engine"

    # 2. Open YouTube / Open Gemini -> explicit OPEN_URL
    it_yt = parse_intent("open YouTube")
    assert it_yt.intent == ActionType.OPEN_URL and it_yt.target == "youtube"
    it_gem = parse_intent("open Gemini")
    assert it_gem.intent in (ActionType.OPEN_APP, ActionType.OPEN_URL) and (it_gem.target or "").lower() == "gemini"

    # 3. Search for X -> action cue True
    assert looks_like_action_request("search for Hyderabad weather") is True
    assert is_conversational_query("search for Hyderabad weather") is False


# ---------------------------------------------------------------------------
# 2. Strict URL Validation Before Browser Launch
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "target,expect_valid",
    [
        ("tell me a joke", False),
        ("http://tell me a joke/", False),
        ("javascript:alert(1)", False),
        ("file:///C:/Windows/System32/cmd.exe", False),
        ("", False),
        ("notadomain", False),
        ("youtube", True),
        ("gemini", True),
        ("whatsapp web", True),
        ("github.com", True),
        ("https://www.youtube.com/results?search_query=python", True),
    ],
)
def test_validate_and_normalize_url(target, expect_valid):
    ok, _url, reason = bl.validate_and_normalize_url(target)
    assert ok is expect_valid, f"{target!r} -> ok={ok}, reason={reason!r}"


def test_open_url_refuses_prose_without_spawning_browser():
    with patch.object(bl, "_launch_browser_process") as mock_launch:
        res = bl.open_url("tell me a joke")
    assert res.success is False
    mock_launch.assert_not_called()


# ---------------------------------------------------------------------------
# 3. Honest Post-Launch Verification & Focus Discipline
# ---------------------------------------------------------------------------

def test_verify_browser_rejects_unrelated_or_error_windows():
    fake_wa = MagicMock()
    fake_wa.get_open_windows.return_value = [
        {"hwnd": 11, "title": "New Tab - Google Chrome"},
        {"hwnd": 12, "title": "ERR_INVALID_URL - tell me a joke"},
    ]
    with patch("platform.system", return_value="Windows"), \
         patch("computer.windows_agent.windows_agent", fake_wa):
        assert bl._verify_and_focus_browser_window(
            "youtube", timeout=0.2, show_foreground=False, prev_hwnd=99
        ) is False
        # Must restore previous foreground window on background attempt
        fake_wa.focus_window.assert_called_with(99)


def test_verify_browser_respects_show_foreground_flag():
    fake_wa = MagicMock()
    fake_wa.get_open_windows.return_value = [
        {"hwnd": 42, "title": "YouTube - Google Chrome"},
    ]
    with patch("platform.system", return_value="Windows"), \
         patch("computer.windows_agent.windows_agent", fake_wa):
        # Background mode -> does NOT focus YouTube (hwnd=42); restores prev_hwnd=99
        assert bl._verify_and_focus_browser_window(
            "youtube", timeout=0.2, show_foreground=False, prev_hwnd=99
        ) is True
        fake_wa.focus_window.assert_called_with(99)

        fake_wa.focus_window.reset_mock()
        # Explicit foreground mode -> focuses verified YouTube window (hwnd=42)
        assert bl._verify_and_focus_browser_window(
            "youtube", timeout=0.2, show_foreground=True, prev_hwnd=99
        ) is True
        fake_wa.focus_window.assert_called_with(42)


def test_action_router_explicit_open_is_foreground_and_search_is_background():
    from actions.action_router import ActionRouter
    from actions.models import ActionIntent, ActionResult

    router = ActionRouter(store=MagicMock())
    ok_res = ActionResult(success=True, action=ActionType.OPEN_URL, target="youtube", message="Opening youtube.")

    with patch("actions.action_router.open_url", return_value=ok_res) as mock_open:
        router.route(ActionIntent(intent=ActionType.OPEN_URL, target="youtube"))
        assert mock_open.call_args.kwargs.get("show_foreground") is True

    with patch("actions.action_router.search_youtube", return_value=ok_res) as mock_yt:
        router.route(ActionIntent(intent=ActionType.SEARCH_YOUTUBE, target="music"))
        assert mock_yt.call_args.kwargs.get("show_foreground", False) is False


# ---------------------------------------------------------------------------
# 4. Orb Corner Overlay, Error State, and State Badge
# ---------------------------------------------------------------------------

def test_orb_error_state_and_compact_corner_layout():
    assert "error" in VALID_ORB_STATES

    main_js = (REPO_ROOT / "orb" / "main.js").read_text(encoding="utf-8")
    assert "const WINDOW_SIZE = 180;" in main_js
    assert "screenWidth - WINDOW_SIZE - RIGHT_MARGIN" in main_js
    assert "focusable: false" in main_js
    assert "setIgnoreMouseEvents(true)" in main_js

    html = (REPO_ROOT / "orb" / "index.html").read_text(encoding="utf-8")
    assert 'id="stateBadge"' in html
    assert 'id="transcriptPill"' in html

    renderer = (REPO_ROOT / "orb" / "renderer.js").read_text(encoding="utf-8")
    assert "error: 'Error'" in renderer
    assert "const DISPLAY_SIZE = 180;" in renderer


# ---------------------------------------------------------------------------
# 5. Non-Blocking Ack & Error Orb Notification on Action Failure
# ---------------------------------------------------------------------------

def test_voice_loop_surfaces_action_error_on_orb_and_ignores_uncached_ack():
    import numpy as np
    import voice_loop

    fake_stt = MagicMock()
    fake_res = MagicMock()
    fake_res.accepted = True
    fake_res.rejection_reason = ""
    fake_res.text = "open badsite.invalid"
    fake_res.language = "en"
    fake_res.confidence = 0.92
    fake_res.is_ambiguous = False
    fake_stt.transcribe_numpy.return_value = fake_res

    fake_orb = MagicMock()
    fake_llm = MagicMock()

    with patch.dict("os.environ", {"BUJJI_MOTHER_VOICE_ENABLED": "1", "BUJJI_ENABLE_ACK_FILLER": "1"}), \
         patch.object(voice_loop.tool_router, "route", return_value=("action_engine", "I tried to open badsite, but could not verify that badsite loaded.")), \
         patch.object(voice_loop.hybrid_turn_manager, "play_acknowledgement", side_effect=RuntimeError("uncached")), \
         patch.object(voice_loop, "_synthesize_speech_responsive", return_value=b"WAV"), \
         patch.object(voice_loop, "_deliver_audio"):
        ok = voice_loop._run_turn(
            audio=np.zeros(1600, dtype=np.float32),
            stt=fake_stt,
            llm=fake_llm,
            tts_manager=MagicMock(),
            speaker=MagicMock(),
            turn=1,
            debug_timing=False,
            orb=fake_orb,
            wake_mode=True,
        )

    assert ok is True
    fake_orb.send.assert_any_call("error", 0.35)
