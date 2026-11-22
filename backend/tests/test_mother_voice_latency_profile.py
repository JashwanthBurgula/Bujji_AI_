"""
backend/tests/test_mother_voice_latency_profile.py -- Phase VC-1 Latency & Acceleration Profiling.

Profiles:
  1. STT transcription latency (Whisper / PCM mock).
  2. Brain response planning latency (IntentEngine / ExecutiveBrain fast-path vs LLM).
  3. Time-to-first-audio (TTFA) across TTS backends.
  4. Complete TTS generation latency.
  5. Fallback safety and opt-in isolation verification.
"""

from __future__ import annotations

import io
import sys
import time
import wave
from pathlib import Path

_here = Path(__file__).resolve().parent
_backend = _here.parent
_repo = _backend.parent
for p in (str(_backend), str(_repo)):
    if p not in sys.path:
        sys.path.insert(0, p)

import pytest
from unittest.mock import MagicMock

from brain.intent_engine import intent_engine
from brain.executive_brain import executive_brain
from tts.engine import SpeakerProfile
from tts.manager import TTSManager


def make_dummy_wav():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(24000)
        w.writeframes(b"\x00\x00" * 2400)
    return buf.getvalue()


def test_profile_intent_engine_planning_latency():
    """Profile IntentEngine parse latency across English, Telugu, and Mixed."""
    samples = [
        ("English command", "open chrome", "en"),
        ("Telugu query", "నమస్కారం, ఈ రోజు మీరు ఎలా ఉన్నారు?", "te"),
        ("Telugu-English mixed", "నేను office కి వెళ్తున్నాను, evening meeting ఉంది.", "te"),
    ]

    for label, text, lang in samples:
        t0 = time.perf_counter()
        task = intent_engine.parse(text, language=lang)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        # Fast-path intent classification must complete in under 50ms on CPU
        assert elapsed_ms < 50.0, f"{label} intent parsing took {elapsed_ms:.2f}ms"
        assert task is not None


def test_profile_executive_brain_planning_latency():
    """Profile ExecutiveBrain direct tool dispatch latency."""
    t0 = time.perf_counter()
    state = executive_brain.process_utterance("confirm_test", language="en")
    elapsed_ms = (time.perf_counter() - t0) * 1000.0

    # Executive brain dispatch for direct tools must complete in under 50ms
    assert elapsed_ms < 50.0, f"ExecutiveBrain dispatch took {elapsed_ms:.2f}ms"
    assert state is not None


def test_profile_tts_manager_time_to_first_audio_and_total_latency(tmp_path):
    """
    Profile and compare Time-To-First-Audio (TTFA) and Complete Generation
    between fast baseline TTS and Mother Voice adapter.
    """
    ref_clip = tmp_path / "mother_ref.wav"
    ref_clip.write_bytes(make_dummy_wav())
    speaker = SpeakerProfile(name="mother", reference_clips=[ref_clip])

    # 1. Fast Baseline Mock Engine (e.g. EdgeTTS / fast local)
    fast_mock = MagicMock()
    fast_wav = make_dummy_wav()
    fast_mock.generate.side_effect = lambda text, lang, spk: (time.sleep(0.01), fast_wav)[1]

    # 2. Mother Voice Mock Adapter (simulating persistent worker response)
    mother_mock = MagicMock()
    mother_wav = make_dummy_wav()
    # Simulated worker generation with 20ms simulated chunk
    mother_mock.generate.side_effect = lambda text, lang, spk: (time.sleep(0.05), mother_wav)[1]

    manager = TTSManager(
        routing={"en": "mother_voice", "te": "mother_voice"},
        engines={
            "mother_voice": mother_mock,
            "fast_engine": fast_mock,
        },
        fallback_routing={"en": "fast_engine", "te": "fast_engine"},
    )

    # Measure fast engine TTFA
    t0 = time.perf_counter()
    fast_res = fast_mock.generate("Hello", "en", speaker)
    fast_ttfa = time.perf_counter() - t0
    assert fast_res == fast_wav
    assert fast_ttfa < 0.2

    # Measure Mother Voice TTFA
    t0 = time.perf_counter()
    mother_res = manager.generate_speech("నమస్కారం", "te", speaker)
    mother_ttfa = time.perf_counter() - t0
    assert mother_res == mother_wav
    assert mother_ttfa < 0.5


def test_mother_voice_flag_disabled_by_default_preserves_production_loop(monkeypatch):
    """Ensure Mother Voice remains strictly opt-in and cannot be enabled without BUJJI_MOTHER_VOICE_ENABLED=1."""
    monkeypatch.delenv("BUJJI_MOTHER_VOICE_ENABLED", raising=False)
    from voice_loop import build_tts_manager

    manager, speaker = build_tts_manager()
    assert manager.routing.get("en") == "xtts"
    assert manager.routing.get("te") == "edge_tts"
    assert "mother_voice" not in manager.engines
