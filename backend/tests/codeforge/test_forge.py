import shutil
from pathlib import Path

import pytest

from codeforge import CodeForge, GenerationError, Settings
from codeforge.editor import VSCodeLauncher
from codeforge.errors import CodeForgeError, EditorError, RunnerError, WorkspaceError
from codeforge.runner import RunResult

from .conftest import GOOD_RAW, MAIN_PY, TEST_PY, FakeLLM, FakePopen, render


def test_write_code_saves_files_opens_vscode_and_remembers_project(make_forge, popen: FakePopen) -> None:
    llm = FakeLLM(GOOD_RAW)
    forge: CodeForge = make_forge(llm)

    result = forge.write_code("text to speech")

    assert result.files == ("main.py", "test_main.py")
    assert result.attempts == 1 and result.opened_in_editor
    assert (result.project.path / "main.py").read_text() == MAIN_PY
    assert forge.workspace.last_project() == result.project
    assert popen.calls[0][0] == "/usr/bin/code"
    assert str(result.project.main_file) in popen.calls[0]
    assert "text to speech" in llm.prompts[0][1]


def test_missing_vscode_is_reported_but_does_not_fail(make_forge) -> None:
    editor = VSCodeLauncher("code", which=lambda _c: None)
    result = make_forge(FakeLLM(GOOD_RAW), editor=editor).write_code("demo")
    assert not result.opened_in_editor
    assert result.editor_note and "PATH" in result.editor_note
    assert (result.project.path / "main.py").exists()


def test_editor_launch_failure_becomes_editor_error() -> None:
    def boom(*_a: object, **_k: object) -> None:
        raise OSError("nope")

    editor = VSCodeLauncher("code", which=lambda _c: "/x/code", popen=boom)
    with pytest.raises(EditorError, match="nope"):
        editor.open(Path("/tmp"))


@pytest.mark.parametrize("topic", ["", "   ", "x" * 501])
def test_bad_topics_are_rejected(make_forge, topic: str) -> None:
    with pytest.raises(CodeForgeError):
        make_forge(FakeLLM(GOOD_RAW)).write_code(topic)


def test_syntax_error_triggers_self_repair_with_the_problem_in_the_prompt(make_forge) -> None:
    broken = render({"main.py": "def main(:\n    pass\n", "test_main.py": TEST_PY})
    llm = FakeLLM(broken, GOOD_RAW)
    result = make_forge(llm).write_code("demo")

    assert result.attempts == 2
    repair_prompt = llm.prompts[1][1]
    assert "SyntaxError" in repair_prompt and "main.py:1" in repair_prompt
    assert (result.project.path / "main.py").read_text() == MAIN_PY


def test_missing_tests_and_missing_main_are_rejected_then_repaired(make_forge) -> None:
    no_tests = render({"main.py": MAIN_PY})
    no_main = render({"app.py": MAIN_PY, "test_app.py": TEST_PY})
    llm = FakeLLM(no_tests, no_main, GOOD_RAW)
    result = make_forge(llm).write_code("demo")
    assert result.attempts == 3
    assert "tests are mandatory" in llm.prompts[1][1]
    assert "main.py is missing" in llm.prompts[2][1]


def test_unparseable_output_is_retried(make_forge) -> None:
    llm = FakeLLM("I cannot help with that", GOOD_RAW)
    assert make_forge(llm).write_code("demo").attempts == 2


def test_gives_up_after_max_attempts_and_writes_nothing(make_forge, settings) -> None:
    llm = FakeLLM("garbage")
    forge = make_forge(llm)
    with pytest.raises(GenerationError, match="3 attempts"):
        forge.write_code("demo")
    assert len(llm.prompts) == settings.max_generation_attempts
    assert not settings.workspace_root.exists() or not any(settings.workspace_root.iterdir())


@pytest.mark.skipif(shutil.which("ruff") is None, reason="ruff not installed")
def test_lint_gate_rejects_undefined_names_and_unused_imports(make_forge) -> None:
    bad_main = MAIN_PY.replace("import argparse", "import argparse\nimport os") + "\nprint(undefined_name)\n"
    llm = FakeLLM(render({"main.py": bad_main, "test_main.py": TEST_PY}), GOOD_RAW)
    result = make_forge(llm, lint=True).write_code("demo")
    assert result.attempts == 2
    assert "F821" in llm.prompts[1][1] and "F401" in llm.prompts[1][1]


def test_requirements_are_surfaced_and_unsafe_ones_flagged(make_forge) -> None:
    ok = render({"main.py": MAIN_PY, "test_main.py": TEST_PY, "requirements.txt": "pyttsx3>=2.90\n"})
    result = make_forge(FakeLLM(ok)).write_code("tts")
    assert result.requirements == ("pyttsx3>=2.90",)

    evil = render({"main.py": MAIN_PY, "test_main.py": TEST_PY, "requirements.txt": "--index-url http://x\n"})
    result = make_forge(FakeLLM(evil)).write_code("tts2")
    assert result.requirements == () and "refusing" in (result.editor_note or "")


# ------------------------------------------------------------------ executing
def test_run_and_test_really_execute_generated_code(make_forge) -> None:
    forge = make_forge(FakeLLM(GOOD_RAW))
    forge.write_code("demo")

    run = forge.run()
    assert run.ok and "Hello, Bujji!" in run.stdout

    tests = forge.test()
    assert tests.ok and "3 passed" in tests.stdout


def test_run_without_a_project_gives_a_helpful_error(make_forge) -> None:
    with pytest.raises(WorkspaceError, match="write some code first"):
        make_forge(FakeLLM(GOOD_RAW)).run()


def test_fix_uses_the_failure_output_and_clears_it(make_forge) -> None:
    crashing = MAIN_PY.replace("print(greet(args.name))", "print(greet(args.name) + 1)")
    llm = FakeLLM(render({"main.py": crashing, "test_main.py": TEST_PY}), GOOD_RAW)
    forge = make_forge(llm)
    forge.write_code("demo")

    failed = forge.run()
    assert not failed.ok and "TypeError" in failed.stderr

    forge.fix()
    repair_prompt = llm.prompts[1][1]
    assert "TypeError" in repair_prompt and "print(greet(args.name) + 1)" in repair_prompt
    assert forge.run().ok

    with pytest.raises(CodeForgeError, match="Nothing to fix"):
        forge.fix()


def test_infinite_loop_is_stopped_by_timeout(settings, editor) -> None:
    hang = MAIN_PY.replace("print(greet(args.name))", "while True:\n        pass")
    quick = Settings(workspace_root=settings.workspace_root, run_timeout_s=1)
    forge = CodeForge(
        FakeLLM(render({"main.py": hang, "test_main.py": TEST_PY})), quick, editor=editor, lint=False
    )
    forge.write_code("demo")
    result = forge.run()
    assert result.timed_out and not result.ok


# ---------------------------------------------------------------------- setup
def test_setup_environment_builds_venv_then_installs_only_validated_requirements(make_forge) -> None:
    calls: list[list[str]] = []

    def fake_runner(args: list[str], **_k: object) -> RunResult:
        calls.append(list(args))
        return RunResult(tuple(args), 0, "", "", 0.1)

    reqs = render({"main.py": MAIN_PY, "test_main.py": TEST_PY, "requirements.txt": "pyttsx3\n"})
    forge = make_forge(FakeLLM(reqs), runner=fake_runner)
    forge.write_code("tts")

    steps = forge.setup_environment()
    assert all(step.ok for step in steps)
    assert calls[0][1:] == ["-m", "venv", ".venv"]
    assert calls[1][1:3] == ["-m", "pip"] and calls[1][-2:] == ["-r", "requirements.txt"]


def test_setup_refuses_to_install_when_requirements_file_was_tampered_with(make_forge) -> None:
    forge = make_forge(FakeLLM(GOOD_RAW), runner=lambda *a, **k: RunResult((), 0, "", "", 0))
    result = forge.write_code("demo")
    (result.project.path / "requirements.txt").write_text("-e git+https://evil/x\n")
    with pytest.raises(CodeForgeError, match="refusing"):
        forge.setup_environment()


def test_test_requires_pytest_and_says_how_to_get_it(make_forge) -> None:
    failing_probe = RunResult(("python",), 1, "", "No module named pytest", 0.1)
    forge = make_forge(FakeLLM(GOOD_RAW), runner=lambda *a, **k: failing_probe)
    forge.write_code("demo")
    with pytest.raises(RunnerError, match="set up the environment"):
        forge.test()
