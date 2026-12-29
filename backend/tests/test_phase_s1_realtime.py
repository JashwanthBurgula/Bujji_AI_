"""
backend/tests/test_phase_s1_realtime.py -- Phase S1 real-time streaming & AEC test suite.

Covers:
  - EventBus backpressure policies (audio drop-oldest, partial coalesce-latest, FIFO, kill broadcast)
  - NLMSEchoCanceller ERLE attenuation of synthetic speaker echo while preserving "Stop" speech
  - WASAPILoopbackAEC graceful disabled/unavailable pass-through
  - HedgedLLMStreamer: fast primary cancels hedge; slow/stalled primary triggers 1.8s Ollama hedge;
    ollama_stream_tokens enforces session.trust_env = False
  - Confidence gate S1 fixes:
      * "Yes" at conf=0.52 with has_pending_confirmation=True bypasses ASK_REPEAT (no repeat loop)
      * "open YouTube" at conf=0.58 acts directly (>= 0.55 safe known)
      * "delete old files" at conf=0.65 still ECHO_CONFIRM
  - RealtimeVoiceRuntime end-to-end streaming (Vosk partial -> Orb + read-only intent prefetch,
    hedged token stream -> StreamingTTSPlayer, real first_audio_ms persisted to SQLite)
  - BUJJI_S1_STREAMING defaults to false (clean rollback)
  - GeminiLLM.stream_generate streams chunks cleanly
"""

from __future__ import annotations

import re
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

from core.events import (
    AudioFrameEvent,
    EventBus,
    STTPartialEvent,
    SystemKillEvent,
    TTSFirstAudioEvent,
)
from llm.hedged_stream import HedgedLLMStreamer, ollama_stream_tokens
from stt.aec import NLMSEchoCanceller, WASAPILoopbackAEC
from stt.confidence import ConfidenceTier, evaluate_confidence
from voice.contracts import TurnState
from voice.metrics_store import TurnMetricsStore
from voice.runtime import (
    RealtimeVoiceRuntime,
    intent_prefetch_readonly,
    s1_streaming_enabled,
)


# ---------------------------------------------------------------------------
# 1. EventBus backpressure policies
# ---------------------------------------------------------------------------


def test_event_bus_backpressure_and_kill_broadcast():
    bus = EventBus(audio_maxsize=5, fifo_maxsize=16)

    for i in range(12):
        bus.publish("audio.frame", AudioFrameEvent(turn_id=i, rms_db=-20.0, is_speech=True))
    assert bus.dropped_audio_frames == 7
    kept = bus.drain_audio_frames()
    assert [ev.turn_id for ev in kept] == [7, 8, 9, 10, 11]

    bus.publish("stt.partial", STTPartialEvent(turn_id=1, task_id="t1", text="open"))
    bus.publish("stt.partial", STTPartialEvent(turn_id=1, task_id="t1", text="open you"))
    bus.publish(
        "stt.partial",
        STTPartialEvent(turn_id=1, task_id="t1", text="open youtube", prefetched_tool="apps"),
    )
    assert bus.coalesced_partials == 2
    latest = bus.pop_latest_partial()
    assert latest is not None and latest.text == "open youtube"
    assert bus.pop_latest_partial() is None

    kills = []
    bus.subscribe("system.kill", lambda ev: kills.append(ev.reason))
    bus.publish("system.kill", SystemKillEvent(reason="hotkey"))
    assert kills == ["hotkey"]


# ---------------------------------------------------------------------------
# 2. NLMS AEC & WASAPI Loopback wrapper
# ---------------------------------------------------------------------------


def test_nlms_echo_canceller_reduces_echo_and_preserves_barge_in_speech():
    rng = np.random.default_rng(42)
    sr = 16000
    aec = NLMSEchoCanceller(filter_len=128, mu=0.35)

    # Known acoustic path: speaker delayed by 12 samples with attenuation 0.6
    n_total = sr // 2
    ref = (0.3 * rng.standard_normal(n_total)).astype(np.float32)
    echo = np.zeros_like(ref)
    echo[12:] = 0.6 * ref[:-12]

    block = 640  # 40ms
    erles = []
    for start in range(0, n_total, block):
        _ = aec.process(echo[start : start + block], ref[start : start + block])
        erles.append(aec.last_erle_db)
    # After convergence, speaker echo must be strongly attenuated
    assert max(erles[-3:]) > 6.0, f"Expected ERLE > 6 dB, got {erles[-3:]}"

    # Double-talk ("Stop" speech over speaker echo): residual energy stays clearly present
    t = np.arange(block, dtype=np.float32) / float(sr)
    stop_voice = (0.35 * np.sin(2.0 * np.pi * 300.0 * t)).astype(np.float32)
    tail_ref = ref[-block:]
    tail_echo = np.zeros_like(tail_ref)
    tail_echo[12:] = 0.6 * tail_ref[:-12]
    cleaned = aec.process(tail_echo + stop_voice, tail_ref)
    rms_clean = float(np.sqrt(np.mean(cleaned * cleaned)))
    assert rms_clean > 0.12


def test_wasapi_loopback_aec_disabled_and_silent_passthrough():
    aec = WASAPILoopbackAEC(enabled=False)
    frame = np.ones(320, dtype=np.float32) * 0.25
    assert np.allclose(aec.process_mic_frame(frame), frame)
    assert aec.start() is False
    aec.stop()

    aec_on = WASAPILoopbackAEC(enabled=True)
    # No loopback reference pushed -> untouched pass-through
    assert np.allclose(aec_on.process_mic_frame(frame), frame)


# ---------------------------------------------------------------------------
# 3. HedgedLLMStreamer (fast primary vs 1.8s hedge) + trust_env=False
# ---------------------------------------------------------------------------


def test_hedged_llm_fast_primary_cancels_hedge():
    hedge_called = threading.Event()

    def _fast_primary(_p: str, _ev: threading.Event):
        yield "Hello "
        yield "Jashwanth."

    def _slow_hedge(_p: str, _ev: threading.Event):
        hedge_called.set()
        yield "fallback"

    streamer = HedgedLLMStreamer(
        primary_stream_fn=_fast_primary,
        hedge_stream_fn=_slow_hedge,
        hedge_delay_ms=200.0,
    )
    ft = []
    tokens = list(streamer.stream("hi", on_first_token=lambda s, ms: ft.append((s, ms))))
    assert "".join(tokens) == "Hello Jashwanth."
    assert streamer.last_winner == "primary"
    assert ft and ft[0][0] == "primary"
    time.sleep(0.25)
    assert not hedge_called.is_set()


def test_hedged_llm_stalled_primary_triggers_ollama_hedge():
    def _stalled_primary(_p: str, cancel_ev: threading.Event):
        cancel_ev.wait(timeout=2.0)
        if False:  # pragma: no cover
            yield ""

    def _fast_hedge(_p: str, _ev: threading.Event):
        yield "Warm "
        yield "Ollama reply."

    streamer = HedgedLLMStreamer(
        primary_stream_fn=_stalled_primary,
        hedge_stream_fn=_fast_hedge,
        hedge_delay_ms=80.0,
    )
    tokens = list(streamer.stream("hi"))
    assert "".join(tokens) == "Warm Ollama reply."
    assert streamer.last_winner == "ollama_3b"
    assert streamer.last_first_token_ms is not None and streamer.last_first_token_ms >= 60.0


def test_ollama_stream_tokens_disables_env_proxy():
    fake_resp = MagicMock()
    fake_resp.iter_lines.return_value = [
        b'{"message": {"content": "Hi"}, "done": false}',
        b'{"message": {"content": "!"}, "done": true}',
    ]
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.__exit__.return_value = False

    fake_session = MagicMock()
    fake_session.trust_env = True
    fake_session.post.return_value = fake_resp

    with patch("llm.hedged_stream.requests.Session", return_value=fake_session):
        out = list(ollama_stream_tokens("hello"))
    assert out == ["Hi", "!"]
    assert fake_session.trust_env is False
    fake_session.close.assert_called_once()


# ---------------------------------------------------------------------------
# 4. S1 Confidence Gate Fixes (pending confirmation bypass + safe 0.55)
# ---------------------------------------------------------------------------


def test_confidence_pending_confirmation_bypasses_ask_repeat():
    for word in ("Yes", "yeah", "ok", "no", "cancel"):
        dec = evaluate_confidence(
            0.52,
            word,
            language="en",
            is_action=False,
            task_id="t-conf",
            has_pending_confirmation=True,
        )
        assert dec.tier == ConfidenceTier.ACT, f"{word} should bypass ASK_REPEAT"
        assert dec.should_call_llm is False

    # Without pending confirmation, "Yes" at 0.52 still asks to repeat
    dec_no_pending = evaluate_confidence(
        0.52,
        "Yes",
        language="en",
        is_action=False,
        task_id="t-conf2",
        has_pending_confirmation=False,
    )
    assert dec_no_pending.tier == ConfidenceTier.ASK_REPEAT


def test_confidence_safe_known_058_acts_and_destructive_065_echo_confirms():
    safe_dec = evaluate_confidence(
        0.58,
        "open YouTube",
        language="en",
        is_action=True,
        task_id="t-safe",
    )
    assert safe_dec.tier == ConfidenceTier.ACT

    dest_dec = evaluate_confidence(
        0.65,
        "delete old files",
        language="en",
        is_action=True,
        task_id="t-dest",
    )
    assert dest_dec.tier == ConfidenceTier.ECHO_CONFIRM
    assert dest_dec.should_call_llm is False


def test_s1_streaming_flag_defaults_off():
    with patch.dict("os.environ", {}, clear=True):
        assert s1_streaming_enabled() is False
    with patch.dict("os.environ", {"BUJJI_S1_STREAMING": "true"}):
        assert s1_streaming_enabled() is True


# ---------------------------------------------------------------------------
# 5. RealtimeVoiceRuntime End-to-End Streaming & Read-Only Intent Prefetch
# ---------------------------------------------------------------------------


def test_intent_prefetch_readonly_never_calls_handler():
    handler = MagicMock()
    tool = MagicMock()
    tool.name = "youtube"
    tool._compiled = [re.compile(r"\byoutube\b", re.I)]
    tool.handler = handler
    router = MagicMock()
    router._tools = [tool]

    assert intent_prefetch_readonly("open youtube", router) == "youtube"
    handler.assert_not_called()


def test_realtime_voice_runtime_streams_partials_and_records_first_audio(tmp_path: Path):
    metrics_db = tmp_path / "s1_metrics.db"
    store = TurnMetricsStore(db_path=metrics_db)
    fake_orb = MagicMock()

    partial_adapter = MagicMock()
    partial_adapter.accept_chunk.return_value = "open youtube"

    tool = MagicMock()
    tool.name = "apps"
    tool._compiled = [re.compile(r"\bopen\b", re.I)]
    fake_router = MagicMock()
    fake_router._tools = [tool]

    fake_llm = MagicMock()
    fake_llm.stream_generate.return_value = iter(["Hello Jashwanth. ", "Ready to help!"])

    played_wavs = []
    first_audio_events = []

    rt = RealtimeVoiceRuntime(
        llm=fake_llm,
        synthesize_fn=lambda txt, _lg: f"WAV:{txt}".encode(),
        play_fn=lambda wav, _ev: played_wavs.append(wav),
        orb=fake_orb,
        tool_router=fake_router,
        metrics_store=store,
        aec=WASAPILoopbackAEC(enabled=False),
        partial_adapter=partial_adapter,
        hedge_delay_ms=200.0,
    )
    rt.event_bus.subscribe("tts.first_audio", lambda ev: first_audio_events.append(ev))
    try:
        rt.turn_manager.open_session(reason="test", start_state=TurnState.LISTENING)
        rt.begin_partial_turn()
        p_ev = rt.feed_audio_chunk(np.zeros(640, dtype=np.float32))
        assert p_ev is not None and p_ev.text == "open youtube"
        assert p_ev.prefetched_tool == "apps"
        fake_orb.send_transcript.assert_called_with("open youtube", is_final=False, turn_id=1)

        rt.turn_manager.transition(TurnState.THINKING, reason="endpoint")
        reply, winner, ft_ms = rt.stream_chat_and_speak(
            "say hello",
            language="en",
            endpoint_monotonic=time.perf_counter(),
        )
        assert reply == "Hello Jashwanth. Ready to help!"
        assert winner == "primary"
        assert ft_ms is not None and ft_ms >= 0.0
        assert len(played_wavs) == 2
        assert len(first_audio_events) == 1
        assert isinstance(first_audio_events[0], TTSFirstAudioEvent)

        rt.turn_manager.finish_turn(outcome="completed")
        summary = store.summarize()
        assert summary.total_turns == 1
        stage_names = {s.stage for s in summary.stages}
        assert "first_partial_ms" in stage_names
        assert "llm_first_token_ms" in stage_names
        assert "first_audio_ms" in stage_names
    finally:
        rt.shutdown()


def test_gemini_stream_generate_yields_deltas():
    from llm.gemini import GeminiLLM

    c1 = MagicMock()
    c1.text = "Two "
    c2 = MagicMock()
    c2.text = "sentences."
    fake_client = MagicMock()
    fake_client.models.generate_content_stream.return_value = iter([c1, c2])

    gem = GeminiLLM(model="gemini-3.5-flash-lite", api_key="test-placeholder", client=fake_client)
    out = list(gem.stream_generate("hi"))
    assert out == ["Two ", "sentences."]


# ---------------------------------------------------------------------------
# 6. S1.1 Echo-Safe Barge-In Gate, Grace Window, Keyword & Loopback Buffer
# ---------------------------------------------------------------------------


def test_barge_in_gate_blocks_thinking_acting_and_pre_first_audio(tmp_path: Path):
    from voice.runtime import BargeInGate
    from voice.turn_manager import TurnManager

    store = TurnMetricsStore(db_path=tmp_path / "gate.db")
    tm = TurnManager(metrics_store=store)
    gate = BargeInGate(
        turn_manager=tm,
        rms_threshold_db=-22.0,
        min_consecutive_frames=4,
        grace_ms=350.0,
        require_keyword=False,
    )
    loud = np.full(640, 0.5, dtype=np.float32)

    tm.open_session(reason="test", start_state=TurnState.LISTENING)
    tm.transition(TurnState.THINKING, reason="utt")
    # Never fires in THINKING
    for _ in range(10):
        assert gate.evaluate_frame(loud) is False

    tm.transition(TurnState.ACTING, reason="tool")
    # Never fires in ACTING
    for _ in range(10):
        assert gate.evaluate_frame(loud) is False

    # Never fires in SPEAKING before mark_first_audio()
    tm.transition(TurnState.SPEAKING, reason="tts")
    for _ in range(10):
        assert gate.evaluate_frame(loud) is False

    # Inside 350ms grace window after mark_first_audio() -> still blocked
    gate.mark_first_audio(time.perf_counter())
    for _ in range(10):
        assert gate.evaluate_frame(loud) is False


def test_barge_in_gate_rejects_echo_and_accepts_stop_keyword(tmp_path: Path, caplog):
    from voice.runtime import BargeInGate
    from voice.turn_manager import TurnManager

    store = TurnMetricsStore(db_path=tmp_path / "gate2.db")
    tm = TurnManager(metrics_store=store)
    aec = WASAPILoopbackAEC(enabled=True)
    # Simulate loud speaker playback & good echo cancellation
    aec.last_ref_rms_db = -10.0
    aec.last_mic_rms_db = -12.0
    aec.last_cleaned_rms_db = -28.0
    aec._backend.last_erle_db = 16.0  # type: ignore[attr-defined]

    kw_fn = MagicMock(return_value="stop")
    gate = BargeInGate(
        turn_manager=tm,
        aec=aec,
        rms_threshold_db=-22.0,
        min_consecutive_frames=4,
        grace_ms=0.0,
        require_keyword=True,
        keyword_checker=kw_fn,
    )
    tm.open_session(reason="test", start_state=TurnState.SPEAKING)
    gate.mark_first_audio(time.perf_counter() - 1.0)
    frame = np.full(640, 0.25, dtype=np.float32)

    # Echo-only residual (-28 dB < -22 dB) must NEVER trigger
    for _ in range(8):
        assert gate.evaluate_frame(frame) is False
    kw_fn.assert_not_called()

    # Non-keyword hum loud above residual echo must NOT trigger when require_keyword=True
    aec.last_cleaned_rms_db = -10.0
    kw_fn.return_value = None
    with caplog.at_level("INFO", logger="bujji.voice.runtime"):
        results = [gate.evaluate_frame(frame) for _ in range(4)]
    assert results == [False, False, False, False]
    assert any("barge_decision" in r.getMessage() and "triggered=False" in r.getMessage() for r in caplog.records)

    # Sustained user "stop" above residual echo triggers cleanly with ERLE telemetry
    kw_fn.return_value = "stop"
    with caplog.at_level("INFO", logger="bujji.voice.runtime"):
        results = [gate.evaluate_frame(frame) for _ in range(4)]
    assert results == [False, False, False, True]
    assert any("barge_decision" in r.getMessage() and "keyword=stop" in r.getMessage() and "triggered=True" in r.getMessage() for r in caplog.records)


def test_wasapi_loopback_buffer_sizing_and_slice_fifo():
    aec = WASAPILoopbackAEC(enabled=True)
    # 160ms buffer at 16kHz avoids WASAPI discontinuity floods
    assert aec.chunk_samples == 2560
    big_block = np.arange(2560, dtype=np.float32)
    aec.push_reference(big_block)
    first = aec._get_latest_reference(640)
    second = aec._get_latest_reference(640)
    assert np.allclose(first, np.arange(0, 640, dtype=np.float32))
    assert np.allclose(second, np.arange(640, 1280, dtype=np.float32))
    assert aec.is_active is False


def test_barge_keyword_default_true_and_partials_default_false():
    from voice.runtime import _env_bool

    with patch.dict("os.environ", {}, clear=True):
        assert _env_bool("BUJJI_BARGE_REQUIRE_KEYWORD", True) is True
        assert _env_bool("BUJJI_S1_PARTIALS", False) is False
        assert s1_streaming_enabled() is False


# ---------------------------------------------------------------------------
# 7. S1.2 Base EN Default, Echo-Tail Guard, Brevity Hedge, Direct edge_tts
# ---------------------------------------------------------------------------


def test_stt_config_en_default_base_with_small_override():
    from stt.config import STTConfig

    with patch.dict("os.environ", {"BUJJI_LANGUAGE": "en"}, clear=True), \
         patch("stt.config._cuda_available", return_value=False):
        assert STTConfig.from_env().model_size == "base"

    with patch.dict("os.environ", {"BUJJI_LANGUAGE": "en", "BUJJI_WHISPER_MODEL": "small"}, clear=True), \
         patch("stt.config._cuda_available", return_value=False):
        assert STTConfig.from_env().model_size == "small"

    with patch.dict("os.environ", {"BUJJI_LANGUAGE": "te"}, clear=True), \
         patch("stt.config._cuda_available", return_value=False):
        assert STTConfig.from_env().model_size == "small"


def test_echo_tail_rejection_and_cooldown(tmp_path: Path, caplog):
    store = TurnMetricsStore(db_path=tmp_path / "echo.db")
    rt = RealtimeVoiceRuntime(
        llm=MagicMock(),
        synthesize_fn=lambda _t, _l: b"WAV",
        play_fn=lambda _w, _e: None,
        metrics_store=store,
        aec=WASAPILoopbackAEC(enabled=False),
    )
    try:
        rt.record_spoken_reply(
            "The city is a significant economic center and has a vibrant culture."
        )
        # Real Turn 5 failure pattern: low-conf echo matching spoken reply MUST be rejected
        with caplog.at_level("INFO", logger="bujji.voice.runtime"):
            is_echo, overlap = rt.is_echo_tail(
                "Economic Center, that's the significance", 0.25
            )
        assert is_echo is True and overlap >= 0.40
        assert any("echo_tail_rejected" in r.getMessage() for r in caplog.records)

        # High-confidence user speech or unrelated question MUST pass
        assert rt.is_echo_tail("Tell me a joke", 0.30)[0] is False
        assert rt.is_echo_tail("economic center", 0.85)[0] is False
    finally:
        rt.shutdown()


def test_ollama_hedge_enforces_brevity_system_prompt_and_num_predict():
    from llm.hedged_stream import BREVITY_SYSTEM_PROMPT

    captured = {}
    fake_resp = MagicMock()
    fake_resp.iter_lines.return_value = [
        b'{"message": {"content": "Short reply."}, "done": true}',
    ]
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.__exit__.return_value = False

    fake_session = MagicMock()
    fake_session.trust_env = True

    def _fake_post(_url, json=None, **_kwargs):
        captured["payload"] = json
        return fake_resp

    fake_session.post.side_effect = _fake_post

    with patch("llm.hedged_stream.requests.Session", return_value=fake_session):
        out = list(ollama_stream_tokens("Tell me 5 facts about Hyderabad", system_prompt=""))

    assert "".join(out) == "Short reply."
    assert captured["payload"]["options"]["num_predict"] == 85
    assert captured["payload"]["options"]["num_thread"] == 4
    assert captured["payload"]["messages"][0]["role"] == "system"
    assert captured["payload"]["messages"][0]["content"] == BREVITY_SYSTEM_PROMPT
    assert fake_session.trust_env is False


def test_hedged_llm_logs_primary_first_chunk_ms(caplog):
    def _fast_primary(_p: str, _ev: threading.Event):
        yield "Hi."

    streamer = HedgedLLMStreamer(
        primary_stream_fn=_fast_primary,
        hedge_stream_fn=lambda _p, _e: iter(()),
        hedge_delay_ms=200.0,
    )
    with caplog.at_level("INFO", logger="bujji.llm.hedged_stream"):
        assert list(streamer.stream("hi")) == ["Hi."]
    msgs = [r.getMessage() for r in caplog.records]
    assert any("primary_started" in m for m in msgs)
    assert any("primary_first_chunk_ms=" in m for m in msgs)


def test_direct_edge_tts_fast_route_for_dynamic_en():
    import voice_loop

    fake_edge = MagicMock()
    fake_edge.generate.return_value = b"EDGE_WAV"
    fake_mgr = MagicMock()
    fake_mgr.engines = {"edge_tts": fake_edge, "mother_voice": MagicMock()}

    with patch.dict("os.environ", {"BUJJI_TTS_EN": "edge"}):
        wav = voice_loop._synthesize_speech_responsive(
            fake_mgr, text="Opening YouTube.", language="en", speaker=MagicMock(), wake_mode=True
        )
    assert wav == b"EDGE_WAV"
    fake_edge.generate.assert_called_once()
    fake_mgr.generate_speech.assert_not_called()

    # Switching BUJJI_TTS_EN=xtts restores normal TTSManager routing
    fake_mgr.generate_speech.return_value = b"XTTS_WAV"
    with patch.dict("os.environ", {"BUJJI_TTS_EN": "xtts"}):
        wav2 = voice_loop._synthesize_speech_responsive(
            fake_mgr, text="Opening YouTube.", language="en", speaker=MagicMock(), wake_mode=True
        )
    assert wav2 == b"XTTS_WAV"
    fake_mgr.generate_speech.assert_called_once()


# ---------------------------------------------------------------------------
# 8. S1.3 Vosk Bujji Aliases, ACTING Keyword Pause, Resume, Local Vocab, Fuzzy Confirm
# ---------------------------------------------------------------------------


def test_barge_grammar_uses_vosk_known_aliases_and_canonicalizes():
    from voice.runtime import (
        _BARGE_KEYWORD_GRAMMAR,
        _BARGE_KEYWORDS,
        canonicalize_barge_keyword,
        is_resume_command,
    )

    assert "bujji" not in _BARGE_KEYWORDS, "Raw 'bujji' is OOV in vosk-model-small-en-in"
    for alias in ("boogie", "bogie", "buggy", "pudgy", "budge"):
        assert alias in _BARGE_KEYWORDS
        assert alias in _BARGE_KEYWORD_GRAMMAR
        assert canonicalize_barge_keyword(alias) == "bujji"
    assert canonicalize_barge_keyword("stop") == "stop"
    assert is_resume_command("continue") is True
    assert is_resume_command("Resume please") is True
    assert is_resume_command("open youtube") is False


def test_barge_in_gate_acting_state_is_keyword_only(tmp_path: Path):
    from voice.runtime import BargeInGate
    from voice.turn_manager import TurnManager

    store = TurnMetricsStore(db_path=tmp_path / "acting.db")
    tm = TurnManager(metrics_store=store)
    tm.open_session(reason="test", start_state=TurnState.LISTENING)
    tm.transition(TurnState.THINKING, reason="utt")
    tm.transition(TurnState.ACTING, reason="long_tool")

    loud = np.full(640, 0.5, dtype=np.float32)

    # Without keyword spotter during ACTING -> MUST fail closed (never interrupt blindly)
    gate_no_kw = BargeInGate(
        turn_manager=tm,
        rms_threshold_db=-22.0,
        min_consecutive_frames=3,
        require_keyword=False,
        keyword_checker=None,
    )
    assert [gate_no_kw.evaluate_frame(loud) for _ in range(5)] == [False] * 5

    # With keyword spotter returning None -> MUST NOT interrupt
    kw_fn = MagicMock(return_value=None)
    gate_kw = BargeInGate(
        turn_manager=tm,
        rms_threshold_db=-22.0,
        min_consecutive_frames=3,
        require_keyword=False,
        keyword_checker=kw_fn,
    )
    assert [gate_kw.evaluate_frame(loud) for _ in range(3)] == [False, False, False]

    # With keyword spotter matching canonical 'bujji' -> pauses ACTING task cleanly
    kw_fn.return_value = "bujji"
    assert [gate_kw.evaluate_frame(loud) for _ in range(3)] == [False, False, True]
    assert gate_kw.last_keyword == "bujji"


def test_local_contact_vocab_reads_names_and_aliases_without_phones(tmp_path: Path):
    import json
    import sqlite3
    from stt.vocab import _load_local_contact_names

    db = tmp_path / "contacts.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE contacts (canonical_name TEXT, phone TEXT, aliases TEXT)")
    con.execute(
        "INSERT INTO contacts VALUES (?, ?, ?)",
        ("TestPerson", "+919999999999", json.dumps(["Tester", "TP"])),
    )
    con.commit()
    con.close()

    with patch.dict("os.environ", {"BUJJI_LOCAL_CONTACT_BIAS": "true"}):
        names = _load_local_contact_names(db)
    assert "TestPerson" in names and "Tester" in names and "TP" in names
    assert all("9999" not in n for n in names)

    with patch.dict("os.environ", {"BUJJI_LOCAL_CONTACT_BIAS": "false"}):
        assert _load_local_contact_names(db) == []


def test_whatsapp_fuzzy_match_asks_confirmation_never_blind_sends():
    from computer.application_agent import ApplicationAgent
    from contacts.contact_resolver import ResolutionResult
    from contacts.models import Contact

    agent = ApplicationAgent()
    cand = Contact(canonical_name="Ravi Kumar", phone="+910000000012")
    ambig = ResolutionResult(
        resolved=False,
        status="ambiguous",
        candidates=[cand],
        clarification_question="Did you mean Ravi Kumar?",
    )
    with patch("computer.application_agent.contact_resolver.resolve", return_value=ambig), \
         patch.object(agent, "_open_whatsapp_chat") as mock_open:
        res = agent.send_whatsapp_message("Rvi Kumr", "Where are you")
    assert res["success"] is False
    assert res["status"] == "needs_confirmation"
    assert res["contact"] == "Ravi Kumar"
    mock_open.assert_not_called()


def test_natural_command_extraction_and_confidence_rescue():
    from brain.smart_fallback import extract_natural_command

    p1 = extract_natural_command("Bujji, send a where are you message to Ravi in WhatsApp")
    assert p1 == {"action": "send_whatsapp_message", "recipient": "Ravi", "message": "where are you"}
    p2 = extract_natural_command("text Ravi asking where he is")
    assert p2 == {"action": "send_whatsapp_message", "recipient": "Ravi", "message": "where he is"}
    p3 = extract_natural_command("tell Ravi I will be late on WhatsApp")
    assert p3 == {"action": "send_whatsapp_message", "recipient": "Ravi", "message": "I will be late"}

    # Clear message command at conf=0.48 rescues to ECHO_CONFIRM (never blind-send, never lost)
    dec = evaluate_confidence(
        0.48,
        "Send where are you message to Ravi in WhatsApp",
        language="en",
        is_action=True,
        task_id="t-rescue",
    )
    assert dec.tier == ConfidenceTier.ECHO_CONFIRM
    assert dec.should_call_llm is False


def test_pause_for_wake_cancels_speaking_and_acting_only(tmp_path: Path):
    store = TurnMetricsStore(db_path=tmp_path / "wake_pause.db")
    rt = RealtimeVoiceRuntime(
        llm=MagicMock(),
        synthesize_fn=lambda _t, _l: b"WAV",
        play_fn=lambda _w, _e: None,
        metrics_store=store,
        aec=WASAPILoopbackAEC(enabled=False),
    )
    try:
        rt.turn_manager.open_session(reason="test", start_state=TurnState.LISTENING)
        # Must NOT fire in LISTENING or THINKING
        assert rt.pause_for_wake("pudgy", 1.0, 10992) is False
        rt.turn_manager.transition(TurnState.THINKING, reason="utt")
        assert rt.pause_for_wake("pudgy", 1.0, 10992) is False

        # MUST fire in SPEAKING and save paused reply
        rt.record_spoken_reply("Hyderabad has a rich Telugu culture.")
        rt.turn_manager.transition(TurnState.SPEAKING, reason="tts")
        assert rt.pause_for_wake("pudgy", 1.0, 10992) is True
        assert rt.consume_interrupt_keyword() == "bujji"
        assert rt.has_paused_context() is True
        assert rt.pop_paused_context()[0] == "Hyderabad has a rich Telugu culture."

        # Low-conf trigger ignored
        rt.turn_manager.transition(TurnState.THINKING, reason="utt2")
        rt.turn_manager.transition(TurnState.ACTING, reason="tool")
        assert rt.pause_for_wake("boogie", 0.50, 1000) is False
        # High-conf trigger pauses ACTING cleanly
        assert rt.pause_for_wake("boogie", 0.95, 9000) is True
        assert rt.consume_interrupt_keyword() == "bujji"
    finally:
        rt.shutdown()


def test_orb_bridge_skips_auto_launch_in_test_mode():
    from orb_bridge import OrbBridge

    bridge = OrbBridge(enabled=True)
    with patch.dict("os.environ", {"BUJJI_TEST_MODE": "1"}), \
         patch("orb_bridge.subprocess.Popen") as mock_popen:
        bridge._maybe_launch_electron_orb()
    mock_popen.assert_not_called()


def test_whatsapp_search_variants_never_corrupt_hero_to_yero():
    from calls.desktop_uia_driver import generate_contact_search_variants

    variants = generate_contact_search_variants("Nalikutlaude hero")
    assert variants[0] == "Nalikutlaude hero"
    assert all("yero" not in v.lower() for v in variants), f"Corrupted variant found: {variants}"
    assert "Nalikutlaude" in variants
    assert "hero" in variants
    assert any(v.lower() in ("nalik", "nali") for v in variants)
    assert len(variants) <= 6


def test_whatsapp_search_variants_keeps_mamahia_mamaya_cultural_aliases():
    from calls.desktop_uia_driver import generate_contact_search_variants

    variants = generate_contact_search_variants("mamahia")
    assert "Mamaya" in variants
    assert "Mama" in variants


def test_stt_filter_accepts_short_yes_with_high_no_speech_prob():
    from stt.filters import TranscriptionFilter

    flt = TranscriptionFilter()
    # Real Turn 4 & 5 failures: 'Yes.' (nsp=0.63, conf=0.61) and 'Yes!' (nsp=0.69, conf=0.52)
    r1 = flt.filter("Yes.", language="en", avg_logprob=-0.49, no_speech_prob=0.63, audio_duration_s=1.12)
    r2 = flt.filter("Yes!", language="en", avg_logprob=-0.65, no_speech_prob=0.69, audio_duration_s=1.04)
    assert r1.accepted is True and r1.text.lower().startswith("yes")
    assert r2.accepted is True and r2.text.lower().startswith("yes")


def test_echo_confirm_saves_pending_and_yes_bujji_executes_command():
    import voice_loop

    voice_loop._consume_pending_echo()
    fake_stt = MagicMock()
    fake_llm = MagicMock()

    # Turn 1: low-conf WhatsApp send triggers ECHO_CONFIRM and stores pending command
    res1 = MagicMock(
        accepted=True,
        rejection_reason="",
        text="Send where are you message to Ravi on WhatsApp",
        language="en",
        confidence=0.61,
        is_ambiguous=False,
    )
    fake_stt.transcribe_numpy.return_value = res1
    with patch.object(voice_loop, "_deliver_reply"):
        assert voice_loop._run_turn(
            audio=np.zeros(1600, dtype=np.float32),
            stt=fake_stt,
            llm=fake_llm,
            tts_manager=MagicMock(),
            speaker=MagicMock(),
            turn=1,
            debug_timing=False,
        ) is True
    assert voice_loop._has_pending_echo() is True

    # Turn 2: "Yes, Bujji. Do it" executes stored command via tool_router, NOT chat LLM!
    res2 = MagicMock(
        accepted=True,
        rejection_reason="",
        text="Yes, Bujji. Do it",
        language="en",
        confidence=0.78,
        is_ambiguous=False,
    )
    fake_stt.transcribe_numpy.return_value = res2
    with patch.object(voice_loop.tool_router, "route", return_value=("super_brain", "Message sent.")) as mock_route, \
         patch.object(voice_loop, "_deliver_reply"):
        assert voice_loop._run_turn(
            audio=np.zeros(1600, dtype=np.float32),
            stt=fake_stt,
            llm=fake_llm,
            tts_manager=MagicMock(),
            speaker=MagicMock(),
            turn=2,
            debug_timing=False,
        ) is True
    mock_route.assert_called_once_with("Send where are you message to Ravi on WhatsApp")
    fake_llm.generate.assert_not_called()
    assert voice_loop._has_pending_echo() is False


def test_whatsapp_verified_chat_clicks_composer_safe_zone_when_uia_hidden():
    from computer.application_agent import ApplicationAgent

    agent = ApplicationAgent()
    fake_rect = MagicMock(left=0, top=0, right=1280, bottom=800)
    fake_rect.width.return_value = 1280
    fake_rect.height.return_value = 800
    fake_wa = MagicMock(BoundingRectangle=fake_rect)

    fake_driver = MagicMock()
    fake_driver._find_whatsapp_window.return_value = fake_wa
    fake_driver.verify_chat_header.return_value = (True, "verified")
    fake_driver.find_message_composer.return_value = None  # Hidden WebView2 composer!
    fake_driver.is_search_box_focused.return_value = False

    with patch.object(agent, "_open_whatsapp_chat", return_value=(True, "Ravi", "")), \
         patch("calls.desktop_uia_driver.DesktopUiaDriver", return_value=fake_driver), \
         patch("computer.application_agent.windows_agent") as mock_win, \
         patch("pyperclip.copy") as mock_copy:
        mock_win.find_window.return_value = {"hwnd": 1}
        res = agent.send_whatsapp_message("Ravi", "Hello")

    assert res["success"] is True
    assert res["status"] == "sent"
    assert res["verified"] is True
    mock_win.click.assert_called_once_with(int(1280 * 0.62), int(800 * 0.92))
    mock_copy.assert_called_once_with("Hello")
    mock_win.press_key.assert_called_once_with("enter")


def test_bujji_confirm_comms_flag_preserves_high_impact_confirmation():
    # Default safe behavior: WhatsApp send at 0.62 still echo-confirms
    with patch.dict("os.environ", {"BUJJI_CONFIRM_COMMS": "true"}):
        d1 = evaluate_confidence(0.62, "Send Hello to Ravi on WhatsApp", is_action=True)
        assert d1.tier == ConfidenceTier.ECHO_CONFIRM

    # When operator explicitly sets BUJJI_CONFIRM_COMMS=false: WhatsApp acts at 0.62...
    with patch.dict("os.environ", {"BUJJI_CONFIRM_COMMS": "false"}):
        d2 = evaluate_confidence(0.62, "Send Hello to Ravi on WhatsApp", is_action=True)
        assert d2.tier == ConfidenceTier.ACT
        # ...while high-impact delete/shutdown/pay ALWAYS stays ECHO_CONFIRM!
        d3 = evaluate_confidence(0.62, "delete old files", is_action=True)
        assert d3.tier == ConfidenceTier.ECHO_CONFIRM


def test_desktop_uia_auto_learn_masks_phone_number_in_logs(caplog):
    from calls.desktop_uia_driver import DesktopUiaDriver

    drv = DesktopUiaDriver()
    fake_num = "9441234567"
    with patch("contacts.contact_resolver.contact_resolver.update_or_learn_phone") as mock_learn, \
         caplog.at_level("INFO", logger="bujji.calls.desktop_uia"):
        learned = drv._maybe_learn_phone_from_element("TestContact", f"TestContact +91 {fake_num}")
    assert learned == fake_num
    mock_learn.assert_called_once_with("TestContact", fake_num)
    joined = " ".join(r.getMessage() for r in caplog.records)
    assert fake_num not in joined, "Raw phone number MUST never appear in logs!"
