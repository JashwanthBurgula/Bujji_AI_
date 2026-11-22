"""
backend/tests/test_phase4_superpower.py — Tests for Phase 4 Call Routing,
ChatGPT Expert Formulation & Auto-Submission, Mother Voice Instant Phrases,
and Jashwanth Identity Constraints.
"""
from __future__ import annotations

import sys
from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

_BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_BACKEND_DIR))

from brain.intent_engine import intent_engine
from brain.task_state import TaskType, TaskStatus
from brain.executive_brain import executive_brain
from computer.browser_agent import formulate_strong_chatgpt_prompt
from tts.phrase_bank import phrase_bank
from tts.hybrid_turn_manager import hybrid_turn_manager
from llm.prompts import build_system_prompt
from actions.models import ActionIntent, ActionType
from actions.action_router import ActionRouter


# =====================================================================
# 1. WhatsApp Call Intent Parsing & Safety Redirection
# =====================================================================

class TestWhatsAppCallRouting:
    def test_a_voice_called_to_bujji(self):
        task = intent_engine.parse("A voice called to Bujji with WhatsApp")
        assert task.task_type == TaskType.WHATSAPP_CALL
        assert task.action == "make_whatsapp_call"
        assert task.recipient == "Bujji"
        assert task.parameters.get("call_type") == "voice"
        assert task.message is None

    def test_make_a_call_to_bujji(self):
        task = intent_engine.parse("make a call to Bujji with whatsapp")
        assert task.task_type == TaskType.WHATSAPP_CALL
        assert task.action == "make_whatsapp_call"
        assert task.recipient == "Bujji"
        assert task.parameters.get("call_type") == "voice"

    def test_call_to_bujji_clean_recipient(self):
        task = intent_engine.parse("call to Bujji with whatsapp")
        assert task.task_type == TaskType.WHATSAPP_CALL
        assert task.recipient == "Bujji"

    def test_a_voice_call_to_kushal_mohan(self):
        task = intent_engine.parse("A voice call to Kushal Mohan with WhatsApp")
        assert task.task_type == TaskType.WHATSAPP_CALL
        assert task.recipient == "Kushal Mohan"
        assert task.parameters.get("call_type") == "voice"

    def test_whatsapp_video_call(self):
        task = intent_engine.parse("make a whatsapp video call to Amma")
        assert task.task_type == TaskType.WHATSAPP_CALL
        assert task.recipient == "Amma"
        assert task.parameters.get("call_type") == "video"

    def test_safety_guard_call_keyword_in_message_pattern(self):
        # Even if parsed by a message pattern, presence of call keyword must redirect to call!
        task = intent_engine.parse("send a voice call to Karthik with whatsapp")
        assert task.task_type == TaskType.WHATSAPP_CALL
        assert task.recipient == "Karthik"
        assert task.parameters.get("call_type") == "voice"
        assert task.message is None

    def test_regular_message_not_diverted(self):
        task = intent_engine.parse("Send a hello message to Kattapa with WhatsApp")
        assert task.task_type == TaskType.WHATSAPP_MESSAGE
        assert task.recipient == "Kattapa"
        assert "hello" in task.message.lower()


# =====================================================================
# 2. WhatsApp Call Execution & ActionRouter
# =====================================================================

class TestWhatsAppCallExecution:
    @patch("calls.planner.call_planner.execute_call")
    def test_make_whatsapp_call_known_contact(self, mock_exec):
        from calls.driver_interface import CallResult, CallVerifierState
        mock_exec.return_value = (
            "Calling Bujji on WhatsApp...",
            CallResult(
                success=True,
                verified=True,
                state=CallVerifierState.RINGING,
                reason="Verified active call marker: 'Ringing'",
                elapsed_time=2.1,
                driver_name="DesktopUiaDriver",
                contact_name="Bujji",
                call_type="voice",
            )
        )
        from computer.application_agent import application_agent
        res = application_agent.make_whatsapp_call("Bujji", call_type="voice")
        assert res["success"] is True
        assert res["verified"] is True
        assert res["contact"] == "Bujji"
        mock_exec.assert_called_once()

    @patch("calls.planner.call_planner.execute_call")
    def test_make_whatsapp_call_unknown_contact_search(self, mock_exec):
        from calls.driver_interface import CallResult, CallVerifierState
        mock_exec.return_value = (
            "Starting video call with UnknownPerson on WhatsApp.",
            CallResult(
                success=True,
                verified=True,
                state=CallVerifierState.RINGING,
                reason="Verified active call marker: 'Calling'",
                elapsed_time=2.3,
                driver_name="DesktopUiaDriver",
                contact_name="UnknownPerson",
                call_type="video",
            )
        )
        from computer.application_agent import application_agent
        res = application_agent.make_whatsapp_call("UnknownPerson", call_type="video")
        assert res["success"] is True
        assert res["verified"] is True
        assert res["contact"] == "UnknownPerson"
        mock_exec.assert_called_once()

    @patch("computer.application_agent.application_agent.make_whatsapp_call")
    def test_action_router_make_call(self, mock_call):
        mock_call.return_value = {"success": True, "status": "calling", "message": "Calling Amma on WhatsApp."}
        intent = ActionIntent(intent=ActionType.MAKE_CALL, target="Amma", extra={"recipient": "Amma", "call_type": "voice"})
        result = ActionRouter(MagicMock()).route(intent)
        assert result.success is True
        assert "Calling Amma" in result.message


# =====================================================================
# 3. ChatGPT Prompt Formulation & Nudge Submission
# =====================================================================

class TestChatGPTPromptFormulation:
    def test_formulate_topic_into_strong_prompt(self):
        prompt = formulate_strong_chatgpt_prompt("machine learning projects")
        assert "Act as an expert" in prompt
        assert "machine learning projects" in prompt
        assert "practical" in prompt.lower()

    def test_formulate_write_a_prompt_command(self):
        prompt = formulate_strong_chatgpt_prompt("write a prompt on reinforcement learning")
        assert "Act as an expert" in prompt
        assert "reinforcement learning" in prompt

    def test_preserve_explicit_instruction(self):
        explicit = "Explain Q-learning with an example"
        prompt = formulate_strong_chatgpt_prompt(explicit)
        assert prompt == explicit

    @patch("computer.windows_agent.windows_agent")
    def test_nudge_chatgpt_submit_dispatches(self, mock_win):
        from computer.browser_agent import _nudge_chatgpt_submit
        mock_win.focus_window.return_value = True
        # Call with 0 delay for instant testing
        _nudge_chatgpt_submit(delays=(0.01,))
        import time
        time.sleep(0.5)
        mock_win.press_key.assert_called_with("enter")
        mock_win.hotkey.assert_called_with("ctrl", "enter")


# =====================================================================
# 4. Mother Voice Phrase Bank & Identity Constraints
# =====================================================================

class TestMotherVoiceAndIdentity:
    def test_greeting_bujji_triggers_maternal_contextual_response(self):
        # Calling "Bujji" triggers instant greeting from phrase bank
        res = hybrid_turn_manager.get_contextual_response("Bujji", language="en")
        assert res is not None
        reply_text, wav_bytes = res
        assert "Hello" in reply_text or "నమస్కారం" in reply_text
        assert wav_bytes.startswith(b"RIFF")

    def test_tts_manager_instant_done_confirmation(self):
        from voice_loop import build_tts_manager
        manager, speaker = build_tts_manager()
        wav = manager.generate_speech("Done.", language="en", speaker_profile=speaker)
        assert wav is not None
        assert wav.startswith(b"RIFF")
        assert len(wav) > 1000

    def test_jashwanth_identity_enforced_in_system_prompt(self):
        prompt = build_system_prompt("Jashwanth")
        assert "Jashwanth" in prompt
        assert "NEVER spell or address the user as 'Jaswant'" in prompt

    def test_tts_sanitizes_jaswant_to_jashwanth(self):
        from tts.manager import TTSManager
        from tts.engine import TTSEngine, SpeakerProfile

        class MockEngine(TTSEngine):
            @property
            def supported_languages(self):
                return ["en"]
            def generate(self, text, language, speaker_profile):
                # Ensure text passed to engine has 'Jashwanth'
                assert "Jaswant" not in text
                assert "Jashwanth" in text
                return b"RIFFmockwavdata"

        mgr = TTSManager(routing={"en": "mock"}, engines={"mock": MockEngine()})
        speaker = SpeakerProfile(name="default", reference_clips=[])
        out = mgr.generate_speech("Hello Jaswant, how can I help you?", language="en", speaker_profile=speaker)
        assert out.startswith(b"RIFF")
