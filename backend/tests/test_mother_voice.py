from pathlib import Path
import pytest
import env_setup
from voice_loop import build_tts_manager
from tts.engine import SpeakerProfile

def test_mother_voice_files_exist():
    voice_samples_dir = env_setup.VOICE_SAMPLES
    assert (voice_samples_dir / "reference.wav").exists(), "reference.wav must exist"
    assert (voice_samples_dir / "mother_voice.wav").exists(), "mother_voice.wav must exist"
    assert (voice_samples_dir / "mother_english_conversational.wav").exists(), "mother_english_conversational.wav must exist"
    assert (voice_samples_dir / "mother_telugu_advice.wav").exists(), "mother_telugu_advice.wav must exist"

def test_build_tts_manager_loads_mother_profile(monkeypatch):
    monkeypatch.delenv("BUJJI_MOTHER_VOICE_ENABLED", raising=False)
    manager, speaker = build_tts_manager()
    assert isinstance(speaker, SpeakerProfile)
    assert len(speaker.reference_clips) >= 1
    # Check that clips exist on disk
    for clip in speaker.reference_clips:
        assert clip.exists()
    
    # Check routing
    assert manager.routing.get("en") == "xtts"
    assert manager.routing.get("te") == "edge_tts"


def test_greeting_does_not_trigger_datetime_tool():
    """Verify 'Hello, how are you today?' does NOT get hijacked by datetime tool."""
    from tools import tool_router
    # Greeting should fall through to conversational brain (None)
    assert tool_router.route("Hello, how are you today?") is None
    assert tool_router.route("how are you today") is None
    assert tool_router.route("hello how are you") is None

    # Intentional date queries should still match datetime
    date_route = tool_router.route("what is the date today")
    assert date_route is not None
    assert date_route[0] == "datetime"

    time_route = tool_router.route("what time is it")
    assert time_route is not None
    assert time_route[0] == "datetime"


def test_instant_mother_voice_response_to_greeting():
    """Verify greeting returns immediate pre-rendered mother voice audio (<5ms, 0% CPU)."""
    import os
    from tts.hybrid_turn_manager import hybrid_turn_manager

    # English greeting
    match = hybrid_turn_manager.get_contextual_response("Hello, how are you today?", "en")
    assert match is not None
    reply_text, audio_bytes = match
    assert "Hello, how are you today?" in reply_text
    assert len(audio_bytes) > 1000
    assert audio_bytes.startswith(b"RIFF")

    # Telugu greeting
    te_match = hybrid_turn_manager.get_contextual_response("నమస్కారం, ఈ రోజు మీరు ఎలా ఉన్నారు?", "te")
    assert te_match is not None
    te_text, te_audio = te_match
    assert "నమస్కారం" in te_text
    assert len(te_audio) > 1000
    assert te_audio.startswith(b"RIFF")


def test_silence_recorder_defaults_to_fast_cutoff():
    """Verify SilenceBasedRecorder default silence duration is <= 0.8s for fast stop."""
    from stt.silence_detector import SilenceBasedRecorder
    rec = SilenceBasedRecorder()
    assert rec.silence_duration_s <= 0.8


def test_dynamic_queries_do_not_match_greeting():
    """Verify queries asking for time, date, weather etc. never get hijacked by canned greetings."""
    from tts.hybrid_turn_manager import hybrid_turn_manager

    # Dynamic queries must return None so real tools or LLM are executed
    assert hybrid_turn_manager.get_contextual_response("What is the time right now?", "en") is None
    assert hybrid_turn_manager.get_contextual_response("what time is it", "en") is None
    assert hybrid_turn_manager.get_contextual_response("what is today's date", "en") is None
    assert hybrid_turn_manager.get_contextual_response("Hello, what is the date today?", "en") is None
    assert hybrid_turn_manager.get_contextual_response("what is the weather like", "en") is None
    assert hybrid_turn_manager.get_contextual_response("ఈ రోజు సమయం ఎంత?", "te") is None


def test_instant_tools_not_acknowledged():
    """Verify instant local tools (time, date, battery, etc.) do NOT play acknowledgement filler."""
    from tts.hybrid_turn_manager import hybrid_turn_manager

    assert hybrid_turn_manager.should_acknowledge("what time is it", tool_name="datetime") is False
    assert hybrid_turn_manager.should_acknowledge("what is the date", tool_name="time_and_date") is False
    assert hybrid_turn_manager.should_acknowledge("how much battery is left", tool_name="battery") is False
    assert hybrid_turn_manager.should_acknowledge("what time is it", tool_name=None) is False


def test_strict_gpu_gate_raises_on_cpu():
    """Verify strict GPU gate blocks dynamic generation on CPU-only runtime."""
    from tts.adapters.mother_voice_adapter import (
        MotherVoiceTTSEngine,
        GPUUnavailableError,
        verify_gpu_runtime,
    )
    import torch

    # Verify preflight raises when no GPU provider is active
    if not (torch.cuda.is_available() or (hasattr(torch, "xpu") and torch.xpu.is_available())):
        with pytest.raises(GPUUnavailableError) as exc_info:
            verify_gpu_runtime()
        assert "Strict GPU-only gate" in str(exc_info.value)
        assert "Intel Iris Xe" in str(exc_info.value) or "PyTorch runtime" in str(exc_info.value)

        # Engine generate() must fail fast with GPUUnavailableError
        engine = MotherVoiceTTSEngine(enforce_gpu_gate=True)
        with pytest.raises(GPUUnavailableError):
            engine.generate("Hello world", "en", SpeakerProfile(name="test", reference_clips=[]))


