import io
import json
import sys
import wave
from pathlib import Path

_here = Path(__file__).resolve().parent
_backend = _here.parent
if str(_backend) not in sys.path:
    sys.path.insert(0, str(_backend))

import pytest

from tts.engine import SpeakerProfile
from tts.adapters.mother_voice_adapter import MotherVoiceTTSEngine


def make_wav_bytes():
    target = io.BytesIO()
    with wave.open(target, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(b"\x00\x00" * 100)
    return target.getvalue()


class FakeProcess:
    def __init__(self, output_file):
        self.stdin = io.StringIO()
        self.stdout = io.StringIO(
            json.dumps({"ready": True}) + "\n"
            + json.dumps({
                "ok": True,
                "result": {"output_file": str(output_file)},
            }) + "\n"
        )
        self.returncode = None

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        self.returncode = 0
        return 0

    def kill(self):
        self.returncode = -9


def test_mother_adapter_supports_telugu_and_english():
    engine = MotherVoiceTTSEngine()
    assert set(engine.supported_languages) == {"en", "te", "mixed"}
    engine.close()


def test_mother_adapter_rejects_unsupported_language():
    engine = MotherVoiceTTSEngine()
    speaker = SpeakerProfile.__new__(SpeakerProfile)

    with pytest.raises(ValueError):
        engine.generate("Hello", "hi", speaker)

    engine.close()


def test_mother_adapter_returns_wav_bytes_and_removes_temp_output(tmp_path):
    wav_path = tmp_path / "test.wav"
    expected = make_wav_bytes()
    wav_path.write_bytes(expected)

    fake = FakeProcess(wav_path)
    engine = MotherVoiceTTSEngine(
        python_exe=str(tmp_path / "fake_python.exe"),
        worker_script=str(tmp_path / "fake_worker.py"),
        root_dir=str(tmp_path),
        popen_factory=lambda *args, **kwargs: fake,
        enforce_gpu_gate=False,
    )

    # _start_worker checks paths before Popen; simulate those local files.
    engine._python.touch()
    engine._worker_script.touch()

    speaker_ref = tmp_path / "ref.wav"
    speaker_ref.write_bytes(expected)
    speaker = SpeakerProfile(name="mother", reference_clips=[speaker_ref])

    output = engine.generate("నమస్కారం", "te", speaker)

    assert output == expected
    assert output.startswith(b"RIFF")
    assert b"WAVE" in output[:16]
    assert not wav_path.exists()
    engine.close()


def test_mother_adapter_resolves_telugu_script_in_mixed_text():
    engine = MotherVoiceTTSEngine()
    # Mixed code-switched sentence
    mixed_text = "నేను office కి వెళ్తున్నాను, evening meeting ఉంది."
    assert engine._resolve_generation_language(mixed_text, "en") == "te"
    assert engine._resolve_generation_language(mixed_text, "te") == "te"

    pure_te = "నమస్కారం, మీరు ఎలా ఉన్నారు?"
    assert engine._resolve_generation_language(pure_te, "en") == "te"
    assert engine._resolve_generation_language(pure_te, "te") == "te"
    engine.close()


def test_mother_adapter_resolves_english_for_ascii_text():
    engine = MotherVoiceTTSEngine()
    ascii_en = "Hello, how are you today? I hope you are doing well."
    assert engine._resolve_generation_language(ascii_en, "en") == "en"
    engine.close()


def test_tts_manager_routes_to_mother_voice_when_configured(tmp_path):
    from tts.manager import TTSManager
    from unittest.mock import MagicMock

    mock_mother = MagicMock()
    mock_mother.generate.return_value = make_wav_bytes()

    mock_edge = MagicMock()
    mock_edge.generate.return_value = make_wav_bytes()

    mock_xtts = MagicMock()
    mock_xtts.generate.return_value = make_wav_bytes()

    manager = TTSManager(
        routing={"en": "mother_voice", "te": "mother_voice"},
        engines={
            "mother_voice": mock_mother,
            "edge_tts": mock_edge,
            "xtts": mock_xtts,
        },
        fallback_routing={"en": "xtts", "te": "edge_tts"},
    )

    ref_clip = tmp_path / "ref.wav"
    ref_clip.write_bytes(make_wav_bytes())
    speaker = SpeakerProfile(name="test", reference_clips=[ref_clip])

    # Test Telugu call
    manager.generate_speech("నమస్కారం", "te", speaker)
    assert mock_mother.generate.call_count == 1
    mock_edge.generate.assert_not_called()

    # Test English call
    manager.generate_speech("Hello", "en", speaker)
    assert mock_mother.generate.call_count == 2
    mock_xtts.generate.assert_not_called()


def test_tts_manager_fallback_on_mother_voice_failure(tmp_path):
    from tts.manager import TTSManager
    from unittest.mock import MagicMock

    failing_mother = MagicMock()
    failing_mother.generate.side_effect = RuntimeError("Worker crashed")

    fallback_edge = MagicMock()
    fallback_wav = make_wav_bytes()
    fallback_edge.generate.return_value = fallback_wav

    fallback_xtts = MagicMock()
    fallback_xtts.generate.return_value = fallback_wav

    manager = TTSManager(
        routing={"en": "mother_voice", "te": "mother_voice"},
        engines={
            "mother_voice": failing_mother,
            "edge_tts": fallback_edge,
            "xtts": fallback_xtts,
        },
        fallback_routing={"en": "xtts", "te": "edge_tts"},
    )

    ref_clip = tmp_path / "ref.wav"
    ref_clip.write_bytes(make_wav_bytes())
    speaker = SpeakerProfile(name="test", reference_clips=[ref_clip])

    # Generating Telugu when mother_voice fails should route to edge_tts fallback
    result = manager.generate_speech("నమస్కారం", "te", speaker)
    assert result == fallback_wav
    assert failing_mother.generate.call_count == 1
    assert fallback_edge.generate.call_count == 1

    # Generating English when mother_voice fails should route to xtts fallback
    result_en = manager.generate_speech("Hello", "en", speaker)
    assert result_en == fallback_wav
    assert failing_mother.generate.call_count == 2
    assert fallback_xtts.generate.call_count == 1


def test_voice_loop_mother_voice_flag_disabled_by_default(monkeypatch):
    import os
    from voice_loop import build_tts_manager
    monkeypatch.delenv("BUJJI_MOTHER_VOICE_ENABLED", raising=False)

    manager, speaker = build_tts_manager()
    assert manager.routing == {"en": "xtts", "te": "edge_tts"}
    assert manager.fallback_routing == {}
    assert "mother_voice" not in manager.engines


def test_voice_loop_mother_voice_flag_enabled(monkeypatch):
    from voice_loop import build_tts_manager
    monkeypatch.setenv("BUJJI_MOTHER_VOICE_ENABLED", "1")

    manager, speaker = build_tts_manager()
    assert manager.routing == {
        "en": "mother_voice",
        "te": "mother_voice",
        "mixed": "mother_voice",
        "te-en": "mother_voice",
    }
    assert manager.fallback_routing in ({"en": "xtts"}, {"en": "edge_tts"})
    assert "mother_voice" in manager.engines
    assert "xtts" in manager.engines
    assert "edge_tts" in manager.engines


def test_mother_adapter_uses_devnull_stderr_when_os_stderr_invalid(tmp_path, monkeypatch):
    import os
    import subprocess
    import sys

    wav_path = tmp_path / "test.wav"
    wav_path.write_bytes(make_wav_bytes())
    fake = FakeProcess(wav_path)
    captured = {}

    def capture_popen(*args, **kwargs):
        captured.update(kwargs)
        return fake

    engine = MotherVoiceTTSEngine(
        python_exe=str(tmp_path / "fake_python.exe"),
        worker_script=str(tmp_path / "fake_worker.py"),
        root_dir=str(tmp_path),
        popen_factory=capture_popen,
        enforce_gpu_gate=False,
    )
    engine._python.touch()
    engine._worker_script.touch()

    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(os, "fstat", lambda fd: (_ for _ in ()).throw(OSError("invalid fd")))

    engine._start_worker()
    assert captured["stderr"] == subprocess.DEVNULL
    engine.close()

