"""
tests/test_remote_companion.py -- Unit tests for Inbound WhatsApp Remote Companion.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from calls.remote_companion import (
    IncomingCallDetector,
    RemoteCallSession,
    RemoteCompanionConfig,
)


class TestRemoteCompanionSecurity:
    def test_authorized_caller_validation(self):
        config = RemoteCompanionConfig(
            authorized_callers=["Jashwanth", "Mom", "+919876543210"]
        )
        detector = IncomingCallDetector(config=config)

        # Authorized cases
        assert detector.is_authorized_caller("Jashwanth")
        assert detector.is_authorized_caller("Jashwanth (Mobile)")
        assert detector.is_authorized_caller("Mom")
        assert detector.is_authorized_caller("+91 98765 43210")
        assert detector.is_authorized_caller("9876543210")

        # Unauthorized / Spam cases
        assert not detector.is_authorized_caller("Unknown Caller")
        assert not detector.is_authorized_caller("Scammer 9999999999")
        assert not detector.is_authorized_caller("Telemarketer")
        assert not detector.is_authorized_caller("")

    def test_authorized_callers_loaded_from_env(self, monkeypatch, tmp_path):
        monkeypatch.setenv("BUJJI_REMOTE_ALLOWED_NUMBERS", "+919876543210, TrustedCaller")
        cfg = RemoteCompanionConfig.load(config_path=tmp_path / "missing.json")
        detector = IncomingCallDetector(config=cfg)
        assert detector.is_authorized_caller("+91 98765 43210")
        assert detector.is_authorized_caller("TrustedCaller")
        assert not detector.is_authorized_caller("RandomStranger")


class TestRemoteCallSessionLifecycle:
    @pytest.fixture
    def session(self):
        detector = MagicMock(spec=IncomingCallDetector)
        detector.config = RemoteCompanionConfig(
            authorized_callers=["Jashwanth"],
            greeting="Hello Jashwanth! Bujji is here.",
            goodbye="Goodbye! Hanging up now.",
        )
        detector.end_active_call.return_value = True
        sess = RemoteCallSession(detector=detector)
        return sess

    def test_start_session_greeting(self, session):
        with patch.object(session, "speak_in_call") as mock_speak:
            greeting = session.start_session("Jashwanth")
            assert session.is_active
            assert session.active_caller == "Jashwanth"
            assert "Hello Jashwanth" in greeting
            mock_speak.assert_called_once_with(greeting)

    def test_process_command_routes_to_tools(self, session):
        with patch.object(session, "speak_in_call") as mock_speak:
            reply = session.process_command("check cpu usage")
            assert "CPU" in reply
            assert "Sir" in reply
            mock_speak.assert_called()

    def test_process_command_fast_path_youtube(self, session):
        with patch.object(session, "speak_in_call") as mock_speak, \
             patch("webbrowser.open") as mock_wb:
            reply = session.process_command("Bujji open youtube and play some music")
            assert "YouTube" in reply
            assert "music" in reply
            mock_wb.assert_called_once()
            mock_speak.assert_called()

    def test_process_command_fast_path_app(self, session):
        with patch.object(session, "speak_in_call") as mock_speak, \
             patch("actions.app_launcher.launch_app") as mock_launch:
            mock_res = MagicMock()
            mock_res.success = True
            mock_launch.return_value = mock_res
            reply = session.process_command("Bujji open notepad")
            assert "Notepad" in reply
            mock_launch.assert_called_once_with("notepad")
            mock_speak.assert_called()

    def test_process_hangup_command(self, session):
        session.is_active = True
        session.active_caller = "Jashwanth"

        with patch.object(session, "speak_in_call") as mock_speak:
            reply = session.process_command("Bujji, hang up now")
            assert "Goodbye" in reply
            assert not session.is_active
            assert session.active_caller is None
            session.detector.end_active_call.assert_called_once()

    def test_run_live_call_loop_processes_command_and_stops_on_hangup(self, session):
        import numpy as np
        session.is_active = True
        session.active_caller = "Jashwanth"

        # Mock detector: call is active on first 2 checks, then hung up (debounced)
        session.detector.is_call_active.return_value = False

        # Mock STT
        mock_stt = MagicMock()
        mock_res = MagicMock()
        mock_res.text = "check system status"
        mock_stt.transcribe_numpy.return_value = mock_res

        dummy_audio = np.zeros(16000, dtype=np.float32)

        with patch("calls.voip_audio.voip_audio_bridge.record_caller_utterance", side_effect=[dummy_audio, None, None, None, None]), \
             patch.object(session, "process_command") as mock_cmd:
            session.run_live_call_loop(stt=mock_stt)
            mock_cmd.assert_called_once_with("check system status")
            assert not session.is_active


class TestVoIPAudioBridge:
    def test_bridge_endpoints_detection(self):
        from calls.voip_audio import VoIPAudioBridge
        bridge = VoIPAudioBridge(sample_rate=16000)
        assert bridge.sample_rate == 16000
        # Check that devices were populated or attempted without raising exceptions
        assert hasattr(bridge, "cable_speaker")
        assert hasattr(bridge, "realtek_speaker")
        assert hasattr(bridge, "loopback_mic")

    def test_bridge_play_empty(self):
        from calls.voip_audio import VoIPAudioBridge
        bridge = VoIPAudioBridge()
        assert bridge.play(b"") is False

    def test_record_hangup_immediate(self):
        import threading
        from calls.voip_audio import VoIPAudioBridge
        bridge = VoIPAudioBridge()
        # If call is inactive right away, it exits immediately without waiting
        res = bridge.record_caller_utterance(is_active_fn=lambda: False)
        assert res is None

        # Test stop_event halts immediately
        stop_evt = threading.Event()
        stop_evt.set()
        res_stopped = bridge.record_caller_utterance(stop_event=stop_evt)
        assert res_stopped is None

    def test_amplify_and_limit(self):
        import numpy as np
        from calls.voip_audio import amplify_and_limit, broadcast_mastering

        dummy = np.array([0.1, -0.2, 0.15, -0.05], dtype=np.float32)
        boosted = amplify_and_limit(dummy)
        assert np.max(np.abs(boosted)) <= 0.95
        assert 0.85 <= np.max(np.abs(boosted)) <= 0.95

        mastered, sr = broadcast_mastering(dummy, orig_sr=24000, target_sr=48000)
        assert sr == 48000
        assert len(mastered) == len(dummy) * 2
        assert np.max(np.abs(mastered)) <= 0.95
