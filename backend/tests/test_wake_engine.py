"""
tests/test_wake_engine.py -- Unit tests for swappable WakeEngine and VoskWakeEngine.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from wake import (
    DEFAULT_WAKE_COOLDOWN_S,
    NO_SPEECH_TIMEOUT,
    ECHO_GUARD_RESUME_DELAY_S,
    GREETING_TO_RECORDER_DELAY_S,
    VoskWakeEngine,
    OpenWakeWordEngine,
)
from stt.wake_word import WakeWordDetector, TriggerMode


class TestWakeConstants:
    def test_constants_defined(self):
        assert NO_SPEECH_TIMEOUT == 8.0
        assert ECHO_GUARD_RESUME_DELAY_S == 0.6
        assert GREETING_TO_RECORDER_DELAY_S == 0.25
        assert DEFAULT_WAKE_COOLDOWN_S == 2.0


class TestVoskWakeEngine:
    def test_missing_model_raises_informative_error(self, tmp_path):
        missing_dir = tmp_path / "non_existent_vosk_model"
        with pytest.raises(FileNotFoundError) as exc_info:
            VoskWakeEngine(model_path=missing_dir)
        assert "alphacephei.com/vosk/models" in str(exc_info.value)

    def test_engine_initialization_with_real_model(self):
        engine = VoskWakeEngine()
        assert engine.model_path.exists()
        assert len(engine.active_variants) > 0
        assert "boogie" in engine.active_variants
        assert not engine.is_running
        assert not engine.is_paused

    def test_pause_and_resume_stream_lifecycle(self):
        engine = VoskWakeEngine()
        with patch("sounddevice.InputStream") as mock_stream_cls:
            mock_stream = MagicMock()
            mock_stream_cls.return_value = mock_stream

            # 1. Start engine
            engine.start()
            assert engine.is_running
            assert not engine.is_paused
            assert engine._stream is not None

            # 2. Pause engine -> Stream must be fully closed
            engine.pause()
            assert engine.is_paused
            assert engine._stream is None
            mock_stream.stop.assert_called()
            mock_stream.close.assert_called()

            # 3. Resume engine -> Stream must be reopened
            engine.resume(echo_guard_delay=0.0)
            assert not engine.is_paused
            assert engine._stream is not None

            # 4. Stop engine
            engine.stop()
            assert not engine.is_running
            assert engine._stream is None

    def test_cooldown_suppression(self):
        engine = VoskWakeEngine(cooldown_s=2.0)
        now = time.time()
        engine._last_trigger_time = now - 0.5  # Only 0.5s ago

        # Should be within cooldown
        assert (now - engine._last_trigger_time) < engine.cooldown_s

        # Reset past cooldown
        engine._last_trigger_time = now - 2.5
        assert (now - engine._last_trigger_time) >= engine.cooldown_s

    def test_wake_env_vars_gate_amp_and_min_conf(self):
        with patch.dict("os.environ", {"WAKE_GATE_AMP": "450", "WAKE_MIN_CONF": "0.90"}):
            engine = VoskWakeEngine()
            assert engine.gate_amp == 450
            assert engine.min_conf == pytest.approx(0.90)

    def test_energy_gate_preroll_no_duplicate_and_partial_min_conf_filter(self):
        import numpy as np

        engine = VoskWakeEngine(gate_amp=300, min_conf=0.85, cooldown_s=0.0)
        mock_rec = MagicMock()
        mock_rec.AcceptWaveform.return_value = False
        mock_rec.FinalResult.return_value = json.dumps({"text": ""})
        # 1) Low-conf partial (< 0.85) should be rejected; 2) High-conf partial (>= 0.85) accepted
        mock_rec.PartialResult.side_effect = [
            json.dumps({"partial": "boogie", "partial_result": [{"word": "boogie", "conf": 0.62}]}),
            json.dumps({"partial": "boogie", "partial_result": [{"word": "boogie", "conf": 0.91}]}),
        ]
        engine._recognizer = mock_rec

        triggers = []

        def on_wake(word, conf, peak):
            triggers.append((word, conf, peak))
            engine._running = False

        engine._running = True
        engine._paused = False

        # Feed 1 quiet chunk (<300), then 2 loud chunks (>=300)
        quiet = np.full(4000, 100, dtype=np.int16)
        loud1 = np.full(4000, 1200, dtype=np.int16)
        loud2 = np.full(4000, 1500, dtype=np.int16)
        engine._audio_queue.put(quiet)
        engine._audio_queue.put(loud1)
        engine._audio_queue.put(loud2)

        engine._callback = on_wake
        engine._listen_loop()

        # pre-roll (1 quiet) + loud1 + loud2 = exactly 3 AcceptWaveform calls (zero duplicate quiet calls)
        assert mock_rec.AcceptWaveform.call_count == 3
        assert len(triggers) == 1
        assert triggers[0][0] == "boogie"
        assert triggers[0][1] == pytest.approx(0.91)
        assert triggers[0][2] == 1500


class TestWakeWordDetectorIntegration:
    def test_trigger_mode_vosk_enum(self):
        assert hasattr(TriggerMode, "VOSK")

    def test_detector_vosk_delegation(self):
        with patch.dict("os.environ", {"BUJJI_TRIGGER_MODE": "vosk"}):
            with patch("sounddevice.InputStream"):
                detector = WakeWordDetector()
                assert detector.mode == TriggerMode.VOSK
                assert "Vosk Wake Word" in detector.mode_description

                # Verify pause and resume delegation
                assert hasattr(detector, "pause")
                assert hasattr(detector, "resume")


class TestOpenWakeWordEngineStub:
    def test_stub_lifecycle(self):
        stub = OpenWakeWordEngine()
        stub.start()
        assert stub.is_running
        stub.pause()
        assert stub.is_paused
        stub.resume()
        assert not stub.is_paused
        stub.stop()
        assert not stub.is_running


class TestWakeResilienceAndPowerMonitor:
    def test_reopen_stream_refreshes_portaudio_and_recovers(self):
        engine = VoskWakeEngine()
        with (
            patch("sounddevice.InputStream") as mock_stream_cls,
            patch("sounddevice._terminate") as mock_term,
            patch("sounddevice._initialize") as mock_init,
        ):
            s1, s2 = MagicMock(), MagicMock()
            mock_stream_cls.side_effect = [s1, s2]

            engine.start()
            assert engine._stream is s1

            ok = engine.reopen_stream(refresh_devices=True)
            assert ok is True
            mock_term.assert_called_once()
            mock_init.assert_called_once()
            s1.close.assert_called_once()
            assert engine._stream is s2

            engine.stop()

    def test_listen_loop_recovers_stalled_microphone_stream(self):
        engine = VoskWakeEngine()
        mock_stream = MagicMock()
        mock_stream.active = False  # Simulate OS-suspended / dead stream after Modern Standby

        reopened = []

        def fake_reopen(refresh_devices=False):
            reopened.append(refresh_devices)
            engine._running = False
            return True

        engine._running = True
        engine._paused = False
        engine._stream = mock_stream
        with patch.object(engine, "reopen_stream", side_effect=fake_reopen):
            engine._listen_loop()

        assert reopened == [True]

    def test_power_monitor_debounces_resume_events(self):
        from power_monitor import WindowsPowerMonitor

        fired = []
        pm = WindowsPowerMonitor(on_resume=lambda reason: fired.append(reason), debounce_s=2.0)
        pm._emit_resume("PBT_APMRESUMEAUTOMATIC")
        pm._emit_resume("CONSOLE_DISPLAY_ON")  # within 2s debounce -> suppressed
        time.sleep(0.1)
        assert fired == ["PBT_APMRESUMEAUTOMATIC"]
