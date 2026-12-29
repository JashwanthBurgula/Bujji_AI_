"""
tests/test_superpower_fixes.py -- Regression & unit tests for Bujji accuracy,
WhatsApp messaging/calling, routing priority, and smart fallback fixes.
"""
from __future__ import annotations

import pathlib
import sys
from unittest.mock import MagicMock, patch

import pytest

_BACKEND = pathlib.Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))
import env_setup  # noqa: F401

from actions.models import ActionType
from brain.intent_engine import intent_engine
from brain.smart_fallback import (
    _dispatch_action_payload,
    _parse_json_payload,
    looks_like_action_request,
)
from brain.task_state import TaskType
from calls.intent_parser import parse_call_intent
from intent.parser import parse_intent
from tools import tool_router


class TestRoutingAccuracyFixes:
    def test_cpu_status_routes_to_fast_system_info_not_planner(self):
        for utter in (
            "Bujji, check CPU",
            "Bujji, tell me which apps or processes are using my CPU",
            "what is my RAM usage",
            "how much disk space is free",
        ):
            res = tool_router.route(utter)
            assert res is not None, f"Expected tool match for {utter!r}"
            tool_name, output = res
            assert tool_name == "system_info", f"{utter!r} hijacked by {tool_name}: {output}"
            assert any(k in output.lower() for k in ("cpu", "ram", "disk")), output

    def test_conversational_then_not_hijacked_by_super_brain(self):
        for utter in (
            "explain what happens then during rain",
            "how does photosynthesis work and then release oxygen",
            "what is a message queue",
        ):
            res = tool_router.route(utter)
            assert res is None, f"Conversational query {utter!r} hijacked by {res}"

    def test_vocative_stripping_preserves_call_bujji(self):
        from tools.registry import ToolRouter
        assert ToolRouter._strip_leading_vocative("Bujji, open Chrome") == "open Chrome"
        assert ToolRouter._strip_leading_vocative("Bujji open YouTube") == "open YouTube"
        assert ToolRouter._strip_leading_vocative("call Bujji") == "call Bujji"
        assert ToolRouter._strip_leading_vocative("message Bujji hello") == "message Bujji hello"

    def test_close_app_and_youtube_search_intent_parsing(self):
        i_close = parse_intent("Bujji, close Chrome")
        assert i_close.intent == ActionType.CLOSE_APP
        assert i_close.target.lower() == "chrome"

        i_yt = parse_intent("search youtube for DSP Telugu songs")
        assert i_yt.intent == ActionType.SEARCH_YOUTUBE
        assert i_yt.target == "DSP Telugu songs"


class TestWhatsAppParsingAndExecutionFixes:
    def test_open_whatsapp_and_send_message_not_misread_as_recipient(self):
        task = intent_engine.parse("Bujji, open WhatsApp and send Hello Message to bujji")
        assert task.task_type == TaskType.WHATSAPP_MESSAGE
        assert task.recipient.lower() == "bujji"
        assert task.message == "Hello"

    def test_text_recipient_phrasing(self):
        task = intent_engine.parse("text Karthik I will reach in 10 minutes")
        assert task.task_type == TaskType.WHATSAPP_MESSAGE
        assert task.recipient == "Karthik"
        assert "10 minutes" in task.message

    def test_open_whatsapp_and_call_parsing(self):
        parsed = parse_call_intent("Bujji, open WhatsApp and call Amma please")
        assert parsed is not None
        assert parsed["call_type"] == "voice"
        assert parsed["target"] == "Amma"

        task = intent_engine.parse("open WhatsApp and video call Dad")
        assert task.task_type == TaskType.WHATSAPP_CALL
        assert task.recipient == "Dad"
        assert task.parameters.get("call_type") == "video"

    def test_dummy_phone_ignored_and_honest_failure_when_window_missing(self):
        from computer.application_agent import ApplicationAgent
        from contacts.contact_resolver import ResolutionResult
        from contacts.models import Contact

        agent = ApplicationAgent()
        fake_contact = Contact(canonical_name="Amma", phone="+919876543210", aliases=["Amma"])
        fake_res = ResolutionResult(resolved=True, contact=fake_contact, status="ok")

        with (
            patch("computer.application_agent.contact_resolver.resolve", return_value=fake_res),
            patch("computer.application_agent.launch_app") as mock_launch,
            patch.object(agent, "_ensure_whatsapp_foreground", return_value=None),
        ):
            res = agent.send_whatsapp_message("Amma", "Hello")

        # Must NOT launch whatsapp://send?phone=919876543210 (dummy number!)
        for call_args in mock_launch.call_args_list:
            assert "9876543210" not in str(call_args)
        assert res["success"] is False
        assert res["verified"] is False

    def test_real_phone_uses_single_paste_without_text_query_duplicate(self):
        from computer.application_agent import ApplicationAgent
        from contacts.contact_resolver import ResolutionResult
        from contacts.models import Contact

        agent = ApplicationAgent()
        real_contact = Contact(canonical_name="RealFriend", phone="+919900112233", aliases=[])
        real_res = ResolutionResult(resolved=True, contact=real_contact, status="ok")

        class _FakeComposer:
            def Click(self):
                return None

        class _VerifiedPhoneDriver:
            def _find_whatsapp_window(self):
                return object()

            def _dismiss_any_modal_dialogs(self, win):
                return None

            def verify_chat_header(self, verifier, win, contact_name, timeout=2.0):
                return contact_name == "RealFriend", "ok"

            def find_message_composer(self, win):
                return _FakeComposer()

            def is_search_box_focused(self):
                return False

        with (
            patch("computer.application_agent.contact_resolver.resolve", return_value=real_res),
            patch("computer.application_agent.launch_app") as mock_launch,
            patch("computer.application_agent.windows_agent.find_window", return_value={"hwnd": 123}),
            patch("computer.application_agent.windows_agent.focus_window"),
            patch("calls.desktop_uia_driver.DesktopUiaDriver", return_value=_VerifiedPhoneDriver()),
            patch("computer.application_agent.windows_agent.hotkey") as mock_hotkey,
            patch("computer.application_agent.windows_agent.press_key") as mock_press,
            patch("computer.application_agent.time.sleep"),
        ):
            res = agent.send_whatsapp_message("RealFriend", "Reached safely")

        # URI must NOT include &text= because clipboard Ctrl+V handles message body once
        launched_uri = mock_launch.call_args[0][0]
        assert launched_uri == "whatsapp://send?phone=919900112233"
        assert "text=" not in launched_uri
        mock_hotkey.assert_any_call("ctrl", "v")
        mock_press.assert_any_call("enter")
        assert res["success"] is True
        assert res["verified"] is True

    @pytest.mark.parametrize("utterance", [
        "tell me a joke",
        "Bujji, tell me about Python",
        "tell us the time",
        "tell a story",
        "tell the truth",
        "tell why the sky is blue",
    ])
    def test_conversational_tell_does_not_route_to_whatsapp(self, utterance):
        from brain.intent_engine import IntentEngine
        from brain.task_state import TaskType

        task = IntentEngine().parse(utterance)
        assert task.task_type != TaskType.WHATSAPP_MESSAGE

    def test_tell_recipient_still_routes_to_whatsapp(self):
        from brain.intent_engine import IntentEngine
        from brain.task_state import TaskType

        engine = IntentEngine()
        t1 = engine.parse("tell Ravi hi on WhatsApp")
        assert t1.task_type == TaskType.WHATSAPP_MESSAGE
        assert t1.recipient == "Ravi"

        t2 = engine.parse("Bujji, tell my brother Hello")
        assert t2.task_type == TaskType.WHATSAPP_MESSAGE
        assert t2.recipient == "my brother"


class TestSmartActionFallback:
    def test_qa_does_not_trigger_extra_action_planner(self):
        assert looks_like_action_request("What is the capital of France?") is False
        assert looks_like_action_request("Explain how black holes form") is False
        assert looks_like_action_request("Close Google Chrome right now") is True
        assert looks_like_action_request("Send hello to Ravi") is True
        assert looks_like_action_request("Maa friend ki call cheyyi") is True

    def test_json_parser_and_direct_reply_dispatch(self):
        raw = '```json\n{"action": "reply", "text": "Sure Sir, happy to help."}\n```'
        parsed = _parse_json_payload(raw)
        assert parsed == {"action": "reply", "text": "Sure Sir, happy to help."}
        out = _dispatch_action_payload(parsed, "thanks")
        assert out == ("smart_reply", "Sure Sir, happy to help.")

    def test_try_smart_action_fallback_dispatches_mocked_gemini_json(self, monkeypatch):
        import json
        from types import SimpleNamespace
        from brain.smart_fallback import try_smart_action_fallback

        calls = []

        class _FakeModels:
            def __init__(self, payload):
                self.payload = payload

            def generate_content(self, model=None, contents=None, config=None):
                calls.append({"model": model, "contents": contents, "config": config})
                return SimpleNamespace(text=json.dumps(self.payload))

        def _make_llm(payload):
            return SimpleNamespace(
                model="gemini-2.5-flash",
                _client=SimpleNamespace(models=_FakeModels(payload)),
            )

        # 1) WhatsApp message via smart fallback
        from computer.application_agent import application_agent
        import actions.app_launcher as app_launcher_mod
        import actions.browser_launcher as browser_launcher_mod

        wa_msg_calls = []
        monkeypatch.setattr(
            application_agent,
            "send_whatsapp_message",
            lambda r, m: wa_msg_calls.append((r, m)) or {"success": True, "message": f"Sent to {r}: {m}"},
        )
        res = try_smart_action_fallback(
            "Maa Amma ki I reached safely ani WhatsApp message pampu",
            _make_llm({"action": "send_whatsapp_message", "recipient": "Amma", "message": "I reached safely"}),
            language="te",
        )
        assert res == ("super_brain", "Sent to Amma: I reached safely")
        assert wa_msg_calls == [("Amma", "I reached safely")]
        assert calls[-1]["config"].response_mime_type == "application/json"
        assert calls[-1]["config"].thinking_config.thinking_budget == 0

        # 2) WhatsApp call via smart fallback
        wa_call_calls = []
        monkeypatch.setattr(
            application_agent,
            "make_whatsapp_call",
            lambda r, call_type="voice": wa_call_calls.append((r, call_type))
            or {"success": True, "message": f"Calling {r} ({call_type})"},
        )
        res = try_smart_action_fallback(
            "Please start a WhatsApp video call to Amma",
            _make_llm({"action": "make_whatsapp_call", "recipient": "Amma", "call_type": "video"}),
        )
        assert res == ("whatsapp_call", "Calling Amma (video)")
        assert wa_call_calls == [("Amma", "video")]

        # 3) Close app via smart fallback
        from actions.models import ActionResult
        closed = []
        monkeypatch.setattr(
            app_launcher_mod,
            "close_app",
            lambda target: closed.append(target) or ActionResult(success=True, action="CLOSE_APP", message=f"Closed {target}."),
        )
        res = try_smart_action_fallback(
            "Shut down the browser window now",
            _make_llm({"action": "close_app", "target": "chrome"}),
        )
        assert res == ("smart_action", "Closed chrome.")
        assert closed == ["chrome"]

        # 4) Search YouTube via smart fallback
        yt_queries = []
        monkeypatch.setattr(
            browser_launcher_mod,
            "search_youtube",
            lambda q: yt_queries.append(q) or ActionResult(success=True, action="SEARCH_YOUTUBE", message=f"Searching YouTube for {q}."),
        )
        res = try_smart_action_fallback(
            "Search YouTube for Telugu lo-fi beats",
            _make_llm({"action": "search_youtube", "query": "Telugu lo-fi beats"}),
        )
        assert res == ("smart_action", "Searching YouTube for Telugu lo-fi beats.")
        assert yt_queries == ["Telugu lo-fi beats"]


class TestLiveBugPrecisionFixes:
    def test_asr_phonetic_buzzy_canonicalization_and_whatsapp_message_parse(self):
        from brain.wake_normalizer import canonicalize_asr_text, strip_wake_vocative

        norm = canonicalize_asr_text("Buzzy send hello message to buzzy with whatsapp")
        assert norm == "Bujji send hello message to Bujji with WhatsApp"
        assert strip_wake_vocative(norm) == "send hello message to Bujji with WhatsApp"
        # Must NOT corrupt normal phrases
        assert canonicalize_asr_text("what's a good movie?") == "what's a good movie?"
        assert strip_wake_vocative("call Bujji") == "call Bujji"

        task1 = intent_engine.parse("Buzzy send hello message to buzzy with whatsapp")
        assert task1.task_type == TaskType.WHATSAPP_MESSAGE
        assert task1.recipient == "Bujji"
        assert task1.message.lower() == "hello"

        task2 = intent_engine.parse("Bujji send a Hello Message to Bujji with whatsapp")
        assert task2.task_type == TaskType.WHATSAPP_MESSAGE
        assert task2.recipient == "Bujji"
        assert task2.message.lower() == "hello"

    def test_whatsapp_never_pastes_message_into_search_box_when_chat_unverified(self, monkeypatch):
        from computer.application_agent import ApplicationAgent
        from contacts.contact_resolver import ResolutionResult
        from contacts.models import Contact

        agent = ApplicationAgent()
        bujji_contact = Contact(canonical_name="Bujji", phone="+919876543210", aliases=["bujji"])
        fake_res = ResolutionResult(resolved=True, contact=bujji_contact, status="ok")

        class _UnverifiedDriver:
            def _find_whatsapp_window(self):
                return object()

            def _dismiss_any_modal_dialogs(self, win):
                return None

            def _open_chat(self, verifier, contact_name, phone=None):
                return True

            def verify_chat_header(self, verifier, win, contact_name, timeout=3.0):
                return False, "I searched for Bujji but could not open their chat."

            def find_message_composer(self, win):
                return None

            def is_search_box_focused(self):
                return True

        pasted = []
        pressed = []
        with (
            patch("computer.application_agent.contact_resolver.resolve", return_value=fake_res),
            patch.object(agent, "_ensure_whatsapp_foreground", return_value={"hwnd": 999}),
            patch("calls.desktop_uia_driver.DesktopUiaDriver", return_value=_UnverifiedDriver()),
            patch("pyperclip.copy", side_effect=lambda x: pasted.append(x)),
            patch("computer.application_agent.windows_agent.press_key", side_effect=lambda k: pressed.append(k)),
        ):
            res = agent.send_whatsapp_message("buzzy", "Hello")

        assert res["success"] is False
        assert res["verified"] is False
        assert pasted == []
        assert "escape" in pressed

    def test_whatsapp_aborts_if_search_box_still_focused_before_send(self):
        from computer.application_agent import ApplicationAgent
        from contacts.contact_resolver import ResolutionResult

        agent = ApplicationAgent()
        not_found = ResolutionResult(resolved=False, status="not_found")

        class _SearchTrappedDriver:
            def _find_whatsapp_window(self):
                return object()

            def _dismiss_any_modal_dialogs(self, win):
                return None

            def _open_chat(self, verifier, contact_name, phone=None):
                return True

            def verify_chat_header(self, verifier, win, contact_name, timeout=3.0):
                return True, "ok"

            def find_message_composer(self, win):
                return None

            def is_search_box_focused(self):
                return True

        pasted = []
        with (
            patch("computer.application_agent.contact_resolver.resolve", return_value=not_found),
            patch.object(agent, "_ensure_whatsapp_foreground", return_value={"hwnd": 999}),
            patch("calls.desktop_uia_driver.DesktopUiaDriver", return_value=_SearchTrappedDriver()),
            patch("pyperclip.copy", side_effect=lambda x: pasted.append(x)),
            patch("computer.application_agent.windows_agent.press_key"),
        ):
            res = agent.send_whatsapp_message("SomeContact", "SecretHello")

        assert res["success"] is False
        assert res["verified"] is False
        assert pasted == []

    def test_safe_call_formats_transient_503_human_friendly(self):
        from tools.registry import Tool, ToolRouter

        def _boom(_text: str) -> str:
            raise RuntimeError("503 UNAVAILABLE. {'error': {'code': 503, 'status': 'UNAVAILABLE'}}")

        r = ToolRouter()
        r.register(Tool(name="broken", description="test", keywords=[r"\bboom\b"], handler=_boom, priority=10))
        out = r.route("please boom")
        assert out is not None
        assert out[0] == "broken"
        assert "503" not in out[1]
        assert "{" not in out[1]

    def test_open_vscode_app_routes_to_action_engine_not_codeforge_or_copilot(self):
        from tools.os_assistant import ensure_action_engine
        from tools import tool_router
        from actions.models import ActionResult, ActionType
        from intent.parser import parse_intent
        import actions.action_router as action_router_mod

        ensure_action_engine()
        parsed = parse_intent("Open VS Code app")
        assert parsed.intent == ActionType.OPEN_APP
        assert parsed.target.lower() == "vs code"

        launched = []
        with patch.object(
            action_router_mod,
            "launch_app",
            side_effect=lambda tgt: launched.append(tgt)
            or ActionResult(success=True, action=ActionType.OPEN_APP, target=tgt, message=f"Opening {tgt}."),
        ):
            for utterance in ("Open VS Code app", "Open VS Code"):
                res = tool_router.route(utterance)
                assert res is not None
                assert res[0] == "action_engine", f"{utterance!r} routed to {res[0]} instead of action_engine"

        assert launched == ["VS Code", "VS Code"]

    def test_analyze_whole_code_and_codeforge_project_open_preserved(self):
        from tools.copilot_tool import _ANALYSE_RE, _parse_open_project
        from codeforge.intents import IntentKind, parse_intent as parse_cf

        assert _ANALYSE_RE.search("Analyze the whole code Bujji") is not None
        assert _parse_open_project("Open VS Code app") is None
        assert _parse_open_project("Open VS Code") is None
        assert _parse_open_project("Open bujji") == "bujji"

        assert parse_cf("Open the project").kind == IntentKind.OPEN
        assert parse_cf("Open CodeForge").kind == IntentKind.OPEN
        assert parse_cf("Open it in VS Code").kind == IntentKind.OPEN
        assert parse_cf("Open VS Code app").kind == IntentKind.UNKNOWN
        assert parse_cf("Open VS Code").kind == IntentKind.UNKNOWN

    def test_handsfree_os_intents_and_close_app_wired_end_to_end(self):
        from tools.os_assistant import ensure_action_engine
        from tools import tool_router
        from intent.parser import parse_intent
        from actions.models import ActionResult, ActionType
        import actions.action_router as action_router_mod

        ensure_action_engine()

        assert parse_intent("unmute audio").intent == ActionType.UNMUTE_AUDIO
        assert parse_intent("minimize all windows").intent == ActionType.WINDOW_CONTROL
        assert parse_intent("scroll down").extra["direction"] == "down"
        assert parse_intent("set brightness to 70%").extra["level"] == 70
        assert parse_intent("open a new tab").extra["command"] == "new_tab"
        assert parse_intent("type hello world").target == "hello world"
        assert parse_intent("close Chrome app").intent == ActionType.CLOSE_APP

        closed = []
        searched = []
        with (
            patch.object(
                action_router_mod,
                "close_app",
                side_effect=lambda tgt: closed.append(tgt)
                or ActionResult(success=True, action=ActionType.CLOSE_APP, target=tgt, message=f"Closed {tgt}."),
            ),
            patch.object(
                action_router_mod,
                "search_youtube",
                side_effect=lambda q: searched.append(q)
                or ActionResult(success=True, action=ActionType.SEARCH_YOUTUBE, target=q, message=f"Searching YouTube for {q}."),
            ),
        ):
            r_close = tool_router.route("close Chrome app")
            assert r_close is not None and r_close[0] == "action_engine"
            r_yt = tool_router.route("search youtube for lo-fi beats")
            assert r_yt is not None and r_yt[0] == "action_engine"

        assert closed == ["Chrome"]
        assert searched == ["lo-fi beats"]

    def test_indian_english_asr_slips_and_ai_site_search_routing(self):
        from brain.wake_normalizer import canonicalize_asr_text, is_wake_only_utterance
        from intent.parser import parse_intent
        from actions.models import ActionResult, ActionType
        from stt.resolver import FuzzyCommandResolver
        from stt.config import STTConfig
        import actions.action_router as action_router_mod
        from tools.os_assistant import ensure_action_engine
        from tools import tool_router

        ensure_action_engine()

        # ASR canonicalization for real observed slips
        assert canonicalize_asr_text("Search Chagivity on knowing new projects") == "Search ChatGPT on knowing new projects"
        assert canonicalize_asr_text("Search Cloud on new projects 2027") == "Search Claude on new projects 2027"
        assert canonicalize_asr_text("Bujji, open Cloud AI") == "Bujji, open Claude AI"
        assert canonicalize_asr_text("Open Get Application") == "Open GitHub"

        # Context guards: real "cloud" technical terms stay untouched
        assert canonicalize_asr_text("explain cloud computing") == "explain cloud computing"
        assert canonicalize_asr_text("open google cloud storage") == "open google cloud storage"

        # Wake-only detection
        assert is_wake_only_utterance("Bujji") is True
        assert is_wake_only_utterance("Buzzy.") is True
        assert is_wake_only_utterance("Hey Bujji") is True
        assert is_wake_only_utterance("Bujji open Chrome") is False

        # Fuzzy resolver must never map tiny generic "Get" to "microsoft edge"
        resolver = FuzzyCommandResolver()
        _match, score, _cands, is_amb = resolver.match_app("Get")
        assert score < 65.0
        assert is_amb is False

        # Intent parser handles normalized ChatGPT, Claude, and GitHub seamlessly
        i_gpt = parse_intent("Search Chagivity on knowing new projects")
        assert i_gpt.intent == ActionType.SEARCH_CHATGPT
        assert i_gpt.target == "knowing new projects"

        i_claude = parse_intent("Search Cloud on new projects 2027")
        assert i_claude.intent == ActionType.OPEN_URL
        assert i_claude.extra.get("site_search") == "claude"
        assert i_claude.extra.get("query") == "new projects 2027"

        i_gh = parse_intent("Open Get Application")
        assert i_gh.intent == ActionType.OPEN_URL
        assert i_gh.target == "github"

        i_claude_app = parse_intent("Bujji, open Cloud AI")
        assert i_claude_app.intent == ActionType.OPEN_APP
        assert i_claude_app.target == "Claude AI"

        # ToolRouter end-to-end verification (mocked browser/site launch)
        with patch.object(
            action_router_mod,
            "search_site",
            side_effect=lambda s, q, browser=None: ActionResult(
                success=True, action=ActionType.OPEN_URL, target=q, message=f"Searching {q} on {s}."
            ),
        ) as mock_site:
            r = tool_router.route("Search Cloud on new projects 2027")
            assert r is not None and r[0] == "action_engine"
            assert "new projects 2027" in r[1]
            mock_site.assert_called_once()

        # Verify CPU default Whisper model (S1.2 EN-first: 'base' for en, 'small' for te/auto or explicit override)
        with patch.dict("os.environ", {}, clear=False):
            import os
            orig_model = os.environ.pop("BUJJI_WHISPER_MODEL", None)
            orig_lang = os.environ.pop("BUJJI_LANGUAGE", None)
            try:
                with patch("stt.config._cuda_available", return_value=False):
                    cfg_en = STTConfig.from_env()
                    assert cfg_en.model_size == "base"

                    os.environ["BUJJI_LANGUAGE"] = "te"
                    cfg_te = STTConfig.from_env()
                    assert cfg_te.model_size == "small"

                    os.environ["BUJJI_LANGUAGE"] = "en"
                    os.environ["BUJJI_WHISPER_MODEL"] = "small"
                    cfg_override = STTConfig.from_env()
                    assert cfg_override.model_size == "small"
            finally:
                if orig_model is not None:
                    os.environ["BUJJI_WHISPER_MODEL"] = orig_model
                else:
                    os.environ.pop("BUJJI_WHISPER_MODEL", None)
                if orig_lang is not None:
                    os.environ["BUJJI_LANGUAGE"] = orig_lang
                else:
                    os.environ.pop("BUJJI_LANGUAGE", None)

    def test_smart_fallback_omits_thinking_config_for_flash_lite(self):
        from brain.smart_fallback import try_smart_action_fallback
        from actions.models import ActionResult, ActionType
        import actions.browser_launcher as bl_mod

        fake_llm = MagicMock()
        fake_llm.model = "gemini-flash-lite-latest"
        fake_resp = MagicMock()
        fake_resp.text = '{"action": "search_ai", "site": "claude", "query": "robotics"}'
        captured = {}

        def _gen_content(**kwargs):
            captured["config"] = kwargs.get("config")
            return fake_resp

        fake_llm._client.models.generate_content.side_effect = _gen_content

        with patch.object(
            bl_mod,
            "search_site",
            return_value=ActionResult(success=True, action=ActionType.OPEN_URL, target="robotics", message="Searching robotics on Claude."),
        ):
            res = try_smart_action_fallback("Ask Claude about robotics", llm=fake_llm, language="en")

        assert res == ("smart_action", "Searching robotics on Claude.")
        assert getattr(captured["config"], "thinking_config", None) is None

    def test_play_pause_resume_and_app_query_parsing(self):
        from intent.parser import parse_intent
        from actions.models import ActionType

        for text in ("Play", "play", "play it", "resume", "unpause", "continue playback"):
            intent = parse_intent(text)
            assert intent.intent == ActionType.RESUME_MUSIC, f"{text!r} -> {intent.intent}"

        for text in ("Pause", "pause", "pause it", "stop music"):
            intent = parse_intent(text)
            assert intent.intent == ActionType.PAUSE_MUSIC, f"{text!r} -> {intent.intent}"

        # Inferred YouTube query without leading 'play'
        intent = parse_intent("Dude Movie Album Telugu In YouTube")
        assert intent.intent == ActionType.PLAY_TRACK
        assert intent.target == "Dude Movie Album Telugu"
        assert intent.extra.get("app") == "youtube"

    def test_voice_loop_engine_generate_compatibility(self):
        from voice_loop import _synthesize_speech_responsive
        from tts.engine import SpeakerProfile

        class MockEdgeEngine:
            def generate(self, text, language, speaker):
                return b"RIFFmockwav"

        fake_tts_manager = MagicMock()
        fake_tts_manager.fallback_routing = {"te": "edge_tts"}
        fake_tts_manager.engines = {"edge_tts": MockEdgeEngine()}
        fake_speaker = MagicMock(spec=SpeakerProfile)

        wav = _synthesize_speech_responsive(
            fake_tts_manager,
            text="నమస్కారం",
            language="te",
            speaker=fake_speaker,
            wake_mode=True,
        )
        assert wav == b"RIFFmockwav"

    def test_browser_launcher_detects_installed_and_normalizes(self):
        from actions.browser_launcher import _normalize_url, _get_installed_browsers, open_url
        assert _normalize_url("youtube.com") == "https://youtube.com"
        assert _normalize_url("www.google.com") == "https://www.google.com"
        assert _normalize_url("https://www.youtube.com") == "https://www.youtube.com"

        installed = _get_installed_browsers()
        assert isinstance(installed, dict)

        # Test open_url returns ActionResult with ActionType.OPEN_URL
        with patch("actions.browser_launcher._launch_browser_process", return_value=True):
            res = open_url("youtube")
            assert res.success is True
            assert res.action == ActionType.OPEN_URL
            assert "youtube.com" in res.target

    def test_music_player_youtube_uses_browser_launcher(self):
        from actions.music_player import _launch_youtube, _launch_youtube_music
        with patch("actions.browser_launcher.open_url") as mock_open:
            from actions.models import ActionResult, ActionType
            mock_open.return_value = ActionResult(success=True, action=ActionType.OPEN_URL, target="https://www.youtube.com", message="Opening youtube.")

            res = _launch_youtube("telugu songs")
            assert res.success is True
            assert mock_open.called
            called_url = mock_open.call_args[0][0]
            assert "youtube" in called_url
