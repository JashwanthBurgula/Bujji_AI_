"""
backend/tests/test_phase_stale_and_latency.py -- Tests for stale-process guard, version banner,
and silent-gap fixes (Gemini 504 fast failover & non-blocking ContextSummariser).
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

from orb_bridge import OrbBridge
from version_info import build_version_banner, get_git_short_commit

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def test_version_banner_format_and_no_secrets():
    banner = build_version_banner(
        continuous_mode=True,
        stt_model="small",
        tts_routing_en="edge_tts",
        mother_voice_enabled=True,
        commit="8848d75",
    )
    assert banner.commit == "8848d75"
    assert "8848d75" in banner.short_label
    assert "cont" in banner.short_label
    assert "small" in banner.short_label
    assert "commit=8848d75" in banner.log_line
    assert "tts_active=mother_voice+" in banner.log_line

    # Real git lookup returns non-empty short hash inside repo
    assert get_git_short_commit(REPO_ROOT) != ""


def test_orb_bridge_set_meta_and_version_tag_assets():
    orb = OrbBridge(enabled=False)
    orb.set_meta("8848d75 · cont · small")
    assert orb._version_label == "8848d75 · cont · small"

    html = (REPO_ROOT / "orb" / "index.html").read_text(encoding="utf-8")
    assert 'id="versionTag"' in html
    main_js = (REPO_ROOT / "orb" / "main.js").read_text(encoding="utf-8")
    assert "orb-version" in main_js
    assert "WINDOW_SIZE}x${WINDOW_SIZE}" in main_js


def test_stop_bujji_bat_uses_process_tree_kill_and_reports_remaining():
    bat = (REPO_ROOT / "stop_bujji.bat").read_text(encoding="utf-8")
    assert "taskkill /PID" in bat and "/T /F" in bat
    assert "bujji-orb" in bat
    assert "Remaining processes: backend=" in bat


def test_gemini_504_fails_over_without_hanging_in_interactions():
    from llm.gemini import GeminiLLM

    fake_client = MagicMock()
    call_models = []

    def _gen_content(**kwargs):
        m = kwargs.get("model", "")
        call_models.append(m)
        if len(call_models) == 1:
            raise RuntimeError("504 DEADLINE_EXCEEDED: Deadline expired")
        resp = MagicMock()
        resp.text = "Why do programmers prefer dark mode? Light attracts bugs."
        return resp

    fake_client.models.generate_content.side_effect = _gen_content
    fake_client.interactions.create.side_effect = AssertionError(
        "interactions.create must be skipped on 504 transient failover!"
    )

    with patch("llm.gemini.get_gemini_pool") as mock_pool_fn:
        fake_pool = MagicMock()
        fake_pool.pool_size = 1
        fake_pool.get_key.return_value = None
        mock_pool_fn.return_value = fake_pool
        prov = GeminiLLM(api_key="test-key-placeholder", model="gemini-3.1-flash-lite", client=fake_client)
        reply = prov.generate("tell me a joke")

    assert "dark mode" in reply
    assert len(call_models) == 2
    fake_client.interactions.create.assert_not_called()


def test_context_summariser_runs_in_background_without_blocking_turn():
    import numpy as np
    import voice_loop

    started = threading.Event()
    release = threading.Event()

    fake_summariser = MagicMock()
    fake_summariser.summarise.side_effect = lambda _raw: (started.set(), release.wait(timeout=2.0), "summary")[2]

    fake_session = MagicMock()
    fake_session.needs_summarisation.return_value = True
    fake_session.get_overflow_turns_text.return_value = "old turns"
    fake_session.overflow_count = 3
    fake_session.get_history.return_value = []
    fake_session.get_overflow_summary.return_value = ""

    fake_stt = MagicMock()
    fake_res = MagicMock()
    fake_res.accepted = True
    fake_res.rejection_reason = ""
    fake_res.text = "tell me a joke"
    fake_res.language = "en"
    fake_res.confidence = 0.90
    fake_res.is_ambiguous = False
    fake_stt.transcribe_numpy.return_value = fake_res

    fake_llm = MagicMock()
    fake_llm.generate.return_value = "A joke!"

    t0 = time.perf_counter()
    with patch.object(voice_loop.tool_router, "route", return_value=None), \
         patch("brain.smart_fallback.try_smart_action_fallback", return_value=None), \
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
            session=fake_session,
            summariser=fake_summariser,
        )
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    release.set()

    assert ok is True
    assert started.wait(timeout=1.0)
    assert elapsed_ms < 1200.0, f"Turn blocked on summariser ({elapsed_ms:.1f}ms)!"
