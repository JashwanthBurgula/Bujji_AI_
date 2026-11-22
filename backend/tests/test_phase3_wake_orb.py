"""
Phase 3 integration & unit tests:
  - OrbBridge WebSocket server (state transitions, ~33Hz RMS throttle, --no-orb, port conflict)
  - greeting.py offline synthesis/caching via TTSManager & playback helper
  - SilenceBasedRecorder no_speech_timeout_s separation from end-of-utterance silence
  - voice_loop._run_wake_conversation_session Siri state machine & echo-guard delays
  - run.py CLI backward compatibility vs --wake / --no-orb / --regen-greeting
"""

from __future__ import annotations

import asyncio
import json
import socket
import struct
import sys
import threading
import time
import wave
from io import BytesIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np
import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from greeting import (
    GREETING_TEXT,
    ensure_greeting_wav,
    load_greeting_bytes,
    play_greeting,
)
from orb_bridge import OrbBridge
from stt.silence_detector import SilenceBasedRecorder
from tts.engine import SpeakerProfile, TTSEngine
from tts.manager import TTSManager
from wake import (
    ECHO_GUARD_RESUME_DELAY_S,
    GREETING_TO_RECORDER_DELAY_S,
    NO_SPEECH_TIMEOUT,
)


def _make_valid_wav_bytes(duration_s: float = 0.25, sample_rate: int = 16000) -> bytes:
    buf = BytesIO()
    n_frames = int(duration_s * sample_rate)
    samples = (np.zeros(n_frames, dtype=np.int16)).tobytes()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(samples)
    return buf.getvalue()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class _FakeTTSEngine(TTSEngine):
    def __init__(self, name: str, wav_bytes: bytes) -> None:
        self.name = name
        self.wav_bytes = wav_bytes
        self.calls: list[tuple[str, str, SpeakerProfile]] = []

    @property
    def supported_languages(self) -> list[str]:
        return ["en"]

    def generate(self, text: str, language: str, speaker: SpeakerProfile) -> bytes:
        self.calls.append((text, language, speaker))
        return self.wav_bytes


# ── OrbBridge tests ───────────────────────────────────────────────────────────

def test_orb_bridge_disabled_is_safe_noop():
    bridge = OrbBridge(port=_free_port(), enabled=False)
    bridge.start(timeout_s=1.0)
    assert bridge.is_running is False
    assert bridge.client_count == 0
    assert bridge._thread is None
    bridge.send("speaking", 0.9)
    bridge.send("listening", 0.4)
    assert bridge.current_state == "listening"
    bridge.stop()


def test_orb_bridge_port_collision_falls_back_headless():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen(1)
        busy_port = int(blocker.getsockname()[1])

        bridge = OrbBridge(host="127.0.0.1", port=busy_port, enabled=True)
        bridge.start(timeout_s=2.0)
        assert bridge.is_running is False
        bridge.send("speaking", 0.5)
        bridge.stop()


def test_orb_bridge_websocket_state_and_throttle():
    import websockets

    port = _free_port()
    bridge = OrbBridge(host="127.0.0.1", port=port, enabled=True)
    bridge.start(timeout_s=3.0)
    assert bridge.is_running is True

    received: list[dict] = []

    async def _run_client():
        uri = f"ws://127.0.0.1:{port}"
        async with websockets.connect(uri) as ws:
            # 1. Immediate initial snapshot on connect
            received.append(json.loads(await asyncio.wait_for(ws.recv(), timeout=2.0)))

            # 2. Rapid same-state updates within 30ms should throttle, whereas state
            # transitions bypass the throttle immediately.
            bridge.send("listening", 0.1)
            bridge.send("listening", 0.2)
            bridge.send("listening", 0.3)
            bridge.send("thinking", 0.0)
            bridge.send("speaking", 0.7)

            for _ in range(3):
                raw = await asyncio.wait_for(ws.recv(), timeout=2.0)
                received.append(json.loads(raw))

    try:
        asyncio.run(_run_client())
    finally:
        bridge.stop()

    states = [msg["state"] for msg in received]
    assert states == ["idle", "listening", "thinking", "speaking"]


# ── Greeting tests ────────────────────────────────────────────────────────────

def test_greeting_prefers_offline_xtts_and_caches(tmp_path: Path):
    valid_wav = _make_valid_wav_bytes()
    mother_engine = _FakeTTSEngine("mother_voice", valid_wav)
    xtts_engine = _FakeTTSEngine("xtts", valid_wav)
    mgr = TTSManager(
        routing={"en": "mother_voice"},
        engines={"mother_voice": mother_engine, "xtts": xtts_engine},
        default_language="en",
    )
    speaker = SpeakerProfile(name="mother", reference_clips=[])
    out_wav = tmp_path / "yes_sir.wav"

    path1 = ensure_greeting_wav(tts_manager=mgr, speaker=speaker, path=out_wav)
    assert path1 == out_wav
    assert out_wav.is_file()
    assert len(xtts_engine.calls) == 1
    assert len(mother_engine.calls) == 0
    assert xtts_engine.calls[0][0] == GREETING_TEXT

    # Cached hit skips regeneration
    path2 = ensure_greeting_wav(tts_manager=mgr, speaker=speaker, path=out_wav)
    assert path2 == out_wav
    assert len(xtts_engine.calls) == 1

    # force=True regenerates
    ensure_greeting_wav(tts_manager=mgr, speaker=speaker, path=out_wav, force=True)
    assert len(xtts_engine.calls) == 2

    loaded = load_greeting_bytes(out_wav)
    assert loaded == valid_wav


def test_greeting_missing_or_corrupt_returns_false(tmp_path: Path):
    missing = tmp_path / "missing.wav"
    assert load_greeting_bytes(missing) is None
    assert play_greeting(path=missing) is False

    corrupt = tmp_path / "corrupt.wav"
    corrupt.write_bytes(b"NOT_A_WAV")
    assert load_greeting_bytes(corrupt) is None

    played: list[bytes] = []
    valid = _make_valid_wav_bytes()
    assert play_greeting(wav_bytes=valid, play_fn=played.append) is True
    assert played == [valid]


# ── SilenceBasedRecorder timeout separation test ──────────────────────────────

def test_silence_recorder_respects_no_speech_timeout_without_altering_silence_duration():
    recorder = SilenceBasedRecorder(
        sample_rate=16000,
        silence_duration_s=1.3,
        max_duration_s=30.0,
        no_speech_timeout_s=NO_SPEECH_TIMEOUT,
    )
    assert recorder.silence_duration_s == pytest.approx(1.3)
    assert recorder.no_speech_timeout_s == pytest.approx(8.0)

    silent_chunk = np.zeros((1280, 1), dtype=np.float32)

    class _FakeStream:
        def __init__(self, *args, **kwargs):
            self.cb = kwargs["callback"]
            self._stop = threading.Event()
            self._t = threading.Thread(target=self._pump, daemon=True)

        def _pump(self):
            while not self._stop.is_set():
                self.cb(silent_chunk, len(silent_chunk), None, None)
                time.sleep(0.04)

        def __enter__(self):
            self._t.start()
            return self

        def __exit__(self, exc_type, exc, tb):
            self._stop.set()
            self._t.join(timeout=1.0)

    with patch("sounddevice.InputStream", _FakeStream):
        result = recorder.record(no_speech_timeout_s=0.18)

    assert result is None
    # Recorder's end-of-utterance setting remains untouched
    assert recorder.silence_duration_s == pytest.approx(1.3)


# ── Siri session state machine & echo guard tests ─────────────────────────────

def test_wake_conversation_session_state_transitions_and_echo_guard():
    import voice_loop

    events: list[tuple] = []

    class _FakeDetector:
        def pause(self):
            events.append(("detector.pause",))

        def resume(self, echo_guard_delay: float = 0.0):
            events.append(("detector.resume", echo_guard_delay))

    class _FakeOrb:
        def send(self, state: str, level: float = 0.0):
            events.append(("orb.send", state))

    fake_audio = np.ones(1600, dtype=np.float32) * 0.1
    record_calls: list[float] = []
    responses = iter([fake_audio, None])

    class _FakeRecorder:
        def record(self, no_speech_timeout_s: float | None = None):
            record_calls.append(float(no_speech_timeout_s))
            events.append(("recorder.record", no_speech_timeout_s))
            return next(responses)

    def _fake_play_wav(wav_bytes: bytes):
        events.append(("play_wav_bytes", len(wav_bytes)))

    def _fake_run_turn(**kwargs):
        events.append(("run_turn", kwargs["turn"]))
        voice_loop._deliver_audio(b"reply_wav", orb=kwargs["orb"])
        return True

    sleeps: list[float] = []
    in_session = threading.Event()

    with patch.object(voice_loop, "play_wav_bytes", side_effect=_fake_play_wav), \
         patch.object(voice_loop, "_run_turn", side_effect=_fake_run_turn), \
         patch.object(voice_loop.time, "sleep", side_effect=lambda s: (sleeps.append(s), events.append(("sleep", s)))):
        turn_out = voice_loop._run_wake_conversation_session(
            detector=_FakeDetector(),
            recorder=_FakeRecorder(),
            orb=_FakeOrb(),
            greeting_bytes=_make_valid_wav_bytes(),
            stt=MagicMock(),
            llm=MagicMock(),
            tts_manager=MagicMock(),
            speaker=SpeakerProfile(name="mother", reference_clips=[]),
            turn_start=0,
            debug_timing=False,
            session=None,
            summariser=None,
            ltm=None,
            in_wake_session=in_session,
        )

    assert turn_out == 1
    assert not in_session.is_set()
    assert record_calls == [NO_SPEECH_TIMEOUT, NO_SPEECH_TIMEOUT]
    assert sleeps == [GREETING_TO_RECORDER_DELAY_S, GREETING_TO_RECORDER_DELAY_S]

    # Exact Siri lifecycle ordering + echo guards:
    assert events == [
        ("detector.pause",),
        ("orb.send", "speaking"),      # session greets
        ("orb.send", "speaking"),      # _deliver_audio for greeting
        ("play_wav_bytes", 8044),
        ("sleep", 0.25),               # 250ms guard before opening mic
        ("orb.send", "listening"),
        ("recorder.record", 8.0),
        ("orb.send", "thinking"),
        ("run_turn", 1),
        ("orb.send", "speaking"),      # _deliver_audio for reply
        ("play_wav_bytes", 9),
        ("sleep", 0.25),               # 250ms guard before follow-up mic
        ("orb.send", "listening"),
        ("recorder.record", 8.0),      # 8.0s silence -> None
        ("orb.send", "idle"),
        ("detector.resume", ECHO_GUARD_RESUME_DELAY_S),  # 600ms echo guard
    ]


def test_wake_session_restores_idle_and_resumes_detector_on_turn_error():
    import voice_loop

    events: list[tuple] = []

    class _FakeDetector:
        def pause(self):
            events.append(("pause",))

        def resume(self, echo_guard_delay: float = 0.0):
            events.append(("resume", echo_guard_delay))

    class _FakeOrb:
        def send(self, state: str, level: float = 0.0):
            events.append(("orb", state))

    class _FakeRecorder:
        def record(self, no_speech_timeout_s: float | None = None):
            return np.ones(800, dtype=np.float32) * 0.1

    in_session = threading.Event()
    with patch.object(voice_loop, "play_wav_bytes"), \
         patch.object(voice_loop, "_run_turn", side_effect=RuntimeError("boom")), \
         patch.object(voice_loop.time, "sleep"):
        with pytest.raises(RuntimeError, match="boom"):
            voice_loop._run_wake_conversation_session(
                detector=_FakeDetector(),
                recorder=_FakeRecorder(),
                orb=_FakeOrb(),
                greeting_bytes=_make_valid_wav_bytes(),
                stt=MagicMock(),
                llm=MagicMock(),
                tts_manager=MagicMock(),
                speaker=SpeakerProfile(name="mother", reference_clips=[]),
                turn_start=0,
                debug_timing=False,
                session=None,
                summariser=None,
                ltm=None,
                in_wake_session=in_session,
            )

    assert not in_session.is_set()
    assert events[-2:] == [
        ("orb", "idle"),
        ("resume", ECHO_GUARD_RESUME_DELAY_S),
    ]


# ── CLI backward-compatibility test ───────────────────────────────────────────

def test_run_py_cli_preserves_legacy_defaults_and_supports_phase3_flags(monkeypatch):
    import runpy
    import voice_loop

    captured = {}

    def _fake_voice_loop(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(voice_loop, "run_voice_loop", _fake_voice_loop)
    run_py = str(BACKEND_DIR / "run.py")

    # Legacy command must behave identically without --wake
    monkeypatch.setattr(sys, "argv", ["run.py", "--lang", "auto", "--mother-voice"])
    runpy.run_path(run_py, run_name="__main__")
    assert captured["wake_mode"] is False
    assert captured["no_orb"] is False
    assert captured["trigger_mode"] is None

    # Phase 3 --wake command
    captured.clear()
    monkeypatch.setattr(sys, "argv", ["run.py", "--lang", "auto", "--mother-voice", "--wake"])
    runpy.run_path(run_py, run_name="__main__")
    assert captured["wake_mode"] is True
    assert captured["no_orb"] is False
    assert captured["trigger_mode"] is None

    # Phase 3 --wake --no-orb --trigger vosk
    captured.clear()
    monkeypatch.setattr(sys, "argv", ["run.py", "--wake", "--no-orb", "--trigger", "vosk"])
    runpy.run_path(run_py, run_name="__main__")
    assert captured["wake_mode"] is True
    assert captured["no_orb"] is True
    assert captured["trigger_mode"] == "vosk"


def test_open_youtube_and_play_telugu_song_routes_to_youtube_only(monkeypatch):
    from unittest.mock import MagicMock
    from actions import compound_executor, music_player
    from actions.action_router import ActionResult, ActionRouter, ActionType
    from intent.parser import parse_intent
    from tools.copilot_tool import _parse_open_project

    assert _parse_open_project("Open YouTube and play a Telugu song") is None

    yt_calls = []
    spotify_calls = []
    browser_calls = []

    monkeypatch.setattr(
        music_player,
        "_launch_youtube",
        lambda q, kind="generic", spoken="": (
            yt_calls.append((q, kind, spoken))
            or ActionResult(
                success=True,
                action=ActionType.PLAY_MUSIC,
                target=q,
                message=spoken or f"Playing {q} on YouTube.",
            )
        ),
    )
    monkeypatch.setattr(
        music_player,
        "_launch_spotify_search",
        lambda *a, **kw: (
            spotify_calls.append((a, kw))
            or ActionResult(success=True, action=ActionType.PLAY_MUSIC, message="Spotify")
        ),
    )
    monkeypatch.setattr(
        "actions.browser_launcher.open_url",
        lambda *a, **kw: browser_calls.append((a, kw))
        or ActionResult(success=True, action=ActionType.OPEN_URL, message="web"),
    )

    router = ActionRouter(MagicMock())
    parsed = parse_intent("Open YouTube and play a Telugu song")
    res = router.route(parsed)
    assert res.success is True
    assert spotify_calls == []
    assert browser_calls == []
    assert len(yt_calls) == 1
    assert yt_calls[0][0] == "Telugu song"
    assert "YouTube" in res.message


def test_play_some_music_bujji_strips_wake_vocative(monkeypatch):
    from actions import music_player
    from actions.action_router import ActionResult, ActionType
    from intent.parser import parse_intent

    parsed = parse_intent("Play some music, Bujji")
    assert parsed.intent in (ActionType.PLAY_MUSIC, ActionType.PLAY_TRACK)
    assert "bujji" not in (parsed.target or "").lower()

    captured = []
    monkeypatch.setattr(
        music_player,
        "_launch_spotify_search",
        lambda search_q, kind="generic", spoken="": (
            captured.append((search_q, kind, spoken))
            or ActionResult(True, ActionType.PLAY_MUSIC, search_q, spoken)
        ),
    )
    res = music_player.play_music("some music, Bujji", kind="generic")
    assert res.success is True
    assert captured[0][0] == "today's top hits"
    assert captured[0][2] == "Playing music on Spotify."


def test_stt_config_cpu_fast_defaults_and_auto_detect_guards(monkeypatch):
    from types import SimpleNamespace
    import numpy as np
    from stt.config import STTConfig
    from stt.transcriber import WhisperTranscriber

    for k in ("BUJJI_STT_BEAM_SIZE", "BUJJI_STT_BEST_OF", "BUJJI_STT_VAD_FILTER", "BUJJI_STT_CPU_THREADS"):
        monkeypatch.delenv(k, raising=False)

    cfg = STTConfig.from_env()
    assert cfg.beam_size == 1
    assert cfg.best_of == 1
    assert cfg.cpu_threads == 4
    assert cfg.vad_filter is False

    prompts_seen = []

    class _FakeModel:
        def __init__(self, probs, te_lp=-1.4, en_lp=-0.22):
            self.probs = probs
            self.te_lp = te_lp
            self.en_lp = en_lp

        def detect_language(self, _audio):
            return ("te", 0.2, self.probs)

        def transcribe(self, _audio, **kwargs):
            prompts_seen.append((kwargs.get("language"), kwargs.get("initial_prompt")))
            lang = kwargs.get("language")
            if lang == "te":
                seg = SimpleNamespace(
                    text="మీరున్నారి సందికోట్",
                    start=0.0,
                    end=1.2,
                    avg_logprob=self.te_lp,
                    no_speech_prob=0.1,
                    compression_ratio=1.1,
                )
                return [seg], SimpleNamespace(language="te", language_probability=0.5, duration=1.5)
            seg = SimpleNamespace(
                text="Open YouTube",
                start=0.0,
                end=1.2,
                avg_logprob=self.en_lp,
                no_speech_prob=0.05,
                compression_ratio=1.1,
            )
            return [seg], SimpleNamespace(language="en", language_probability=0.9, duration=1.5)

    # Case 1: weak probabilities p(te)=0.204, p(en)=0.030 -> must pick 'en' directly + EN prompt
    tr = WhisperTranscriber(STTConfig(stt_language="auto", device="cpu", compute_type="int8"))
    tr._model = _FakeModel([("te", 0.204), ("en", 0.030)])
    tr._resolved_device = "cpu"
    audio = (0.1 * np.sin(2 * np.pi * 440 * np.arange(16000) / 16000)).astype(np.float32)
    res1 = tr.transcribe_numpy(audio, sample_rate=16000)
    assert res1.language == "en"
    assert "youtube" in res1.text.lower()
    assert prompts_seen[-1][0] == "en"
    assert "నమస్కారం" not in (prompts_seen[-1][1] or "")

    # Case 2: borderline p(te)=0.50, p(en)=0.10 with low Telugu conf -> retries English & switches
    prompts_seen.clear()
    tr._model = _FakeModel([("te", 0.50), ("en", 0.10)], te_lp=-1.5, en_lp=-0.20)
    res2 = tr.transcribe_numpy(audio, sample_rate=16000)
    assert res2.language == "en"
    assert "open youtube" in res2.text.lower()
    assert [p[0] for p in prompts_seen] == ["te", "en"]


def test_greeting_trim_wav_silence_cuts_trailing_dead_air():
    import io
    import numpy as np
    import soundfile as sf
    from greeting import _trim_wav_silence

    sr = 24000
    speech = (0.35 * np.sin(2 * np.pi * 300 * np.arange(int(sr * 1.2)) / sr)).astype(np.float32)
    silence = np.zeros(int(sr * 0.8), dtype=np.float32)
    combined = np.concatenate([silence[: int(sr * 0.2)], speech, silence])
    buf = io.BytesIO()
    sf.write(buf, combined, sr, format="WAV", subtype="PCM_16")
    raw_bytes = buf.getvalue()

    trimmed_bytes = _trim_wav_silence(raw_bytes)
    trimmed_arr, trimmed_sr = sf.read(io.BytesIO(trimmed_bytes), dtype="float32")
    assert trimmed_sr == sr
    assert 1.15 <= len(trimmed_arr) / trimmed_sr <= 1.35


def test_responsive_tts_routes_wake_telugu_on_cpu_to_fast_fallback(monkeypatch):
    from types import SimpleNamespace
    import voice_loop

    calls = []

    class _FakePrimary:
        def generate_speech(self, text, language="en", speaker_profile=None):
            calls.append(("primary", language, text))
            return b"PRIMARY"

    class _FakeFast:
        def generate_speech(self, text, language="en", speaker_profile=None):
            calls.append(("edge_tts", language, text))
            return b"FAST"

    fake_mgr = SimpleNamespace(
        engines={"edge_tts": _FakeFast()},
        fallback_routing={"en": "edge_tts"},
        generate_speech=_FakePrimary().generate_speech,
    )
    monkeypatch.setattr(voice_loop, "_has_usable_gpu", lambda: False)
    monkeypatch.delenv("BUJJI_MOTHER_VOICE_DYNAMIC_CPU", raising=False)

    out_wake_te = voice_loop._synthesize_speech_responsive(
        fake_mgr, "నమస్కారం", "te", speaker=None, wake_mode=True
    )
    assert out_wake_te == b"FAST"
    assert calls[-1][0] == "edge_tts"

    out_legacy = voice_loop._synthesize_speech_responsive(
        fake_mgr, "Hello", "en", speaker=None, wake_mode=False
    )
    assert out_legacy == b"PRIMARY"


def test_wake_engine_uses_100ms_stream_blocksize(monkeypatch):
    import sys
    from types import SimpleNamespace
    import wake

    captured = {}
    stream_opened = threading.Event()

    class _FakeStream:
        def __init__(self, **kwargs):
            captured.update(kwargs)
            stream_opened.set()

        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    class _FakeVoskRec:
        def SetWords(self, _v):
            pass

        def SetPartialWords(self, _v):
            pass

        def AcceptWaveform(self, _data):
            return False

        def PartialResult(self):
            return '{"partial": ""}'

        def Result(self):
            return '{"text": ""}'

        def FinalResult(self):
            return '{"text": ""}'

        def Reset(self):
            pass

    fake_vosk = SimpleNamespace(
        SetLogLevel=lambda _lvl: None,
        Model=lambda _path: SimpleNamespace(vosk_model_find_word=lambda _w: 1),
        KaldiRecognizer=lambda _m, _sr, _g: _FakeVoskRec(),
    )
    monkeypatch.setitem(sys.modules, "vosk", fake_vosk)
    monkeypatch.setattr("sounddevice.InputStream", _FakeStream)

    eng = wake.VoskWakeEngine(model_path=str(BACKEND_DIR / "models" / "vosk-model-small-en-in"))
    try:
        eng.start(callback=lambda *_a: None)
        assert stream_opened.wait(timeout=2.0)
    finally:
        eng.stop()
    assert captured["blocksize"] == 1600
    assert captured["samplerate"] == 16000
    assert captured["channels"] == 1


def test_wake_engine_open_stream_retries_on_boot_audio_delay(monkeypatch):
    import sys
    from types import SimpleNamespace
    import wake

    attempts = {"count": 0}
    sleeps = []

    class _FakeStream:
        def start(self):
            pass

        def stop(self):
            pass

        def close(self):
            pass

    def _flaky_input_stream(**_kwargs):
        attempts["count"] += 1
        if attempts["count"] < 3:
            raise OSError("Audio service still starting")
        return _FakeStream()

    class _FakeVoskRec:
        def SetWords(self, _v):
            pass

        def SetPartialWords(self, _v):
            pass

        def Reset(self):
            pass

    fake_vosk = SimpleNamespace(
        SetLogLevel=lambda _lvl: None,
        Model=lambda _path: SimpleNamespace(vosk_model_find_word=lambda _w: 1),
        KaldiRecognizer=lambda _m, _sr, _g: _FakeVoskRec(),
    )
    monkeypatch.setitem(sys.modules, "vosk", fake_vosk)
    monkeypatch.setattr("sounddevice.InputStream", _flaky_input_stream)
    monkeypatch.setattr(wake.time, "sleep", lambda s: sleeps.append(s))

    eng = wake.VoskWakeEngine(model_path=str(BACKEND_DIR / "models" / "vosk-model-small-en-in"))
    eng._open_stream(retries=4, retry_delay_s=0.5)
    assert attempts["count"] == 3
    assert sleeps == [0.5, 1.0]
    eng._close_stream()


def test_run_py_single_instance_mutex_log_rotation_and_startup_delay(tmp_path: Path, monkeypatch):
    import importlib
    import uuid
    import run as run_mod

    importlib.reload(run_mod)

    # 1. Log rotation threshold
    log_file = tmp_path / "backend.log"
    log_file.write_bytes(b"x" * 128)
    run_mod._rotate_log_if_large(log_file, max_bytes=64)
    assert not log_file.exists()
    assert (tmp_path / "backend.log.1").is_file()

    # 2. Single-instance Windows kernel mutex deduplicates duplicate wake launches
    if sys.platform == "win32":
        unique_name = f"Local\\BujjiTestMutex_{uuid.uuid4().hex}"
        h1 = run_mod._acquire_wake_single_instance(tmp_path, mutex_name=unique_name)
        assert h1 is not None
        assert (tmp_path / "Bujji" / "logs" / "backend.pid").is_file()
        h2 = run_mod._acquire_wake_single_instance(tmp_path, mutex_name=unique_name)
        assert h2 is None

    # 3. Launcher files & tray assets exist
    repo_root = BACKEND_DIR.parent
    for rel in (
        "start_bujji.bat",
        "stop_bujji.bat",
        "install_autostart.bat",
        "uninstall_autostart.bat",
        "scripts/launch_bujji_hidden.vbs",
        "orb/assets/tray-icon.png",
        "orb/assets/bujji.ico",
    ):
        assert (repo_root / rel).is_file(), f"Missing launcher asset: {rel}"


def test_run_py_startup_delay_flag(monkeypatch):
    import runpy
    import time
    import voice_loop

    calls = []
    slept = []
    monkeypatch.setattr(voice_loop, "run_voice_loop", lambda **kw: calls.append(kw))
    monkeypatch.setattr(time, "sleep", lambda s: slept.append(s))
    monkeypatch.setattr(
        sys,
        "argv",
        ["run.py", "--lang", "auto", "--mother-voice", "--wake", "--startup-delay", "3.5"],
    )
    runpy.run_path(str(BACKEND_DIR / "run.py"), run_name="__main__")
    assert slept == [3.5]
    assert len(calls) == 1
    assert calls[0]["wake_mode"] is True
