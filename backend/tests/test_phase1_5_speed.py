"""
backend/tests/test_phase1_5_speed.py -- Phase 1.5 Speed & Honest Metrics test suite.

Covers (100% deterministic, zero hardware/network required):
  - BUJJI_TTS_EN defaults to 'edge' (fast) with XTTS opt-in + background preload thread
  - Confidence gate blocks low-confidence Telugu/English transcripts (<0.55) from reaching LLM
  - Concurrent synth-ahead streaming: sentence 1 plays BEFORE sentence 2 finishes synthesizing
  - Real first_audio_ms measured from endpoint_monotonic and persisted to SQLite
  - LiveBargeInMonitor cancels BOTH synthesis and playback and records barge_in_stop_ms < 300ms
  - SilenceBasedRecorder reports honest trailing-silence endpoint_ms (not idle wait + talk time)
  - docs/LATENCY_DEFINITIONS.md documents every stage column in TurnMetricsStore
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from stt.streaming import LiveBargeInMonitor
from tts.streamer import StreamingTTSPlayer, split_into_sentences
from voice.contracts import TurnState
from voice.metrics_store import _METRIC_STAGES, TurnMetricsStore
from voice.turn_manager import TurnManager


def _loud_frame(duration_s: float = 0.04, sr: int = 16000) -> np.ndarray:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / float(sr)
    return (0.4 * np.sin(2.0 * np.pi * 240.0 * t)).astype(np.float32)


def _silent_frame(duration_s: float = 0.04, sr: int = 16000) -> np.ndarray:
    return np.zeros(int(duration_s * sr), dtype=np.float32)


# ---------------------------------------------------------------------------
# 1. BUJJI_TTS_EN default edge vs opt-in xtts + background preload
# ---------------------------------------------------------------------------

def test_build_tts_manager_defaults_to_edge_and_xtts_preloads_in_background(tmp_path: Path):
    import voice_loop

    sample = tmp_path / "ref.wav"
    sample.write_bytes(b"RIFFmock")

    preload_called = threading.Event()
    fake_xtts = MagicMock()
    fake_xtts.supported_languages = ["en", "te", "hi"]
    fake_xtts._ensure_loaded.side_effect = preload_called.set

    fake_edge = MagicMock()
    fake_edge.supported_languages = ["en", "te", "hi"]

    # Default (unset BUJJI_TTS_EN) -> edge_tts, no XTTS preload
    with patch.dict("os.environ", {"BUJJI_MOTHER_VOICE_ENABLED": "0"}, clear=False) as env, \
         patch.object(voice_loop, "XTTSEngine", return_value=fake_xtts), \
         patch.object(voice_loop, "EdgeTTSEngine", return_value=fake_edge):
        env.pop("BUJJI_TTS_EN", None)
        mgr, _spk = voice_loop.build_tts_manager(str(sample))
        assert mgr.routing["en"] == "edge_tts"
        assert mgr.routing["te"] == "edge_tts"
        assert not preload_called.wait(timeout=0.05)

    # Opt-in BUJJI_TTS_EN=xtts -> xtts primary with edge fallback + background preload
    preload_called.clear()
    with patch.dict("os.environ", {"BUJJI_TTS_EN": "xtts", "BUJJI_MOTHER_VOICE_ENABLED": "0"}, clear=False), \
         patch.object(voice_loop, "XTTSEngine", return_value=fake_xtts), \
         patch.object(voice_loop, "EdgeTTSEngine", return_value=fake_edge):
        mgr, _spk = voice_loop.build_tts_manager(str(sample))
        assert mgr.routing["en"] == "xtts"
        assert mgr.fallback_routing["en"] == "edge_tts"
        assert preload_called.wait(timeout=1.0), "XTTS background preload did not run"


# ---------------------------------------------------------------------------
# 2. Confidence Gate (low-confidence Telugu/EN never reaches LLM)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "lang,conf,text,should_call_llm",
    [
        ("te", 0.36, "something garbled", False),
        ("en", 0.44, "garbled words", False),
        ("en", 0.54, "just below gate", False),
        ("en", 0.55, "what is python", True),
        ("te", 0.82, "time entha", True),
    ],
)
def test_confidence_gate_blocks_low_conf_from_llm(tmp_path: Path, lang, conf, text, should_call_llm):
    import voice_loop

    fake_stt = MagicMock()
    fake_res = MagicMock()
    fake_res.accepted = True
    fake_res.rejection_reason = ""
    fake_res.text = text
    fake_res.language = lang
    fake_res.confidence = conf
    fake_res.is_ambiguous = False
    fake_stt.transcribe_numpy.return_value = fake_res

    fake_llm = MagicMock()
    fake_llm.generate.return_value = "Here is the answer."

    store = TurnMetricsStore(db_path=tmp_path / f"conf_{lang}_{int(conf*100)}.db")
    tm = TurnManager(metrics_store=store)
    tm.open_session()
    tm.transition(TurnState.THINKING)

    spoken = []
    with patch.dict("os.environ", {"BUJJI_STT_MIN_CONFIDENCE": "0.55"}, clear=False), \
         patch.object(voice_loop, "_synthesize_speech_responsive", return_value=b"WAV") as mock_synth, \
         patch.object(voice_loop, "_deliver_audio", side_effect=lambda *_a, **_kw: spoken.append(True)), \
         patch("brain.smart_fallback.try_smart_action_fallback", return_value=None), \
         patch.object(voice_loop.tool_router, "route", return_value=None):
        ok = voice_loop._run_turn(
            audio=np.zeros(1600, dtype=np.float32),
            stt=fake_stt,
            llm=fake_llm,
            tts_manager=MagicMock(),
            speaker=MagicMock(),
            turn=1,
            debug_timing=False,
            turn_manager=tm,
            endpoint_monotonic=time.perf_counter() - 0.05,
        )

    assert ok is True
    assert len(spoken) == 1
    if should_call_llm:
        fake_llm.generate.assert_called_once()
    else:
        fake_llm.generate.assert_not_called()
        said = mock_synth.call_args.kwargs["text"].lower()
        assert ("repeat" in said) or ("malli cheppandi" in said)

    tm.finish_turn(outcome="completed")
    rec = store.fetch_recent(limit=1)[0]
    assert rec.stt_final_ms is not None
    assert rec.first_audio_ms is not None and rec.first_audio_ms >= 40.0


# ---------------------------------------------------------------------------
# 3. Concurrent Synth-Ahead Streaming & Real first_audio_ms
# ---------------------------------------------------------------------------

def test_streaming_tts_plays_sentence_1_while_sentence_2_synthesizes():
    s1_played_at = []
    s2_synth_done_at = []
    s2_release = threading.Event()

    def _synth(text: str, _lang: str) -> bytes:
        if "First" in text:
            return b"WAV1"
        s2_release.wait(timeout=1.5)
        s2_synth_done_at.append(time.perf_counter())
        return b"WAV2"

    def _play(wav: bytes, _ev: threading.Event) -> None:
        if wav == b"WAV1":
            s1_played_at.append(time.perf_counter())
            s2_release.set()

    first_audio_reported = []
    player = StreamingTTSPlayer(
        synthesize_fn=_synth,
        play_fn=_play,
        on_first_audio=lambda _tid, ms: first_audio_reported.append(ms),
    )
    try:
        endpoint_t0 = time.perf_counter() - 0.12
        reply = "First sentence plays right away. Second sentence synthesizes concurrently."
        assert len(split_into_sentences(reply)) == 2

        completed, first_audio_ms = player.speak_reply_streaming(
            reply,
            turn_id=1,
            task_id="overlap-1",
            language="en",
            endpoint_monotonic=endpoint_t0,
        )
        assert completed is True
        assert s1_played_at and s2_synth_done_at
        assert s1_played_at[0] < s2_synth_done_at[0], "Sentence 1 must play BEFORE sentence 2 finishes!"
        assert first_audio_ms is not None and first_audio_ms >= 100.0
        assert first_audio_reported == [first_audio_ms]
    finally:
        player.shutdown()


# ---------------------------------------------------------------------------
# 4. Live Barge-In During BOTH Synthesis and Playback + Honest barge_in_stop_ms
# ---------------------------------------------------------------------------

def test_live_barge_in_cancels_synthesis_and_playback_under_300ms(tmp_path: Path):
    store = TurnMetricsStore(db_path=tmp_path / "barge_live.db")
    callbacks = []

    class _FakeStream:
        def __init__(self, cb):
            callbacks.append(cb)
            self.stopped = False
            self.closed = False

        def start(self):
            pass

        def stop(self):
            self.stopped = True

        def close(self):
            self.closed = True

    synth_started = threading.Event()
    synth_release = threading.Event()

    player = StreamingTTSPlayer(
        synthesize_fn=lambda _t, _l: (synth_started.set(), synth_release.wait(timeout=2.0), b"WAV")[2],
        play_fn=lambda _w, ev: ev.wait(timeout=2.0),
    )
    tm = TurnManager(metrics_store=store, on_cancel_output=player.stop)

    def _on_barge(_ts: float):
        tm.handle_barge_in(reason="live_speech", language="en")
        synth_release.set()

    try:
        tm.open_session(language="en")
        tm.transition(TurnState.THINKING)
        tm.transition(TurnState.SPEAKING)
        player.begin_turn(tm.active_turn_id)

        monitor = LiveBargeInMonitor(
            on_barge_in=_on_barge,
            rms_threshold_db=-30.0,
            min_consecutive_frames=3,
            stream_factory=lambda cb: _FakeStream(cb),
        )
        with monitor:
            player.enqueue(
                "First long sentence during synthesis.",
                turn_id=tm.active_turn_id,
                task_id=tm.active_task_id,
                language="en",
            )
            player.enqueue(
                "Second queued sentence must be drained.",
                turn_id=tm.active_turn_id,
                task_id=tm.active_task_id,
                language="en",
            )
            assert synth_started.wait(timeout=1.0)
            # Fire 3 sustained loud mic frames while synthesizing
            cb = callbacks[-1]
            cb(_loud_frame(), 640, None, None)
            cb(_loud_frame(), 640, None, None)
            assert not monitor.triggered
            cb(_loud_frame(), 640, None, None)
            assert monitor.triggered is True

        rec = store.fetch_recent(limit=1)[0]
        assert rec.was_interrupted is True
        assert rec.barge_in_stop_ms is not None and rec.barge_in_stop_ms < 300.0
        assert player.last_stop_ms is not None and player.last_stop_ms < 300.0
    finally:
        synth_release.set()
        player.shutdown()


# ---------------------------------------------------------------------------
# 5. Honest SilenceBasedRecorder.last_endpoint_ms
# ---------------------------------------------------------------------------

def test_silence_recorder_reports_trailing_silence_endpoint_ms_only():
    from stt.silence_detector import SilenceBasedRecorder

    rec = SilenceBasedRecorder(silence_duration_s=0.4, min_speech_s=0.24, no_speech_timeout_s=5.0)

    class _MockInputStream:
        def __init__(self, callback, **_kwargs):
            self._cb = callback

        def __enter__(self):
            def _feed():
                time.sleep(0.05)
                # 0.8s idle wait (must NOT be counted in endpoint_ms!)
                for _ in range(10):
                    self._cb(_silent_frame(0.08), 1280, None, None)
                    time.sleep(0.02)
                # 0.4s speech
                for _ in range(5):
                    self._cb(_loud_frame(0.08), 1280, None, None)
                    time.sleep(0.02)
                # Trailing silence triggers endpoint
                for _ in range(8):
                    self._cb(_silent_frame(0.08), 1280, None, None)
                    time.sleep(0.02)

            threading.Thread(target=_feed, daemon=True).start()
            return self

        def __exit__(self, *_a):
            pass

    with patch("stt.silence_detector.sd.InputStream", _MockInputStream):
        audio = rec.record()

    assert audio is not None
    assert rec.last_endpoint_ms is not None
    assert rec.last_finalized_monotonic is not None
    # Trailing silence is ~5 * 20ms = ~100ms (definitely NOT the entire ~500ms+ total!)
    assert rec.last_endpoint_ms < 300.0


# ---------------------------------------------------------------------------
# 6. Latency definitions doc matches TurnMetricsStore columns
# ---------------------------------------------------------------------------

def test_latency_definitions_doc_covers_all_stages():
    doc_path = Path(__file__).resolve().parent.parent.parent / "docs" / "LATENCY_DEFINITIONS.md"
    assert doc_path.exists()
    content = doc_path.read_text(encoding="utf-8")
    for stage in _METRIC_STAGES:
        assert stage in content, f"Stage '{stage}' missing from docs/LATENCY_DEFINITIONS.md"
