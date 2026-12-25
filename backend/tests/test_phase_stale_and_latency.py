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


def test_deliver_reply_with_streaming_tts_end_to_end(tmp_path: Path):
    """Regression: voice_loop._deliver_reply must never crash with missing 'threading'."""
    import voice_loop
    from tts.streamer import StreamingTTSPlayer
    from voice.contracts import TurnState
    from voice.metrics_store import TurnMetricsStore
    from voice.turn_manager import TurnManager

    played = []
    store = TurnMetricsStore(db_path=tmp_path / "deliver.db")
    tm = TurnManager(metrics_store=store)
    tm.open_session(language="en")
    tm.transition(TurnState.THINKING)

    player = StreamingTTSPlayer(
        synthesize_fn=lambda text, _lang: f"WAV:{text}".encode("utf-8"),
        play_fn=lambda wav, _ev: played.append(wav.decode("utf-8")),
        on_first_audio=lambda tid, ms: tm.record_stage_latency("first_audio_ms", ms) if tm.is_turn_active(tid) else None,
    )
    try:
        timings: dict[str, float] = {}
        with patch("stt.streaming.LiveBargeInMonitor.start", return_value=False):
            voice_loop._deliver_reply(
                "Hello Jashwanth. I am speaking cleanly now.",
                lang="en",
                tts_manager=MagicMock(),
                speaker=MagicMock(),
                wake_mode=True,
                timings=timings,
                turn_manager=tm,
                tts_streamer=player,
                endpoint_monotonic=time.perf_counter() - 0.05,
                cancel_event=tm.active_token.cancel_event,
            )
        tm.finish_turn(outcome="completed")
        assert len(played) >= 1
        rec = store.fetch_recent(limit=1)[0]
        assert rec.first_audio_ms is not None and rec.first_audio_ms >= 40.0
    finally:
        player.shutdown()


def test_gemini_http_timeout_at_least_10s():
    from llm.gemini import GEMINI_HTTP_TIMEOUT_MS, GeminiLLM

    assert GEMINI_HTTP_TIMEOUT_MS >= 10000
    captured = {}

    class _FakeHttpOptions:
        def __init__(self, **kwargs):
            captured.update(kwargs)

    with patch("llm.gemini.get_gemini_pool") as mock_pool_fn, \
         patch("llm.gemini.types.HttpOptions", _FakeHttpOptions), \
         patch("llm.gemini.genai.Client") as mock_client:
        fake_pool = MagicMock()
        fake_pool.pool_size = 1
        fake_pool.get_key.return_value = None
        mock_pool_fn.return_value = fake_pool
        GeminiLLM(api_key="test-key-placeholder", model="gemini-3.5-flash-lite", client=MagicMock())._create_genai_client("test-key-placeholder")
        assert mock_client.called
        assert captured.get("timeout", 0) >= 10000


def test_compound_open_youtube_and_tell_me_a_joke_executes_both():
    import numpy as np
    import voice_loop

    fake_stt = MagicMock()
    fake_res = MagicMock()
    fake_res.accepted = True
    fake_res.rejection_reason = ""
    fake_res.text = "open YouTube and tell me a joke"
    fake_res.language = "en"
    fake_res.confidence = 0.72
    fake_res.is_ambiguous = False
    fake_stt.transcribe_numpy.return_value = fake_res

    fake_llm = MagicMock()
    fake_llm.generate.return_value = "Why did the dev go broke? He used up all his cache."
    spoken_texts = []

    with patch.object(voice_loop.tool_router, "route", return_value=("action_engine", "Opening YouTube.")), \
         patch.object(voice_loop, "_synthesize_speech_responsive", side_effect=lambda *_a, **kw: (spoken_texts.append(kw["text"]), b"WAV")[1]), \
         patch.object(voice_loop, "_deliver_audio"):
        ok = voice_loop._run_turn(
            audio=np.zeros(1600, dtype=np.float32),
            stt=fake_stt,
            llm=fake_llm,
            tts_manager=MagicMock(),
            speaker=MagicMock(),
            turn=1,
            debug_timing=False,
        )

    assert ok is True
    fake_llm.generate.assert_called_once()
    assert "Opening YouTube." in spoken_texts[0]
    assert "cache" in spoken_texts[0]
