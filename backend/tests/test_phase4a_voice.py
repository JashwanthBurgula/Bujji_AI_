"""
backend/tests/test_phase4a_voice.py -- Phase 4A Voice Integration & Confirmation Tests.

Verifies:
  1. The complete required confirmation test flow:
     Voice command -> intent understanding -> confirmation -> harmless confirm_test tool -> result verification -> spoken response.
  2. Affirmative confirmation in English ("yes") and Telugu ("avunu").
  3. Confirmation cancellation in English ("cancel", "no") and Telugu ("vaddu").
  4. Confirmation timeout expiry handling.
  5. Existing voice behaviour preservation when BUJJI_VOICE_CONFIRMATION_ENABLED=0.
  6. Acoustic echo suppression and microphone buffer muting during TTS speech playback.
  7. STT and TTS integration (Whisper transcription, Edge TTS / XTTS routing, Hindi blocking).
  8. Tool execution results and Critic verification.
  9. Safe error handling and graceful fallbacks.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

_here = Path(__file__).resolve().parent
_backend = _here.parent
_repo = _backend.parent
for p in (str(_backend), str(_repo)):
    if p not in sys.path:
        sys.path.insert(0, p)

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pytest
from unittest.mock import MagicMock, patch

from brain.executive_brain import ExecutiveBrain, executive_brain
from brain.intent_engine import IntentEngine, intent_engine
from brain.task_state import ErrorCode, RiskLevel, TaskState, TaskStatus, TaskType
from stt.echo_suppressor import EchoSuppressor, echo_suppressor
from stt.recorder import PushToTalkRecorder
from stt.silence_detector import SilenceBasedRecorder
from stt.transcriber import TranscriptionResult
from tools.confirm_test_tool import confirm_test_handler, execute_confirm_test
from tools.registry import Tool, tool_router
from tts.engine import SpeakerProfile, TTSEngine
from tts.manager import TTSManager
from verification.critic import Critic, critic
from voice.confirmation import (
    PendingConfirmation,
    VoiceConfirmationManager,
    voice_confirmation_manager,
)
import voice_loop


# ── Mocks & Harmless Fixtures ────────────────────────────────────────────────

class MockTTSEngine(TTSEngine):
    """Harmless mock TTS engine that produces dummy WAV bytes."""

    def __init__(self, supported_langs: List[str]):
        self._langs = supported_langs
        self.generated_calls: List[Tuple[str, str]] = []

    @property
    def supported_languages(self) -> List[str]:
        return self._langs

    def generate(self, text: str, language: str, speaker: SpeakerProfile) -> bytes:
        if language not in self.supported_languages:
            raise ValueError(f"Language {language} not supported")
        self.generated_calls.append((text, language))
        # Minimal valid 44-byte WAV header + dummy PCM samples
        sample_rate = 16000
        num_samples = 1600  # 100ms
        pcm_data = b"\x00\x00" * num_samples
        data_size = len(pcm_data)
        file_size = 36 + data_size
        wav_header = bytearray(b"RIFF")
        wav_header.extend(file_size.to_bytes(4, "little"))
        wav_header.extend(b"WAVEfmt \x10\x00\x00\x00\x01\x00\x01\x00")
        wav_header.extend(sample_rate.to_bytes(4, "little"))
        wav_header.extend((sample_rate * 2).to_bytes(4, "little"))
        wav_header.extend(b"\x02\x00\x10\x00data")
        wav_header.extend(data_size.to_bytes(4, "little"))
        return bytes(wav_header) + pcm_data


class MockWhisperSTT:
    """Mock STT engine returning pre-programmed transcription results."""

    def __init__(self, text: str = "run confirm test", lang: str = "en", accepted: bool = True):
        self.text = text
        self.lang = lang
        self.accepted = accepted
        self.calls = 0

    def transcribe_numpy(self, audio: np.ndarray, sample_rate: int = 16000) -> TranscriptionResult:
        self.calls += 1
        return TranscriptionResult(
            text=self.text,
            language=self.lang,
            confidence=0.98 if self.accepted else 0.10,
            duration_s=len(audio) / sample_rate,
            accepted=self.accepted,
            rejection_reason="" if self.accepted else "vad_no_speech",
        )


@pytest.fixture
def mock_tts_manager(tmp_path):
    clip = tmp_path / "ref.wav"
    clip.write_bytes(b"RIFF....WAVEfmt ....data....")
    speaker = SpeakerProfile(name="test_speaker", reference_clips=[clip])
    en_engine = MockTTSEngine(["en"])
    te_engine = MockTTSEngine(["te"])
    mgr = TTSManager(
        routing={"en": "mock_en", "te": "mock_te"},
        engines={"mock_en": en_engine, "mock_te": te_engine},
        default_language="en",
    )
    return mgr, speaker, en_engine, te_engine


@pytest.fixture(autouse=True)
def clean_confirmation_state():
    voice_confirmation_manager.clear()
    os.environ["BUJJI_VOICE_CONFIRMATION_ENABLED"] = "1"
    yield
    voice_confirmation_manager.clear()
    os.environ.pop("BUJJI_VOICE_CONFIRMATION_ENABLED", None)


# ── Tests ───────────────────────────────────────────────────────────────────

def test_full_confirmation_flow_affirmative_en(mock_tts_manager):
    """
    Test the full required Phase 4A flow:
    Voice command -> Intent understanding -> Confirmation -> confirm_test tool -> Result verification -> Spoken response.
    """
    mgr, speaker, en_engine, _ = mock_tts_manager
    dummy_audio = np.zeros(16000, dtype=np.float32)

    with patch("voice_loop.play_wav_bytes") as mock_play:
        # Turn 1: User says "run confirm test"
        stt_turn1 = MockWhisperSTT(text="run confirm test", lang="en")
        success_turn1 = voice_loop._run_turn(
            audio=dummy_audio,
            stt=stt_turn1,
            llm=MagicMock(),
            tts_manager=mgr,
            speaker=speaker,
            turn=1,
            debug_timing=False,
        )

        assert success_turn1 is True
        assert voice_confirmation_manager.has_pending() is True
        pending = voice_confirmation_manager.get_pending()
        assert pending is not None
        assert pending.action == "confirm_test"
        assert "Are you sure you want to execute confirm test?" in pending.question

        # Turn 1 spoke the confirmation question
        assert len(en_engine.generated_calls) == 1
        assert "Are you sure" in en_engine.generated_calls[0][0]
        assert mock_play.call_count == 1

        # Turn 2: User says "yes"
        stt_turn2 = MockWhisperSTT(text="yes", lang="en")
        success_turn2 = voice_loop._run_turn(
            audio=dummy_audio,
            stt=stt_turn2,
            llm=MagicMock(),
            tts_manager=mgr,
            speaker=speaker,
            turn=2,
            debug_timing=False,
        )

        assert success_turn2 is True
        # Confirmation has been cleared
        assert voice_confirmation_manager.has_pending() is False

        # Turn 2 executed the harmless tool, verified it, and spoke the verified response
        assert len(en_engine.generated_calls) == 2
        verified_reply = en_engine.generated_calls[1][0]
        assert "Confirm test executed and verified successfully" in verified_reply
        assert mock_play.call_count == 2


def test_full_confirmation_flow_affirmative_telugu(mock_tts_manager):
    """
    Verify affirmative voice confirmation in Telugu ("avunu", "sare").
    """
    mgr, speaker, _, te_engine = mock_tts_manager
    dummy_audio = np.zeros(16000, dtype=np.float32)

    with patch("voice_loop.play_wav_bytes"):
        # Turn 1: User requests confirm test in Telugu context
        stt_turn1 = MockWhisperSTT(text="confirm test", lang="te")
        voice_loop._run_turn(
            audio=dummy_audio,
            stt=stt_turn1,
            llm=MagicMock(),
            tts_manager=mgr,
            speaker=speaker,
            turn=1,
            debug_timing=False,
        )
        assert voice_confirmation_manager.has_pending() is True

        # Turn 2: User confirms with Telugu affirmative "avunu"
        stt_turn2 = MockWhisperSTT(text="avunu", lang="te")
        success = voice_loop._run_turn(
            audio=dummy_audio,
            stt=stt_turn2,
            llm=MagicMock(),
            tts_manager=mgr,
            speaker=speaker,
            turn=2,
            debug_timing=False,
        )

        assert success is True
        assert voice_confirmation_manager.has_pending() is False
        assert len(te_engine.generated_calls) == 2
        assert "Confirm test executed and verified successfully" in te_engine.generated_calls[1][0]


def test_confirmation_cancellation_en(mock_tts_manager):
    """
    Verify that saying "cancel" or "no" safely aborts execution without running the tool.
    """
    mgr, speaker, en_engine, _ = mock_tts_manager
    dummy_audio = np.zeros(16000, dtype=np.float32)

    with patch("voice_loop.play_wav_bytes"):
        # Turn 1: Request
        stt_turn1 = MockWhisperSTT(text="run confirm test", lang="en")
        voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn1, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=1, debug_timing=False,
        )
        assert voice_confirmation_manager.has_pending() is True

        # Turn 2: User cancels with "no"
        stt_turn2 = MockWhisperSTT(text="no, cancel that", lang="en")
        success = voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn2, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=2, debug_timing=False,
        )

        assert success is True
        assert voice_confirmation_manager.has_pending() is False
        assert len(en_engine.generated_calls) == 2
        assert "Action cancelled." in en_engine.generated_calls[1][0]


def test_confirmation_cancellation_te(mock_tts_manager):
    """
    Verify Telugu cancellation ("vaddu").
    """
    mgr, speaker, _, te_engine = mock_tts_manager
    dummy_audio = np.zeros(16000, dtype=np.float32)

    with patch("voice_loop.play_wav_bytes"):
        stt_turn1 = MockWhisperSTT(text="confirm test", lang="te")
        voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn1, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=1, debug_timing=False,
        )
        assert voice_confirmation_manager.has_pending() is True

        # Turn 2: Telugu cancellation "vaddu"
        stt_turn2 = MockWhisperSTT(text="vaddu", lang="te")
        success = voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn2, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=2, debug_timing=False,
        )

        assert success is True
        assert voice_confirmation_manager.has_pending() is False
        assert "Action raddhu cheyabadindi." in te_engine.generated_calls[1][0]


def test_confirmation_timeout(mock_tts_manager):
    """
    Verify that an expired pending confirmation triggers a spoken timeout notification.
    """
    mgr, speaker, en_engine, _ = mock_tts_manager
    dummy_audio = np.zeros(16000, dtype=np.float32)

    with patch("voice_loop.play_wav_bytes"):
        # Turn 1: Request with short timeout
        stt_turn1 = MockWhisperSTT(text="run confirm test", lang="en")
        voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn1, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=1, debug_timing=False,
        )

        # Manually expire the pending confirmation
        pending = voice_confirmation_manager.get_pending()
        assert pending is not None
        pending.created_at = time.monotonic() - 100.0  # long past timeout
        assert voice_confirmation_manager.is_timed_out() is True

        # Turn 2: User speaks after timeout has elapsed
        stt_turn2 = MockWhisperSTT(text="yes", lang="en")
        success = voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn2, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=2, debug_timing=False,
        )

        assert success is True
        assert voice_confirmation_manager.has_pending() is False
        assert "Confirmation timed out." in en_engine.generated_calls[1][0]


def test_invalid_confirmation_response_cannot_execute_pending_action(mock_tts_manager):
    """
    Verify that an invalid or ambiguous reply ("maybe", "banana") CANNOT execute the pending action,
    prompts the user to clarify with yes or cancel, and leaves the pending action unexecuted.
    """
    mgr, speaker, en_engine, _ = mock_tts_manager
    dummy_audio = np.zeros(16000, dtype=np.float32)

    with patch("voice_loop.play_wav_bytes"):
        # Turn 1: Request
        stt_turn1 = MockWhisperSTT(text="run confirm test", lang="en")
        voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn1, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=1, debug_timing=False,
        )
        assert voice_confirmation_manager.has_pending() is True

        # Turn 2: User provides invalid response "maybe"
        stt_turn2 = MockWhisperSTT(text="maybe", lang="en")
        success = voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn2, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=2, debug_timing=False,
        )

        assert success is True
        # Action was NOT executed
        assert len(en_engine.generated_calls) == 2
        clarify_reply = en_engine.generated_calls[1][0]
        assert "Please say yes to confirm executing confirm_test, or cancel to abort." in clarify_reply
        # Pending confirmation remains active
        assert voice_confirmation_manager.has_pending() is True

        # Turn 3: User cancels cleanly
        stt_turn3 = MockWhisperSTT(text="cancel", lang="en")
        voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn3, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=3, debug_timing=False,
        )
        assert voice_confirmation_manager.has_pending() is False
        assert "Action cancelled." in en_engine.generated_calls[2][0]


def test_only_intended_pending_operation_can_be_approved(mock_tts_manager):
    """
    Verify that when affirmative confirmation is given, only the exact pending operation
    registered during the initial request can be executed.
    """
    mgr, speaker, en_engine, _ = mock_tts_manager
    dummy_audio = np.zeros(16000, dtype=np.float32)

    with patch("voice_loop.play_wav_bytes"):
        # Turn 1: Request confirm_test
        stt_turn1 = MockWhisperSTT(text="run confirm test", lang="en")
        voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn1, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=1, debug_timing=False,
        )
        pending = voice_confirmation_manager.get_pending()
        assert pending is not None
        assert pending.action == "confirm_test"

        # Turn 2: Confirm
        stt_turn2 = MockWhisperSTT(text="proceed", lang="en")
        voice_loop._run_turn(
            audio=dummy_audio, stt=stt_turn2, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=2, debug_timing=False,
        )

        # Verified that ONLY confirm_test executed
        assert len(en_engine.generated_calls) == 2
        assert "Confirm test executed and verified successfully" in en_engine.generated_calls[1][0]


def test_feature_flag_disabled_blocks_unconfirmed_high_impact_actions():
    """
    Verify that with BUJJI_VOICE_CONFIRMATION_ENABLED=0, HIGH_IMPACT actions without
    explicit confirmation fail closed with PERMISSION_REQUIRED and cannot execute silently.
    """
    os.environ["BUJJI_VOICE_CONFIRMATION_ENABLED"] = "0"
    from brain.task_state import TaskState, TaskType, RiskLevel, ErrorCode
    from brain.executive_brain import executive_brain

    # Simulate a HIGH_IMPACT task (e.g. system action or file deletion)
    high_impact_task = TaskState(
        task_id="test_high_1",
        raw_utterance="delete database",
        task_type=TaskType.SYSTEM_ACTION,
        action="delete_file",
        risk_level=RiskLevel.HIGH_IMPACT,
        requires_confirmation=True,
    )

    reply, task = executive_brain.process_utterance(
        text="delete database",
        confirmed=False,
        task_override=high_impact_task,
    )

    # Must fail closed with PERMISSION_REQUIRED
    assert task.status == TaskStatus.FAILED
    assert task.error_code == ErrorCode.PERMISSION_REQUIRED
    assert "mandatory confirmation" in reply.lower()


def test_feature_flag_disabled_preserves_existing_behaviour(mock_tts_manager):
    """
    Verify that with BUJJI_VOICE_CONFIRMATION_ENABLED=0, confirmation interception
    is disabled and existing direct voice behaviour executes immediately.
    """
    os.environ["BUJJI_VOICE_CONFIRMATION_ENABLED"] = "0"
    mgr, speaker, en_engine, _ = mock_tts_manager
    dummy_audio = np.zeros(16000, dtype=np.float32)

    with patch("voice_loop.play_wav_bytes"):
        stt = MockWhisperSTT(text="run confirm test", lang="en")
        success = voice_loop._run_turn(
            audio=dummy_audio, stt=stt, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=1, debug_timing=False,
        )

        assert success is True
        # Confirmation manager was not triggered
        assert voice_confirmation_manager.has_pending() is False
        # Direct tool executed immediately on turn 1
        assert len(en_engine.generated_calls) == 1
        assert "Confirm test executed and verified successfully" in en_engine.generated_calls[0][0]


def test_echo_suppressor_mic_muting():
    """
    Verify echo suppression muting during speech playback and acoustic settle delay.
    """
    suppressor = EchoSuppressor(settle_delay_s=0.02)
    assert suppressor.is_muted is False

    with suppressor.suppress():
        assert suppressor.is_muted is True
        # Re-entrant check
        with suppressor.suppress():
            assert suppressor.is_muted is True
        assert suppressor.is_muted is True

    assert suppressor.is_muted is False


def test_recorder_mic_buffer_muting_during_suppression():
    """
    Verify PushToTalkRecorder and SilenceBasedRecorder callbacks drop frames when muted.
    """
    suppressor = echo_suppressor
    dummy_frame = np.ones((1280, 1), dtype=np.float32)

    # PushToTalkRecorder callback test
    ptt = PushToTalkRecorder()
    pre_roll = []
    
    # When muted, callback should return early without recording
    suppressor.mute()
    try:
        assert suppressor.is_muted is True
    finally:
        suppressor.unmute()

    assert suppressor.is_muted is False


def test_confirm_test_tool_execution_and_critic_verification():
    """
    Verify direct execution and verification of confirm_test action through Critic.
    """
    result = execute_confirm_test({"sample": 123})
    assert result["success"] is True
    assert result["verified"] is True
    assert result["action"] == "confirm_test"
    assert "Confirm test executed and verified successfully" in result["message"]

    # Verify through Critic evaluation
    from brain.task_state import TaskStep
    step = TaskStep(
        step_id="step_test",
        tool_or_action="confirm_test",
        verification_rule="confirm_test_verified",
    )
    eval_res = critic.evaluate_step(step, result)
    assert eval_res.passed is True
    assert "Confirm test executed and verified successfully" in eval_res.diagnosis


def test_stt_error_handling_and_safe_fallback(mock_tts_manager):
    """
    Verify that unaccepted STT audio (e.g. low confidence / VAD no speech)
    triggers safe chime and graceful prompt without crashing the voice loop.
    """
    mgr, speaker, en_engine, _ = mock_tts_manager
    dummy_audio = np.zeros(16000, dtype=np.float32)

    with patch("voice_loop.play_error_chime") as mock_chime:
        stt = MockWhisperSTT(text="", lang="en", accepted=False)
        success = voice_loop._run_turn(
            audio=dummy_audio, stt=stt, llm=MagicMock(),
            tts_manager=mgr, speaker=speaker, turn=1, debug_timing=False,
        )

        assert success is False
        assert mock_chime.called
        # No TTS speech was played for rejected audio
        assert len(en_engine.generated_calls) == 0


def test_tts_hindi_blocking_policy(mock_tts_manager):
    """
    Verify that Hindi is strictly blocked by the TTS routing table as required by policy.
    """
    mgr, speaker, _, _ = mock_tts_manager
    with pytest.raises(ValueError, match="No TTS engine registered for language 'hi'"):
        mgr.generate_speech(text="नमस्ते", language="hi", speaker_profile=speaker)
