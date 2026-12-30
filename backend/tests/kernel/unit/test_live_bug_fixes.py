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
    # Plain app launch queries with no doc hint do NOT match documents
    assert _find_local_document("chrome", search_dirs=[desk, docs]) is None
    assert _find_local_document("claude ai", search_dirs=[desk, docs]) is None
