"""
tests/test_whatsapp_call_pipeline.py -- Comprehensive test suite for Bujji WhatsApp Calling Pipeline.

Covers:
  1. CallIntentParser: voice vs video, target extraction, channel stripping.
  2. ContactResolver: canonical name, alias ("Bujji (contact)"), relationships, and safety.
  3. ToolRouter priority: dedicated call tool runs before generic messaging.
  4. CallVerifier: structured lifecycle transitions (LAUNCHED -> CHAT_READY -> BUTTON_FOUND -> CALL_SCREEN -> RINGING | FAILED).
  5. HonestReporter: truthful output, never reports success on failure.
  6. Critic rule: 'call_initiated' strictly requires verified=True and success=True.
"""
from __future__ import annotations

import pytest
from calls.driver_interface import CallResult, CallVerifierState
from calls.honest_reporter import format_honest_call_report
from calls.intent_parser import clean_call_target, parse_call_intent
from calls.verifier import CallVerifier
from contacts.contact_resolver import contact_resolver
from tools import tool_router
from verification.critic import critic
from brain.task_state import TaskStep


class TestCallIntentParser:
    """Verifies precision of dedicated call intent parsing."""

    def test_voice_call_variations(self):
        cases = [
            ("Make a voice call to Bujji with WhatsApp", "voice", "Bujji"),
            ("Make an audio call to Kattapa on WhatsApp", "voice", "Kattapa"),
            ("Voice call to Annaya with WhatsApp", "voice", "Annaya"),
            ("Call Kattapa on WhatsApp", "voice", "Kattapa"),
            ("Call Bujji (contact) on WhatsApp", "voice", "Bujji (contact)"),
            ("Please make a call to my brother with WhatsApp", "voice", "brother"),
            ("Start a voice call with Dad on WhatsApp", "voice", "Dad"),
        ]
        for utterance, expected_type, expected_target in cases:
            intent = parse_call_intent(utterance)
            assert intent is not None, f"Failed to parse: {utterance}"
            assert intent["action"] == "call"
            assert intent["call_type"] == expected_type
            assert expected_target.lower() in intent["target"].lower()

    def test_video_call_variations(self):
        cases = [
            ("Make a video call to Bujji with WhatsApp", "video", "Bujji"),
            ("Video call to Kattapa on WhatsApp", "video", "Kattapa"),
            ("Start a video call with Annaya on WhatsApp", "video", "Annaya"),
            ("WhatsApp video call to Ananya", "video", "Ananya"),
        ]
        for utterance, expected_type, expected_target in cases:
            intent = parse_call_intent(utterance)
            assert intent is not None, f"Failed to parse: {utterance}"
            assert intent["action"] == "call"
            assert intent["call_type"] == expected_type
            assert expected_target.lower() in intent["target"].lower()

    def test_non_call_utterances_rejected(self):
        non_calls = [
            "Send a message to Annaya saying hello",
            "Tell my brother I will be late on WhatsApp",
            "Open ChatGPT and search for AI projects",
            "What is the weather today",
            "Set a timer for 10 minutes",
        ]
        for utterance in non_calls:
            intent = parse_call_intent(utterance)
            assert intent is None, f"Non-call falsely matched as call intent: {utterance}"


class TestContactResolverAliases:
    """Verifies contact resolution, alias support, and wake-word collision handling."""

    @pytest.fixture
    def resolver(self, tmp_path):
        from contacts.contact_resolver import ContactResolver
        from contacts.models import Contact

        res = ContactResolver(storage_path=tmp_path / "contacts.json")
        res.add_contact(Contact(
            canonical_name="Bujji",
            phone="+919876543210",
            aliases=["Bujji AI", "Assistant", "Self", "Bujji (contact)"],
            relationship="assistant",
        ))
        res.add_contact(Contact(
            canonical_name="Annaya",
            phone="+919876543211",
            aliases=["Anna", "Ravi", "Brother", "My brother"],
            relationship="brother",
        ))
        return res

    def test_bujji_contact_alias(self, resolver):
        res = resolver.resolve("Bujji (contact)")
        assert res.resolved is True
        assert res.contact.canonical_name == "Bujji"

    def test_canonical_contact_match(self, resolver):
        res = resolver.resolve("Annaya")
        assert res.resolved is True
        assert res.contact.canonical_name == "Annaya"

    def test_relationship_contact_match(self, resolver):
        res = resolver.resolve("my brother")
        assert res.resolved is True
        assert res.contact.canonical_name == "Annaya"

    def test_unknown_contact(self, resolver):
        res = resolver.resolve("non_existent_person_xyz_123")
        assert res.resolved is False


class TestToolRouterRoutingOrder:
    """Verifies that dedicated calling tool routes before generic messaging."""

    def test_call_routes_to_whatsapp_call(self):
        matched = tool_router.route("Make a voice call to Bujji with WhatsApp")
        assert matched is not None
        tool_name, _ = matched
        assert tool_name == "whatsapp_call"

    def test_video_call_routes_to_whatsapp_call(self):
        matched = tool_router.route("Make a video call to Kattapa with WhatsApp")
        assert matched is not None
        tool_name, _ = matched
        assert tool_name == "whatsapp_call"

    def test_message_routes_to_super_brain(self):
        matched = tool_router.route("Message Annaya hello on WhatsApp")
        assert matched is not None
        tool_name, _ = matched
        assert tool_name == "super_brain"


class TestHonestReporter:
    """Verifies that Bujji only reports verified success and provides specific failure reasons."""

    def test_verified_voice_success(self):
        res = CallResult(
            success=True,
            verified=True,
            state=CallVerifierState.RINGING,
            reason="Verified active call marker: 'Ringing'",
            elapsed_time=2.3,
            driver_name="DesktopUiaDriver",
            contact_name="Kattapa",
            call_type="voice",
        )
        spoken = format_honest_call_report(res)
        assert spoken == "Calling Kattapa on WhatsApp..."

    def test_verified_video_success(self):
        res = CallResult(
            success=True,
            verified=True,
            state=CallVerifierState.RINGING,
            reason="Verified active call marker: 'Calling'",
            elapsed_time=2.5,
            driver_name="DesktopUiaDriver",
            contact_name="Annaya",
            call_type="video",
        )
        spoken = format_honest_call_report(res)
        assert spoken == "Starting video call with Annaya on WhatsApp."

    def test_failure_whatsapp_closed(self):
        res = CallResult(
            success=False,
            verified=False,
            state=CallVerifierState.FAILED,
            reason="WhatsApp Desktop is not open or not installed on this computer.",
            elapsed_time=6.1,
            driver_name="DesktopUiaDriver",
            contact_name="Kattapa",
            call_type="voice",
        )
        spoken = format_honest_call_report(res)
        assert "Calling" not in spoken
        assert "closed or not installed" in spoken

    def test_failure_button_not_found(self):
        res = CallResult(
            success=False,
            verified=False,
            state=CallVerifierState.FAILED,
            reason="Could not find the voice call button in the chat header.",
            elapsed_time=4.2,
            driver_name="DesktopUiaDriver",
            contact_name="Kattapa",
            call_type="voice",
        )
        spoken = format_honest_call_report(res)
        assert "Calling" not in spoken
        assert "couldn't find the voice call button" in spoken


class TestCallVerifierStateMachine:
    """Verifies the state machine transitions and transition logging."""

    def test_state_transitions(self):
        v = CallVerifier(contact_name="Kattapa", call_type="voice")
        assert v.current_state == CallVerifierState.IDLE

        v.transition_to(CallVerifierState.LAUNCHED, "Protocol launched")
        assert v.current_state == CallVerifierState.LAUNCHED

        v.transition_to(CallVerifierState.CHAT_READY, "Header visible")
        assert v.current_state == CallVerifierState.CHAT_READY

        v.transition_to(CallVerifierState.BUTTON_FOUND, "Found call button")
        assert v.current_state == CallVerifierState.BUTTON_FOUND

        v.transition_to(CallVerifierState.RINGING, "Call marker verified")
        assert v.current_state == CallVerifierState.RINGING

        states_in_history = [s for s, _, _ in v.history]
        assert states_in_history == [
            CallVerifierState.IDLE,
            CallVerifierState.LAUNCHED,
            CallVerifierState.CHAT_READY,
            CallVerifierState.BUTTON_FOUND,
            CallVerifierState.RINGING,
        ]


class TestCriticCallVerificationRule:
    """Verifies that Critic rule 'call_initiated' requires verified=True and success=True."""

    def test_critic_passes_when_verified_and_success(self):
        step = TaskStep(
            step_id="call_step_1",
            description="WhatsApp call",
            verification_rule="call_initiated",
        )
        result = {"success": True, "verified": True, "message": "Call connected"}
        eval_res = critic.evaluate_step(step, result)
        assert eval_res.passed is True

    def test_critic_fails_when_action_dispatched_but_not_verified(self):
        step = TaskStep(
            step_id="call_step_1",
            description="WhatsApp call",
            verification_rule="call_initiated",
        )
        # Previously passed falsely because success=True, now MUST FAIL because verified=False!
        result = {"success": True, "verified": False, "message": "Dispatched hotkey"}
        eval_res = critic.evaluate_step(step, result)
        assert eval_res.passed is False

    def test_critic_fails_on_failure_result(self):
        step = TaskStep(
            step_id="call_step_1",
            description="WhatsApp call",
            verification_rule="call_initiated",
        )
        result = {"success": False, "verified": False, "message": "WhatsApp not open"}
        eval_res = critic.evaluate_step(step, result)
        assert eval_res.passed is False


class TestContactPhoneLearning:
    """Verifies Component 6: Phone Number Auto-Association & Learning."""

    def test_learn_new_contact_phone(self, tmp_path):
        from contacts.contact_resolver import ContactResolver
        res = ContactResolver(storage_path=tmp_path / "learn_contacts.json")
        ok = res.update_or_learn_phone("Priya", "+919848012345")
        assert ok is True
        c = res.resolve("Priya")
        assert c.resolved is True
        assert c.contact.phone == "+919848012345"

    def test_update_existing_contact_phone(self, tmp_path):
        from contacts.contact_resolver import ContactResolver
        from contacts.models import Contact
        res = ContactResolver(storage_path=tmp_path / "learn_contacts.json")
        res.add_contact(Contact(canonical_name="Bujji", phone="+919876543210", aliases=["Bujji AI"]))
        ok = res.update_or_learn_phone("Bujji", "7989943210")
        assert ok is True
        c = res.resolve("Bujji")
        assert c.resolved is True
        assert c.contact.phone == "+917989943210"

    def test_extract_and_learn_from_uia_card(self):
        from calls.desktop_uia_driver import DesktopUiaDriver
        driver = DesktopUiaDriver()
        learned = driver._maybe_learn_phone_from_element("TestContact", "TestContact\n+91 98480 54321")
        assert learned == "9848054321"
