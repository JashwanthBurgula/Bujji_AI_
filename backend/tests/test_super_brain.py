"""
tests/test_super_brain.py -- Test cases for Bujji Super Brain (Tests 1 through 8).

Verifies:
- Test 1: Open Application ("Bujji, open Notepad")
- Test 2: Open ChatGPT ("Bujji, open ChatGPT")
- Test 3: Type prompt into ChatGPT ("Bujji, open ChatGPT and type 'Explain Q-learning with an example'")
- Test 4: WhatsApp message ("Bujji, message 'Hello Annaya' to Annaya on WhatsApp")
- Test 5: Alias ("Bujji, tell my brother Hello")
- Test 6: Ambiguous contact ("Message Rahul hello")
- Test 7: Compound task ("Open ChatGPT and ask it to explain my project, then open VS Code and open my project")
- Test 8: Failed action & recovery (simulate browser error, verify graceful error handling without crash)
"""
from __future__ import annotations
import os, pathlib, sys
from unittest.mock import MagicMock, patch
import pytest

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa: F401

from brain.executive_brain import ExecutiveBrain
from brain.intent_engine import IntentEngine
from brain.task_state import ErrorCode, TaskState, TaskStatus, TaskType
from contacts.contact_resolver import ContactResolver
from contacts.models import Contact


@pytest.fixture
def test_brain(tmp_path):
    # Setup isolated contacts
    contacts_file = tmp_path / "contacts.json"
    resolver = ContactResolver(storage_path=contacts_file)
    resolver.add_contact(Contact(
        canonical_name="Ravi",
        phone="+919876543210",
        aliases=["Annaya", "Anna", "Brother", "My brother"],
        relationship="brother",
    ))
    resolver.add_contact(Contact(
        canonical_name="Rahul Sharma",
        phone="+911111111111",
        aliases=[],
    ))
    resolver.add_contact(Contact(
        canonical_name="Rahul Verma",
        phone="+912222222222",
        aliases=[],
    ))

    brain = ExecutiveBrain(contacts=resolver)
    return brain


# ── Test 1: Open application ──────────────────────────────────────────────────
def test_1_open_application(test_brain):
    with patch("actions.app_launcher.launch_app") as mock_launch:
        from actions.models import ActionResult, ActionType
        mock_launch.return_value = ActionResult(success=True, action=ActionType.OPEN_APP, message="Opened Notepad.")

        reply, task = test_brain.process_utterance("Bujji, open Notepad")

        assert task.task_type == TaskType.APP_LAUNCH
        assert task.target == "Notepad"
        assert task.status == TaskStatus.COMPLETED
        assert reply == "Done."
        mock_launch.assert_called_once()


# ── Test 2: Open ChatGPT ──────────────────────────────────────────────────────
def test_2_open_chatgpt(test_brain):
    with patch.object(test_brain.computer_agent.browser, "navigate", return_value=True) as mock_nav:
        reply, task = test_brain.process_utterance("Bujji, open ChatGPT")

        assert task.task_type == TaskType.BROWSER_WORKFLOW
        assert "chatgpt.com" in task.target
        assert task.status == TaskStatus.COMPLETED
        assert reply == "Done."
        mock_nav.assert_called_once_with("https://chatgpt.com")


# ── Test 3: Type prompt into ChatGPT ──────────────────────────────────────────
def test_3_type_prompt_into_chatgpt(test_brain):
    with patch.object(test_brain.computer_agent.browser, "open_chatgpt", return_value=True) as mock_open, \
         patch.object(test_brain.computer_agent.browser, "type_chatgpt_prompt", return_value=True) as mock_type, \
         patch.object(test_brain.computer_agent.browser, "verify_chatgpt_response", return_value=True) as mock_verify:

        prompt = "Explain Q-learning with an example"
        cmd = f"Bujji, open ChatGPT and type '{prompt}'"
        reply, task = test_brain.process_utterance(cmd)

        assert task.task_type == TaskType.CHATGPT_AUTOMATION
        assert task.parameters["prompt"] == prompt
        assert task.status == TaskStatus.COMPLETED
        assert reply == "Done."
        mock_open.assert_called_once()
        mock_type.assert_called_once_with(prompt=prompt, submit=True)
        mock_verify.assert_called_once()


# ── Test 4: WhatsApp message to Annaya ────────────────────────────────────────
def test_4_whatsapp_message(test_brain):
    with patch.object(test_brain.computer_agent.app, "send_whatsapp_message") as mock_wa:
        mock_wa.return_value = {
            "success": True,
            "status": "sent",
            "contact": "Ravi",
            "phone": "919876543210",
            "verified": True,
            "message": "Message sent to Ravi.",
        }

        cmd = "Bujji, message 'Hello Annaya' to Annaya on WhatsApp"
        reply, task = test_brain.process_utterance(cmd)

        assert task.task_type == TaskType.WHATSAPP_MESSAGE
        assert task.recipient == "Annaya"
        assert task.message == "Hello Annaya"
        assert task.resolved_contact["canonical_name"] == "Ravi"
        assert task.status == TaskStatus.COMPLETED
        assert reply == "Done."
        mock_wa.assert_called_once()


# ── Test 5: Alias "tell my brother Hello" ──────────────────────────────────────
def test_5_alias_my_brother(test_brain):
    with patch.object(test_brain.computer_agent.app, "send_whatsapp_message") as mock_wa:
        mock_wa.return_value = {
            "success": True,
            "status": "sent",
            "contact": "Ravi",
            "verified": True,
            "message": "Message sent to Ravi.",
        }

        cmd = "Bujji, tell my brother Hello"
        reply, task = test_brain.process_utterance(cmd)

        assert task.task_type == TaskType.WHATSAPP_MESSAGE
        assert task.recipient == "my brother"
        assert task.resolved_contact["canonical_name"] == "Ravi"
        assert task.status == TaskStatus.COMPLETED
        assert reply == "Done."


# ── Test 6: Ambiguous contact "Message Rahul hello" ───────────────────────────
def test_6_ambiguous_contact(test_brain):
    cmd = "Message Rahul hello on WhatsApp"
    reply, task = test_brain.process_utterance(cmd)

    assert task.status == TaskStatus.WAITING_DISAMBIGUATION
    assert task.error_code == ErrorCode.AMBIGUOUS_CONTACT
    assert "multiple contacts" in reply.lower()
    assert "which one" in reply.lower()


# ── Test 7: Compound task ─────────────────────────────────────────────────────
def test_7_compound_task(test_brain):
    with patch.object(test_brain.computer_agent.browser, "open_chatgpt", return_value=True), \
         patch.object(test_brain.computer_agent.browser, "type_chatgpt_prompt", return_value=True), \
         patch.object(test_brain.computer_agent.browser, "verify_chatgpt_response", return_value=True), \
         patch("actions.app_launcher.launch_app") as mock_launch:

        from actions.models import ActionResult, ActionType
        mock_launch.return_value = ActionResult(success=True, action=ActionType.OPEN_APP, message="Opened VS Code.")

        cmd = "Open ChatGPT and ask it to explain my project, then open VS Code"
        reply, task = test_brain.process_utterance(cmd)

        assert task.task_type == TaskType.COMPOUND_PLAN
        assert len(task.steps) >= 2
        assert task.status == TaskStatus.COMPLETED
        assert reply == "Done."


# ── Test 8: Failed action & recovery without crash ────────────────────────────
def test_8_failed_action_recovery(test_brain):
    with patch.object(test_brain.computer_agent.browser, "open_chatgpt", side_effect=Exception("Browser connection refused")):
        cmd = "Open ChatGPT and ask it to explain Q-learning"
        # Should catch gracefully and not crash the process
        reply, task = test_brain.process_utterance(cmd)

        assert task.status == TaskStatus.FAILED
        assert task.error_code in (ErrorCode.ACTION_FAILED, ErrorCode.NONE)
        assert isinstance(reply, str)
        assert len(reply) > 0




# ── Test 9: Universal WhatsApp Contact Search (e.g. Kattapa / Kushal Mohan) ──
def test_9_whatsapp_universal_contact(test_brain):
    with patch.object(test_brain.computer_agent.app, "send_whatsapp_message") as mock_wa:
        mock_wa.return_value = {
            "success": True,
            "status": "sent",
            "contact": "Kattapa",
            "phone": "Kattapa",
            "verified": True,
            "message": "Message sent to Kattapa.",
        }
        cmd = "Send Hello Message to Kattapa with WhatsApp"
        reply, task = test_brain.process_utterance(cmd)

        assert task.task_type == TaskType.WHATSAPP_MESSAGE
        assert task.recipient == "Kattapa"
        assert task.status == TaskStatus.COMPLETED
        assert reply == "Done."
        mock_wa.assert_called_once_with(recipient_query="Kattapa", message="Hello")


# ── Test 10: WhatsApp Direct Phone Number ────────────────────────────────────
def test_10_whatsapp_direct_phone_number(test_brain):
    with patch.object(test_brain.computer_agent.app, "send_whatsapp_message") as mock_wa:
        mock_wa.return_value = {
            "success": True,
            "status": "sent",
            "contact": "919849711207",
            "phone": "919849711207",
            "verified": True,
            "message": "Message sent to 919849711207.",
        }
        cmd = "Send a hello message to the number 98497-11207 with WhatsApp"
        reply, task = test_brain.process_utterance(cmd)

        assert task.task_type == TaskType.WHATSAPP_MESSAGE
        assert "98497" in task.recipient
        assert task.status == TaskStatus.COMPLETED
        assert reply == "Done."
        mock_wa.assert_called_once()


# ── Test 11: WhatsApp Voice Call ──────────────────────────────────────────────
def test_11_whatsapp_voice_call(test_brain):
    with patch.object(test_brain.computer_agent.app, "make_whatsapp_call") as mock_call:
        mock_call.return_value = {
            "success": True,
            "status": "calling",
            "contact": "Bujji",
            "call_type": "voice",
            "verified": True,
            "message": "Calling Bujji on WhatsApp.",
        }
        cmd = "Make a voice call to Bujji with WhatsApp"
        reply, task = test_brain.process_utterance(cmd)

        assert task.task_type == TaskType.WHATSAPP_CALL
        assert task.recipient == "Bujji"
        assert task.parameters["call_type"] == "voice"
        assert task.status == TaskStatus.COMPLETED
        assert "Calling Bujji" in reply
        mock_call.assert_called_once_with(recipient_query="Bujji", call_type="voice")


# ── Test 12: WhatsApp Video Call ──────────────────────────────────────────────
def test_12_whatsapp_video_call(test_brain):
    with patch.object(test_brain.computer_agent.app, "make_whatsapp_call") as mock_call:
        mock_call.return_value = {
            "success": True,
            "status": "calling",
            "contact": "Ravi",
            "call_type": "video",
            "verified": True,
            "message": "Calling Ravi on WhatsApp.",
        }
        cmd = "Make a video call to Annaya with WhatsApp"
        reply, task = test_brain.process_utterance(cmd)

        assert task.task_type == TaskType.WHATSAPP_CALL
        assert task.parameters["call_type"] == "video"
        assert task.status == TaskStatus.COMPLETED
        assert "Calling Ravi" in reply
        mock_call.assert_called_once()



# ── Test 13: Spotify Play Music Autoplay ─────────────────────────────────────
def test_13_spotify_music_playback(test_brain):
    with patch("actions.music_player.play_music") as mock_play:
        from actions.models import ActionResult, ActionType
        mock_play.return_value = ActionResult(
            success=True,
            action=ActionType.PLAY_TRACK,
            target="DC Album",
            message="Playing DC Album on Spotify.",
        )
        cmd = "Play DC Album on Spotify"
        reply, task = test_brain.process_utterance(cmd)

        assert task.task_type == TaskType.MEDIA_CONTROL
        assert task.target == "DC Album"
        assert task.parameters["app"].lower() == "spotify"
        assert task.status == TaskStatus.COMPLETED
        assert reply == "Playing DC Album on Spotify."
        mock_play.assert_called_once()



# ── Test 14: User Reported ChatGPT & WhatsApp Regressions (Turns 5-9) ────────
def test_14_user_reported_chatgpt_and_whatsapp_regressions(test_brain):
    with patch.object(test_brain.computer_agent.browser, "open_chatgpt", return_value=True),          patch.object(test_brain.computer_agent.browser, "type_chatgpt_prompt", return_value=True),          patch.object(test_brain.computer_agent.browser, "verify_chatgpt_response", return_value=True),          patch.object(test_brain.computer_agent.app, "send_whatsapp_message") as mock_wa,          patch.object(test_brain.computer_agent.app, "make_whatsapp_call") as mock_call:

        mock_wa.return_value = {"success": True, "status": "sent", "contact": "Kattapa", "verified": True, "message": "Done."}
        mock_call.return_value = {"success": True, "status": "calling", "contact": "Bujji", "verified": True, "message": "Calling Bujji on WhatsApp."}

        # Turn 5: "Bujji Open ChatGPT Search for Machine Learning Projects"
        r5, t5 = test_brain.process_utterance("Bujji Open ChatGPT Search for Machine Learning Projects")
        assert t5.task_type == TaskType.CHATGPT_AUTOMATION
        assert "Machine Learning Projects" in t5.parameters["prompt"]
        assert t5.status == TaskStatus.COMPLETED

        # Turn 6: "Write a prompt on machine learning projects in charge gpt"
        r6, t6 = test_brain.process_utterance("Write a prompt on machine learning projects in charge gpt")
        assert t6.task_type == TaskType.CHATGPT_AUTOMATION
        assert "machine learning projects" in t6.parameters["prompt"].lower()
        assert t6.status == TaskStatus.COMPLETED

        # Turn 7: "Write a prompt and search on Machine Learning Projects in chat gpt"
        r7, t7 = test_brain.process_utterance("Write a prompt and search on Machine Learning Projects in chat gpt")
        assert t7.task_type == TaskType.CHATGPT_AUTOMATION
        assert "Machine Learning Projects" in t7.parameters["prompt"]
        assert t7.status == TaskStatus.COMPLETED

        # Turn 8: "Bujji make up, voice call to bujji with WhatsApp"
        r8, t8 = test_brain.process_utterance("Bujji make up, voice call to bujji with WhatsApp")
        assert t8.task_type == TaskType.WHATSAPP_CALL
        assert t8.recipient.lower() == "bujji"
        assert t8.parameters["call_type"] == "voice"
        assert t8.status == TaskStatus.COMPLETED

        # Turn 9: "Hello Message to Kattapa with WhatsApp"
        r9, t9 = test_brain.process_utterance("Hello Message to Kattapa with WhatsApp")
        assert t9.task_type == TaskType.WHATSAPP_MESSAGE
        assert t9.recipient == "Kattapa"
        assert t9.message == "Hello"
        assert t9.status == TaskStatus.COMPLETED


if __name__ == "__main__":
    import pytest
    import sys
    sys.exit(pytest.main([__file__, "-v"]))

