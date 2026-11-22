import json
import urllib.error
from typing import Any

import pytest

from codeforge import CodeForgeSkill, GeminiClient, IntentKind, LLMError, OllamaClient, llm_from_env
from codeforge import llm as llm_module
from codeforge.errors import ConfigError
from codeforge.runner import RunResult

from .conftest import GOOD_RAW, MAIN_PY, TEST_PY, FakeLLM, render


# ---------------------------------------------------------------------- skill
def test_full_voice_flow_write_run_test(make_forge) -> None:
    skill = CodeForgeSkill(make_forge(FakeLLM(GOOD_RAW)))

    wrote = skill.handle("Bujji write a code on text to speach")
    assert wrote.intent is IntentKind.WRITE
    assert "opened it in VS Code" in wrote.speech and "main.py" in wrote.details

    ran = skill.handle("Bujji run the code")
    assert "ran fine" in ran.speech and "Hello, Bujji!" in ran.details

    tested = skill.handle("Bujji test the code")
    assert tested.speech.startswith("All tests passed") and "3 passed" in tested.speech


def test_crash_is_explained_and_fix_flow_works(make_forge) -> None:
    crashing = MAIN_PY.replace("print(greet(args.name))", "raise RuntimeError('kaput')")
    llm = FakeLLM(render({"main.py": crashing, "test_main.py": TEST_PY}), GOOD_RAW)
    skill = CodeForgeSkill(make_forge(llm))
    skill.handle("write a code on demo")

    crashed = skill.handle("run it")
    assert "RuntimeError: kaput" in crashed.speech and "fix it" in crashed.speech

    assert "repaired" in skill.handle("fix it").speech
    assert "ran fine" in skill.handle("run it").speech


def test_write_without_topic_asks_a_question(make_forge) -> None:
    reply = CodeForgeSkill(make_forge(FakeLLM(GOOD_RAW))).handle("Bujji write a code")
    assert "What should the code be about" in reply.speech


def test_errors_become_speakable_replies_not_exceptions(make_forge) -> None:
    reply = CodeForgeSkill(make_forge(FakeLLM(GOOD_RAW))).handle("run the code")
    assert "no project yet" in reply.speech.lower()


def test_unknown_utterance_lists_capabilities(make_forge) -> None:
    reply = CodeForgeSkill(make_forge(FakeLLM(GOOD_RAW))).handle("tell me a joke")
    assert reply.intent is IntentKind.UNKNOWN and "write code" in reply.speech


def test_install_needs_explicit_confirmation(make_forge) -> None:
    calls: list[list[str]] = []

    def fake_runner(args: list[str], **_k: object) -> RunResult:
        calls.append(list(args))
        return RunResult(tuple(args), 0, "", "", 0.1)

    raw = render({"main.py": MAIN_PY, "test_main.py": TEST_PY, "requirements.txt": "pyttsx3\n"})
    skill = CodeForgeSkill(make_forge(FakeLLM(raw), runner=fake_runner))
    assert "set up environment" in skill.handle("write a code on tts").speech

    ask = skill.handle("set up the environment")
    assert "pyttsx3" in ask.speech and "confirm install" in ask.speech
    assert calls == [], "nothing may be installed before confirmation"

    done = skill.handle("confirm install")
    assert "environment is ready" in done.speech and calls


def test_confirmation_is_cancelled_by_any_other_command(make_forge) -> None:
    raw = render({"main.py": MAIN_PY, "test_main.py": TEST_PY, "requirements.txt": "pyttsx3\n"})
    skill = CodeForgeSkill(make_forge(FakeLLM(raw), runner=lambda *a, **k: RunResult((), 0, "", "", 0)))
    skill.handle("write a code on tts")
    skill.handle("set up the environment")
    skill.handle("what time is it")
    assert "nothing waiting" in skill.handle("confirm install").speech.lower()


# ------------------------------------------------------------------------ llm
class FakeResponse:
    def __init__(self, payload: dict[str, Any]) -> None:
        self._body = json.dumps(payload).encode()

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *_a: object) -> None:
        return None


def test_post_json_retries_transient_errors_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}
    sleeps: list[float] = []

    def fake_urlopen(_req: object, timeout: float) -> FakeResponse:
        attempts["n"] += 1
        if attempts["n"] < 3:
            raise urllib.error.URLError("flaky")
        return FakeResponse({"ok": True})

    monkeypatch.setattr(llm_module.urllib.request, "urlopen", fake_urlopen)
    result = llm_module._post_json("http://x", {}, {}, 1, sleep=sleeps.append)
    assert result == {"ok": True} and attempts["n"] == 3 and sleeps == [1, 2]


def test_post_json_does_not_retry_client_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def fake_urlopen(req: object, timeout: float) -> FakeResponse:
        calls["n"] += 1
        raise urllib.error.HTTPError("http://x", 400, "Bad", {}, None)  # type: ignore[arg-type]

    monkeypatch.setattr(llm_module.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(LLMError, match="HTTP 400"):
        llm_module._post_json("http://x", {}, {}, 1, sleep=lambda _s: None)
    assert calls["n"] == 1


def test_gemini_sends_key_in_header_and_joins_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    def fake_post(
        url: str, payload: dict[str, Any], headers: dict[str, str], timeout_s: float
    ) -> dict[str, Any]:
        seen.update(url=url, headers=headers, payload=payload)
        return {"candidates": [{"content": {"parts": [{"text": "foo"}, {"text": "bar"}]}}]}

    monkeypatch.setattr(llm_module, "_post_json", fake_post)
    assert GeminiClient("KEY", "m1").generate("sys", "usr") == "foobar"
    assert "KEY" not in seen["url"] and seen["headers"] == {"x-goog-api-key": "KEY"}
    assert seen["payload"]["systemInstruction"]["parts"][0]["text"] == "sys"


def test_gemini_blocked_response_raises_llm_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_module, "_post_json", lambda *a, **k: {"promptFeedback": {"blockReason": "X"}})
    with pytest.raises(LLMError, match="blockReason"):
        GeminiClient("KEY").generate("s", "u")


def test_ollama_parses_chat_response(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_module, "_post_json", lambda *a, **k: {"message": {"content": "hello"}})
    assert OllamaClient().generate("s", "u") == "hello"


def test_llm_from_env_selects_backend_and_validates() -> None:
    assert isinstance(llm_from_env({"BUJJI_LLM": "ollama"}), OllamaClient)
    assert isinstance(llm_from_env({"GEMINI_API_KEY": "k"}), GeminiClient)
    with pytest.raises(ConfigError, match="GEMINI_API_KEY"):
        llm_from_env({})
    with pytest.raises(ConfigError, match="Unknown"):
        llm_from_env({"BUJJI_LLM": "nope"})


def test_post_json_rejects_non_http_urls() -> None:
    with pytest.raises(ConfigError, match="http or https"):
        llm_module._post_json("file:///etc/passwd", {}, {}, 1)
