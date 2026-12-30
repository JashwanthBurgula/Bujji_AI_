"""Regression tests reproducing the exact live-test failures from 2026-12-30."""

from __future__ import annotations

from pathlib import Path

from actions.app_launcher import _find_local_document
from kernel_bridge.guard import KernelGuard
from stt.resolver import FuzzyCommandResolver


def test_presentation_mode_is_allowed_by_kernel_guard():
    guard = KernelGuard()
    res = guard.check("presentation_mode", {"text": "next slide"}, target="next slide", raw_text="next slide")
    assert res.allowed is True
    assert res.effective_risk == "SAFE"


def test_fuzzy_resolver_never_rewrites_market_ai_ppt_to_claude_ai():
    resolver = FuzzyCommandResolver()
    for utterance in (
        "Bujji, open Market AI PPPT",
        "Bujji, open Market AI Analysis PPPT",
        "Open Market AI TeamLade presentation",
        "Bujji, open Market AI PPT",
    ):
        res = resolver.resolve(utterance)
        assert "claude" not in res.resolved_text.lower(), f"Misresolved {utterance!r} -> {res.resolved_text!r}"
        assert res.status == "unmatched"

    # Real app typos still resolve cleanly
    assert resolver.resolve("open whatsap").target_canonical == "whatsapp"
    assert resolver.resolve("Bujji, open claude ai").target_canonical == "claude ai"


def test_local_document_finder_matches_market_ai_pptx_and_bytesentinel(tmp_path: Path):
    desk = tmp_path / "Desktop"
    docs = tmp_path / "Documents"
    desk.mkdir()
    docs.mkdir()
    market_ppt = desk / "MarketAI_AI_TeamLead_Presentation.pptx"
    sentinel_ppt = docs / "ByteSentinel_AI_Partition - Repaired.pptx"
    market_ppt.write_bytes(b"ppt")
    sentinel_ppt.write_bytes(b"ppt")

    assert _find_local_document("Market AI PPPT", search_dirs=[desk, docs]) == market_ppt
    assert _find_local_document("Market AI TeamLade presentation", search_dirs=[desk, docs]) == market_ppt
    assert _find_local_document("Market AI Analysis PPPT", search_dirs=[desk, docs]) == market_ppt
    assert _find_local_document("ByteSentinel PPT", search_dirs=[desk, docs]) == sentinel_ppt
    assert _find_local_document("Bujji sentinel PPT", search_dirs=[desk, docs]) == sentinel_ppt
    assert _find_local_document("Bujji sentinel AI partion PPT", search_dirs=[desk, docs]) == sentinel_ppt
    # Plain app launch queries with no doc hint do NOT match documents
    assert _find_local_document("chrome", search_dirs=[desk, docs]) is None
    assert _find_local_document("claude ai", search_dirs=[desk, docs]) is None

    # Phonetic repair: Whisper 'Bujji sentinel' -> 'ByteSentinel'
    from brain.wake_normalizer import canonicalize_asr_text
    assert canonicalize_asr_text("open Bujji sentinel ai partion PPT") == "open ByteSentinel ai partion PPT"
    assert canonicalize_asr_text("open bite sentinel ppt") == "open ByteSentinel ppt"


def test_windows_agent_presses_real_f5_home_end_and_refuses_unknown_multi_char():
    from unittest.mock import MagicMock
    from pynput.keyboard import Key
    from computer.windows_agent import WindowsAgent

    wa = WindowsAgent()
    wa.keyboard = MagicMock()
    assert wa.press_key("f5") is True
    wa.keyboard.press.assert_called_with(Key.f5)
    wa.keyboard.type.assert_not_called()

    assert wa.press_key("home") is True
    wa.keyboard.press.assert_called_with(Key.home)
    assert wa.press_key("end") is True
    wa.keyboard.press.assert_called_with(Key.end)

    # Must NEVER type unknown multi-char key names onto a live slide
    wa.keyboard.reset_mock()
    assert wa.press_key("bogus_key") is False
    wa.keyboard.type.assert_not_called()


def test_presentation_natural_english_and_silent_result():
    from unittest.mock import patch
    from kernel.perception import ActiveWindowInfo, PresentationAction, parse_presentation_command
    from tools.presentation_tool import SILENT_RESULT, presentation_tool_handler

    assert parse_presentation_command("previous slide") == PresentationAction.PREV_SLIDE
    assert parse_presentation_command("Bujji, previous") == PresentationAction.PREV_SLIDE
    assert parse_presentation_command("go to previous slide") == PresentationAction.PREV_SLIDE
    assert parse_presentation_command("back slide") == PresentationAction.PREV_SLIDE
    assert parse_presentation_command("go back") == PresentationAction.PREV_SLIDE
    assert parse_presentation_command("last slide") == PresentationAction.PREV_SLIDE
    assert parse_presentation_command("start slideshow") == PresentationAction.START_SLIDESHOW
    assert parse_presentation_command("go full screen") == PresentationAction.START_SLIDESHOW
    assert parse_presentation_command("next one") == PresentationAction.NEXT_SLIDE
    assert parse_presentation_command("final slide") == PresentationAction.LAST_SLIDE

    ppt = ActiveWindowInfo(hwnd=7, app_name="POWERPNT", process_name="POWERPNT.EXE", window_title="MarketAI.pptx - PowerPoint")
    with patch("kernel.perception.service.get_active_window_info", return_value=ppt), \
         patch("computer.windows_agent.windows_agent.press_key", return_value=True) as mock_key:
        assert presentation_tool_handler("previous slide") == SILENT_RESULT
        mock_key.assert_called_with("left")
        assert presentation_tool_handler("start presentation") == SILENT_RESULT
        mock_key.assert_called_with("f5")
