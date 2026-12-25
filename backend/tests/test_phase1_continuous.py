"""
backend/tests/test_phase1_continuous.py -- v3 Phase 1 Continuous Conversation test suite.

Covers (100% deterministic, zero hardware/network required):
  - Pydantic v2 contracts & typed BujjiError subclasses
  - SQLite TurnMetricsStore persistence, filtering, and p50/p95 summarization
  - TurnManager state machine, session open/close/timeout, steering (EN + TE), barge-in <200ms
  - SemanticEndpointDetector & BargeInDetector (including echo suppression gating)
  - StreamingSTTSession partials, final transcript, cancellation, error wrapping
  - SentenceChunker (EN + Indic punctuation) & StreamingTTSPlayer stale-turn rejection/stop <200ms
  - OrbBridge 'acting' state & send_transcript() compatibility
  - CONTINUOUS_MODE feature flag defaults OFF
  - Scripted multi-turn conversation + measured mock-pipeline latency report
"""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import List, Optional, Tuple
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from core.errors import BujjiError
from orb_bridge import VALID_ORB_STATES, OrbBridge
from stt.streaming import (
    BargeInDetector,
    SemanticEndpointDetector,
    StreamingSTTSession,
    is_incomplete_utterance,
)
from tts.streamer import SentenceChunker, StreamingTTSPlayer
from voice.contracts import (
    SteeringAction,
    StreamingSTTError,
    StreamingTTSError,
    TranscriptEvent,
    TurnEvent,
    TurnMetrics,
    TurnState,
    VoiceSessionError,
)
from voice.metrics_store import TurnMetricsStore
from voice.turn_manager import TurnManager, classify_steering


# ---------------------------------------------------------------------------
# Helpers (deterministic in-memory fakes)
# ---------------------------------------------------------------------------

def _speech_chunk(duration_s: float = 0.1, sr: int = 16000, amp: float = 0.25) -> np.ndarray:
    t = np.arange(int(duration_s * sr), dtype=np.float32) / float(sr)
    return (amp * np.sin(2.0 * np.pi * 220.0 * t)).astype(np.float32)


def _silence_chunk(duration_s: float = 0.1, sr: int = 16000) -> np.ndarray:
    return np.zeros(int(duration_s * sr), dtype=np.float32)


class _FakePartialRecognizer:
    def __init__(self, sequence: List[Optional[str]]) -> None:
        self._seq = list(sequence)
        self.reset_called = False

    def accept_chunk(self, chunk: np.ndarray, sample_rate: int) -> Optional[str]:
        if not self._seq:
            return None
        return self._seq.pop(0)

    def reset(self) -> None:
        self.reset_called = True


class _FakeFinalTranscriber:
    def __init__(
        self,
        text: str = "open chrome",
        language: str = "en",
        confidence: float = 0.94,
        fail: bool = False,
    ) -> None:
        self._text = text
        self._language = language
        self._confidence = confidence
        self._fail = fail

    def transcribe_buffer(
        self, audio: np.ndarray, sample_rate: int, language: Optional[str] = None
    ) -> Tuple[str, str, Optional[float]]:
        if self._fail:
            raise RuntimeError("whisper crash")
        return self._text, self._language, self._confidence


class _FakeEchoSuppressor:
    def __init__(self, suppressed: bool) -> None:
        self._suppressed = suppressed

    def is_suppressed(self) -> bool:
        return self._suppressed


# ---------------------------------------------------------------------------
# 1. Contracts & Typed Errors
# ---------------------------------------------------------------------------

def test_contracts_and_typed_errors():
    ev = TranscriptEvent(turn_id=1, task_id="turn-abc", text="hi", is_final=False, latency_ms=42.5)
    assert ev.engine == "unknown"
    assert ev.is_final is False

    for err in (
        VoiceSessionError("session failed"),
        StreamingSTTError("stt failed"),
        StreamingTTSError("tts failed"),
    ):
        assert isinstance(err, BujjiError)
        assert err.recoverable is True
        assert err.get_spoken_message("en")
        assert err.get_spoken_message("te")


# ---------------------------------------------------------------------------
# 2. SQLite TurnMetricsStore & p50/p95 summarization + CLI
# ---------------------------------------------------------------------------

def test_metrics_store_persists_and_summarizes_percentiles(tmp_path: Path):
    db_file = tmp_path / "metrics.db"
    store = TurnMetricsStore(db_path=db_file)

    empty = store.summarize()
    assert empty.total_turns == 0
    assert empty.stages == []

    # Seed 10 known values (100..1000 ms) so p50/p95 are exact
    for i in range(1, 11):
        store.record(
            TurnMetrics(
                task_id=f"t-{i}",
                turn_id=i,
                session_id="sess-A" if i <= 8 else "sess-B",
                language="te" if i % 2 == 0 else "en",
                stt_engine="faster_whisper",
                tts_engine="xtts",
                first_partial_ms=float(i * 10),
                first_audio_ms=float(i * 100),
                barge_in_stop_ms=15.0 if i == 3 else None,
                total_turn_ms=float(i * 150),
                was_interrupted=(i == 3),
                outcome="interrupted" if i == 3 else "completed",
            )
        )

    report = store.summarize()
    assert report.total_turns == 10
    assert report.interrupted_turns == 1

    by_stage = {s.stage: s for s in report.stages}
    assert by_stage["first_audio_ms"].count == 10
    assert by_stage["first_audio_ms"].p50_ms == pytest.approx(550.0, abs=0.1)
    assert by_stage["first_audio_ms"].p95_ms == pytest.approx(955.0, abs=0.1)
    assert by_stage["barge_in_stop_ms"].count == 1
    assert by_stage["barge_in_stop_ms"].p50_ms == 15.0

    # Session filter
    sess_b = store.summarize(session_id="sess-B")
    assert sess_b.total_turns == 2

    # CLI --json output works end-to-end
    backend_dir = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, "-m", "voice.metrics_store", "--db", str(db_file), "--json"],
        cwd=str(backend_dir),
        capture_output=True,
        text=True,
        check=True,
        timeout=15,
    )
    parsed = json.loads(proc.stdout)
    assert parsed["total_turns"] == 10


# ---------------------------------------------------------------------------
# 3. TurnManager State Machine, Timeout, Barge-In, Steering
# ---------------------------------------------------------------------------

def test_turn_manager_lifecycle_and_invalid_transition(tmp_path: Path):
    transitions: List[TurnEvent] = []
    store = TurnMetricsStore(db_path=tmp_path / "tm.db")
    tm = TurnManager(
        silence_timeout_s=60.0,
        metrics_store=store,
        on_state_change=transitions.append,
    )

    assert tm.state == TurnState.IDLE
    assert tm.session_active is False

    # Cannot jump directly from IDLE -> ACTING
    with pytest.raises(VoiceSessionError):
        tm.transition(TurnState.ACTING)

    # Cannot start turn while inactive
    with pytest.raises(VoiceSessionError):
        tm.start_new_turn()

    tok = tm.open_session(reason="wake_word", language="en")
    assert tm.state == TurnState.LISTENING
    assert tm.is_turn_active(tok.turn_id) is True

    tm.transition(TurnState.THINKING, reason="final_stt")
    tm.record_stage_latency("first_partial_ms", 120.0)
    tm.record_stage_latency("first_audio_ms", 410.0)
    tm.transition(TurnState.ACTING, reason="run_tool")
    tm.transition(TurnState.SPEAKING, reason="tts")
    metrics = tm.finish_turn(outcome="completed")

    assert metrics is not None
    assert metrics.first_partial_ms == 120.0
    assert tm.state == TurnState.LISTENING

    tm.close_session(reason="bye")
    assert tm.state == TurnState.IDLE
    assert tm.session_active is False
    assert [e.to_state for e in transitions[:5]] == [
        TurnState.LISTENING,
        TurnState.THINKING,
        TurnState.ACTING,
        TurnState.SPEAKING,
        TurnState.LISTENING,
    ]
    assert store.summarize().total_turns >= 1


def test_turn_manager_silence_timeout():
    now = [100.0]
    tm = TurnManager(silence_timeout_s=60.0, clock=lambda: now[0])
    tm.open_session()
    assert tm.check_timeout() is False

    now[0] = 159.0
    assert tm.check_timeout() is False

    tm.touch_activity()
    now[0] = 200.0
    assert tm.check_timeout() is False

    now[0] = 265.0
    assert tm.check_timeout() is True
    assert tm.state == TurnState.IDLE
    assert tm.session_active is False


def test_turn_manager_barge_in_cancels_and_persists_stop_latency(tmp_path: Path):
    cancelled = []
    barge_events = []
    store = TurnMetricsStore(db_path=tmp_path / "barge.db")
    tm = TurnManager(
        metrics_store=store,
        on_cancel_output=lambda: cancelled.append(True),
        on_barge_in=barge_events.append,
    )

    tok1 = tm.open_session(language="en")
    tm.transition(TurnState.THINKING)
    tm.transition(TurnState.SPEAKING)
    time.sleep(0.02)

    ev = tm.handle_barge_in(reason="user_speech", language="te")
    assert tok1.is_cancelled is True
    assert tm.is_turn_active(tok1.turn_id) is False
    assert tm.is_turn_active(ev.new_turn_id) is True
    assert ev.interrupted_turn_id == tok1.turn_id
    assert ev.from_state == TurnState.SPEAKING
    assert ev.stop_latency_ms is not None and ev.stop_latency_ms < 200.0
    assert len(cancelled) == 1
    assert len(barge_events) == 1

    rec = store.fetch_recent(limit=1)[0]
    assert rec.was_interrupted is True
    assert rec.outcome == "interrupted"
    assert rec.barge_in_stop_ms is not None and rec.barge_in_stop_ms < 200.0
    assert rec.total_turn_ms is not None and rec.total_turn_ms >= 15.0


@pytest.mark.parametrize(
    "text,expected_action,expected_hint,expected_idx",
    [
        ("bye bujji", SteeringAction.CLOSE_SESSION, None, None),
        ("stop listening", SteeringAction.CLOSE_SESSION, None, None),
        ("బై బుజ్జి", SteeringAction.CLOSE_SESSION, None, None),
        ("stop", SteeringAction.STOP, None, None),
        ("aapu", SteeringAction.STOP, None, None),
        ("ఆపు", SteeringAction.STOP, None, None),
        ("not him, the other Ravi", SteeringAction.REDIRECT, "the other Ravi", None),
        ("kaadu, Ravi Kumar", SteeringAction.REDIRECT, "Ravi Kumar", None),
        ("do the second one first", SteeringAction.REORDER, None, 2),
        ("open youtube", SteeringAction.NONE, None, None),
    ],
)
def test_classify_steering_en_and_te(text, expected_action, expected_hint, expected_idx):
    cmd = classify_steering(text)
    assert cmd.action == expected_action
    assert cmd.target_hint == expected_hint
    assert cmd.priority_index == expected_idx


def test_turn_manager_apply_steering():
    tm = TurnManager()
    tm.open_session()
    tm.transition(TurnState.THINKING)
    tm.transition(TurnState.ACTING)

    cmd_redir = tm.apply_steering("wait, the other Ravi")
    assert cmd_redir.action == SteeringAction.REDIRECT
    assert len(tm.steering_history) == 1

    cmd_stop = tm.apply_steering("stop")
    assert cmd_stop.action == SteeringAction.STOP
    assert tm.state == TurnState.LISTENING

    cmd_bye = tm.apply_steering("bye bujji")
    assert cmd_bye.action == SteeringAction.CLOSE_SESSION
    assert tm.state == TurnState.IDLE


# ---------------------------------------------------------------------------
# 4. Streaming STT & Endpointing & BargeInDetector
# ---------------------------------------------------------------------------

def test_semantic_endpointing_extends_pause_for_connectors():
    assert is_incomplete_utterance("open whatsapp and") is True
    assert is_incomplete_utterance("Ravi ki message chesi") is True
    assert is_incomplete_utterance("what is the time") is False

    det = SemanticEndpointDetector(
        sample_rate=16000,
        base_silence_ms=300,
        continuation_silence_ms=700,
    )
    assert det.process_chunk(_speech_chunk(0.2)) is False
    assert det.speech_seen is True

    # 400ms silence ends a complete utterance...
    assert det.process_chunk(_silence_chunk(0.4), partial_text="what is the time") is True

    # ...but NOT an incomplete Telugu/English connector utterance
    det.reset()
    det.process_chunk(_speech_chunk(0.2))
    assert det.process_chunk(_silence_chunk(0.4), partial_text="open youtube and") is False
    assert det.process_chunk(_silence_chunk(0.4), partial_text="open youtube and") is True


def test_barge_in_detector_sustained_and_echo_gated():
    det = BargeInDetector(rms_threshold_db=-30.0, min_consecutive_frames=3)
    loud = _speech_chunk(0.03, amp=0.35)
    quiet = _silence_chunk(0.03)

    assert det.feed_frame(loud) is False
    assert det.feed_frame(loud) is False
    assert det.feed_frame(loud) is True

    # Noise spike broken by quiet frame does not fire
    assert det.feed_frame(loud) is False
    assert det.feed_frame(quiet) is False
    assert det.feed_frame(loud) is False

    # Echo suppressor blocks barge-in trigger
    gated = BargeInDetector(
        rms_threshold_db=-30.0,
        min_consecutive_frames=2,
        echo_suppressor=_FakeEchoSuppressor(suppressed=True),
    )
    assert gated.feed_frame(loud) is False
    assert gated.feed_frame(loud) is False


def test_streaming_stt_session_partials_final_and_errors():
    partials: List[TranscriptEvent] = []
    partial_rec = _FakePartialRecognizer(["open", "open chrome", "open chrome"])
    final_tr = _FakeFinalTranscriber(text="open chrome", language="en", confidence=0.95)
    endpoint = SemanticEndpointDetector(base_silence_ms=200, continuation_silence_ms=500)

    sess = StreamingSTTSession(
        turn_id=7,
        task_id="turn-7",
        partial_recognizer=partial_rec,
        final_transcriber=final_tr,
        endpoint_detector=endpoint,
        on_partial=partials.append,
    )

    ev1 = sess.push_chunk(_speech_chunk(0.1))
    assert ev1 is not None and ev1.text == "open"
    ev2 = sess.push_chunk(_speech_chunk(0.1))
    assert ev2 is not None and ev2.text == "open chrome"
    # Duplicate partial text is suppressed
    assert sess.push_chunk(_silence_chunk(0.25)) is None
    assert sess.endpoint_reached is True
    assert sess.first_partial_ms is not None and sess.first_partial_ms < 300.0
    assert len(partials) == 2

    final_ev = sess.finalize()
    assert final_ev is not None
    assert final_ev.is_final is True
    assert final_ev.text == "open chrome"
    assert final_ev.confidence == 0.95

    # Cancelled finalize returns None
    cancel_ev = threading.Event()
    cancel_ev.set()
    assert sess.finalize(cancel_event=cancel_ev) is None

    # Failing final transcriber raises typed StreamingSTTError
    bad_sess = StreamingSTTSession(
        turn_id=8,
        task_id="turn-8",
        final_transcriber=_FakeFinalTranscriber(fail=True),
    )
    bad_sess.push_chunk(_speech_chunk(0.1))
    with pytest.raises(StreamingSTTError):
        bad_sess.finalize()

    sess.reset()
    assert partial_rec.reset_called is True


# ---------------------------------------------------------------------------
# 5. SentenceChunker & StreamingTTSPlayer
# ---------------------------------------------------------------------------

def test_sentence_chunker_en_and_indic_punctuation():
    chunker = SentenceChunker(min_chars=8, max_chars=40)
    out = []
    out.extend(chunker.push("Hello Jashwanth. "))
    out.extend(chunker.push("How can I help? "))
    out.extend(chunker.push("నమస్కారం బుజ్జి। "))
    out.extend(chunker.flush())
    assert len(out) >= 3
    assert out[0] == "Hello Jashwanth."
    assert out[1] == "How can I help?"

    # Long unbroken text splits cleanly at max_chars
    long_chunks = chunker.push("word " * 15)
    assert len(long_chunks) >= 1
    assert all(len(c) <= 40 for c in long_chunks)


def test_streaming_tts_player_streams_rejects_stale_and_stops_fast():
    played: List[str] = []
    first_audio_ms: List[float] = []
    stop_seen = threading.Event()
    playing_started = threading.Event()

    def _synth(text: str, lang: str) -> bytes:
        return f"WAV:{text}".encode("utf-8")

    def _play(wav_bytes: bytes, cancel_ev: threading.Event) -> None:
        playing_started.set()
        for _ in range(40):
            if cancel_ev.is_set():
                stop_seen.set()
                return
            time.sleep(0.01)
        played.append(wav_bytes.decode("utf-8"))

    player = StreamingTTSPlayer(
        synthesize_fn=_synth,
        play_fn=_play,
        on_first_audio=lambda _tid, ms: first_audio_ms.append(ms),
    )
    try:
        tokens = ["Opening YouTube ", "now for you. ", "Done!"]
        count = player.stream_tokens(tokens, turn_id=1, task_id="t-1", language="en", min_chars=5)
        assert count >= 2
        assert playing_started.wait(timeout=1.0)
        assert first_audio_ms and first_audio_ms[0] < 800.0

        # Interrupt mid-playback — must stop well under 200ms
        stop_ms = player.stop()
        assert stop_ms < 200.0
        assert stop_seen.wait(timeout=0.2)

        # Stale turn_id rejected after stop
        assert player.enqueue("stale text", turn_id=1, task_id="t-1") is False
    finally:
        player.shutdown()


def test_streaming_tts_backchannel_and_synth_error_graceful():
    played_ack = []
    fake_bank = MagicMock()
    fake_bank.is_available = True
    fake_bank.get_acknowledgement.return_value = b"ACKWAV"

    def _bad_synth(_text: str, _lang: str) -> bytes:
        raise RuntimeError("engine offline")

    player = StreamingTTSPlayer(
        synthesize_fn=_bad_synth,
        play_fn=lambda b, _ev: played_ack.append(b),
        phrase_bank=fake_bank,
    )
    try:
        player.begin_turn(5)
        assert player.play_backchannel(turn_id=5, language="te") is True
        assert played_ack == [b"ACKWAV"]
        # Synth error is logged & skipped without crashing worker thread
        assert player.enqueue("hello world", turn_id=5, task_id="t-5") is True
        time.sleep(0.05)
    finally:
        player.shutdown()


# ---------------------------------------------------------------------------
# 6. OrbBridge Extensions & Feature Flag Default OFF
# ---------------------------------------------------------------------------

def test_orb_bridge_acting_and_transcript_noop_when_disabled():
    assert "acting" in VALID_ORB_STATES
    orb = OrbBridge(enabled=False)
    orb.send("acting", 0.3)
    orb.send_transcript("Hello Bujji", is_final=False, turn_id=1)
    assert orb.current_state == "acting"
    assert orb.client_count == 0


def test_continuous_mode_feature_flag_defaults_off():
    from config.settings import settings
    from voice_loop import _is_continuous_mode_enabled

    assert settings.CONTINUOUS_MODE is False
    with patch.dict("os.environ", {}, clear=False):
        import os

        orig = os.environ.pop("CONTINUOUS_MODE", None)
        try:
            assert _is_continuous_mode_enabled() is False
            os.environ["CONTINUOUS_MODE"] = "true"
            assert _is_continuous_mode_enabled() is True
            os.environ["CONTINUOUS_MODE"] = "false"
            assert _is_continuous_mode_enabled() is False
        finally:
            if orig is not None:
                os.environ["CONTINUOUS_MODE"] = orig


# ---------------------------------------------------------------------------
# 7. Scripted End-to-End Continuous Conversation (Mock Pipeline)
# ---------------------------------------------------------------------------

def test_scripted_bilingual_conversation_with_barge_in_and_metrics(tmp_path: Path):
    store = TurnMetricsStore(db_path=tmp_path / "scripted.db")
    tts_first_audio: List[float] = []
    played_chunks: List[bytes] = []

    player = StreamingTTSPlayer(
        synthesize_fn=lambda text, _lang: f"WAV:{text}".encode("utf-8"),
        play_fn=lambda wav, ev: (time.sleep(0.01) if not ev.is_set() else None, played_chunks.append(wav)),
        on_first_audio=lambda _tid, ms: tts_first_audio.append(ms),
    )
    tm = TurnManager(metrics_store=store, on_cancel_output=player.stop)

    try:
        # Turn 1: English wake -> stream -> barge-in
        tok1 = tm.open_session(reason="wake_word", language="en")
        stt1 = StreamingSTTSession(
            turn_id=tok1.turn_id,
            task_id=tok1.task_id,
            partial_recognizer=_FakePartialRecognizer(["Bujji", "Bujji what is the time"]),
            final_transcriber=_FakeFinalTranscriber("Bujji what is the time", "en", 0.96),
        )
        stt1.push_chunk(_speech_chunk(0.1))
        stt1.push_chunk(_speech_chunk(0.1))
        final1 = stt1.finalize()
        assert final1 is not None
        tm.record_stage_latency("first_partial_ms", stt1.first_partial_ms or 0.0)
        tm.transition(TurnState.THINKING)
        tm.transition(TurnState.SPEAKING)
        player.stream_tokens(
            ["It is ", "ten PM right now. ", "Anything else?"],
            turn_id=tok1.turn_id,
            task_id=tok1.task_id,
            language="en",
            min_chars=5,
        )
        time.sleep(0.05)

        # User barges in with Telugu
        barge = tm.handle_barge_in(reason="user_speech", language="te")
        assert barge.stop_latency_ms is not None and barge.stop_latency_ms < 200.0

        # Turn 2: Telugu reply completes cleanly
        stt2 = StreamingSTTSession(
            turn_id=barge.new_turn_id,
            task_id=barge.task_id,
            partial_recognizer=_FakePartialRecognizer(["YouTube open", "YouTube open cheyyi"]),
            final_transcriber=_FakeFinalTranscriber("YouTube open cheyyi", "te", 0.93),
        )
        stt2.push_chunk(_speech_chunk(0.1))
        final2 = stt2.finalize()
        assert final2 is not None and final2.language == "te"
        tm.record_stage_latency("first_partial_ms", stt2.first_partial_ms or 0.0)
        tm.transition(TurnState.THINKING)
        tm.transition(TurnState.ACTING)
        tm.transition(TurnState.SPEAKING)
        player.stream_tokens(
            ["YouTube open chesthunnanu. ", "Ready!"],
            turn_id=barge.new_turn_id,
            task_id=barge.task_id,
            language="te",
            min_chars=5,
        )
        time.sleep(0.08)
        tm.record_stage_latency("first_audio_ms", tts_first_audio[-1])
        tm.finish_turn(outcome="completed")
        tm.close_session(reason="bye_bujji")

        report = store.summarize()
        assert report.total_turns == 2
        assert report.interrupted_turns == 1
        by_stage = {s.stage: s for s in report.stages}
        assert by_stage["first_partial_ms"].p50_ms < 300.0
        assert by_stage["first_audio_ms"].p50_ms < 800.0
        assert by_stage["barge_in_stop_ms"].p50_ms < 200.0
    finally:
        player.shutdown()


# ---------------------------------------------------------------------------
# 8. Live-Mic Regression Tests (greeting crash, PII numeric args, empty metrics)
# ---------------------------------------------------------------------------

def test_continuous_session_real_greeting_path_and_failure_recovery(tmp_path: Path):
    """Regression: greeting must never raise Invalid state transition or kill the session."""
    import voice_loop

    db_file = tmp_path / "live_greeting.db"
    turns_run = []
    rec_calls = {"n": 0}

    class _FakeRecorder:
        def record(self):
            rec_calls["n"] += 1
            if rec_calls["n"] == 1:
                return _speech_chunk(0.1)
            raise KeyboardInterrupt

    def _fake_run_turn(**kwargs):
        turns_run.append(kwargs["turn"])
        return True

    in_wake = threading.Event()
    # 1. Normal greeting path: IDLE -> SPEAKING -> LISTENING -> THINKING -> next turn
    with patch.dict("os.environ", {"TURN_METRICS_DB_PATH": str(db_file), "CONTINUOUS_SILENCE_TIMEOUT_S": "60"}), \
         patch.object(voice_loop, "play_greeting", return_value=True) as mock_greet, \
         patch.object(voice_loop, "GREETING_TO_RECORDER_DELAY_S", 0.0), \
         patch.object(voice_loop, "_run_turn", side_effect=_fake_run_turn):
        try:
            voice_loop._run_continuous_conversation_session(
                detector=MagicMock(),
                recorder=_FakeRecorder(),
                orb=None,
                greeting_bytes=b"RIFFfakewav",
                stt=MagicMock(),
                llm=MagicMock(),
                tts_manager=MagicMock(),
                speaker=MagicMock(),
                turn_start=0,
                debug_timing=False,
                session=MagicMock(),
                summariser=MagicMock(),
                ltm=MagicMock(),
                in_wake_session=in_wake,
            )
        except KeyboardInterrupt:
            pass
    mock_greet.assert_called_once()
    assert turns_run == [1]
    assert not in_wake.is_set()

    # 2. Greeting raises an exception: session must STILL continue to LISTENING and run turn
    rec_calls["n"] = 0
    turns_run.clear()
    with patch.dict("os.environ", {"TURN_METRICS_DB_PATH": str(db_file), "CONTINUOUS_SILENCE_TIMEOUT_S": "60"}), \
         patch.object(voice_loop, "play_greeting", side_effect=RuntimeError("audio device busy")), \
         patch.object(voice_loop, "GREETING_TO_RECORDER_DELAY_S", 0.0), \
         patch.object(voice_loop, "_run_turn", side_effect=_fake_run_turn):
        try:
            voice_loop._run_continuous_conversation_session(
                detector=MagicMock(),
                recorder=_FakeRecorder(),
                orb=None,
                greeting_bytes=b"RIFFfakewav",
                stt=MagicMock(),
                llm=MagicMock(),
                tts_manager=MagicMock(),
                speaker=MagicMock(),
                turn_start=0,
                debug_timing=False,
                session=MagicMock(),
                summariser=MagicMock(),
                ltm=MagicMock(),
                in_wake_session=in_wake,
            )
        except KeyboardInterrupt:
            pass
    assert turns_run == [1]

    # Real turns saved with non-zero duration and zero empty close turns polluted summary
    rep = TurnMetricsStore(db_path=db_file).summarize()
    assert rep.total_turns == 2
    assert rep.excluded_turns == 0


def test_pii_redaction_preserves_numeric_args_and_redacts_masked_keys():
    """Regression: %d/%.0f/%.2f logs must never raise TypeError under PIIRedactionFilter."""
    import io
    import logging

    from security.redaction import PIIRedactionFilter, redact_text

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    handler.addFilter(PIIRedactionFilter())

    test_logger = logging.getLogger("bujji.test.pii_numeric")
    test_logger.setLevel(logging.INFO)
    test_logger.handlers.clear()
    test_logger.propagate = False
    test_logger.addHandler(handler)

    fake_key = "AIza" + "A" * 35
    test_logger.info(
        "pool=%d cooldown=%.0fs latency=%.2fms phone=%s key=%s",
        3,
        60.0,
        12.345,
        "+919876543210",
        fake_key,
    )
    test_logger.info("dict count=%(count)d avg=%(avg).1fms", {"count": 5, "avg": 9.84})

    output = stream.getvalue()
    assert "pool=3 cooldown=60s latency=12.35ms" in output
    assert "dict count=5 avg=9.8ms" in output
    assert "+919876543210" not in output
    assert "******10" in output
    assert fake_key not in output
    assert "[API_KEY_REDACTED]" in output
    assert "TypeError" not in output

    # Masked partial key fragments must also be redacted
    assert "AIzaSy" not in redact_text("key=AIzaSy...9xyz")
    assert "[API_KEY_REDACTED]" in redact_text("using AIzaSy...9xyz now")


def test_metrics_store_excludes_empty_and_crashed_zero_duration_turns(tmp_path: Path):
    """Regression: crashed/empty zero-duration turns must not pollute p50/p95 stats."""
    db_file = tmp_path / "exclude_empty.db"
    store = TurnMetricsStore(db_path=db_file)

    for i, total in ((1, 200.0), (2, 400.0)):
        store.record(
            TurnMetrics(
                task_id=f"real-{i}",
                turn_id=i,
                session_id="sess-1",
                endpoint_ms=50.0,
                total_turn_ms=total,
                outcome="completed",
            )
        )

    for j, outcome in (
        (3, "session_closed:session_exit"),
        (4, "crashed"),
        (5, "completed"),
    ):
        store.record(
            TurnMetrics(
                task_id=f"bad-{j}",
                turn_id=j,
                session_id="sess-1",
                total_turn_ms=0.0,
                outcome=outcome,
            )
        )

    report = store.summarize()
    assert report.total_turns == 2
    assert report.excluded_turns == 3
    by_stage = {s.stage: s for s in report.stages}
    assert by_stage["total_turn_ms"].p50_ms == pytest.approx(300.0, abs=0.1)
    assert by_stage["total_turn_ms"].min_ms == pytest.approx(200.0, abs=0.1)

    # Closing an unused TurnManager session must not write a 0.00ms row
    tm = TurnManager(metrics_store=store)
    tm.open_session(start_state=TurnState.SPEAKING)
    tm.transition(TurnState.LISTENING)
    tm.close_session(reason="idle_exit")
    assert len(store.fetch_recent(limit=20)) == 5
