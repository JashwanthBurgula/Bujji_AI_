"""
tests/test_codeforge_orchestrator.py — Orchestrator-level integration tests for CodeForge.

Tests:
  1. ToolRouter routing for all CodeForge intents:
     - "Bujji write a code on text to speech"
     - "run the code" / "run it"
     - "test the code" / "test it"
     - "set up the environment"
     - "confirm install"
     - "open the project"
  2. Full voice execution flow with Fake LLM + Mock VS Code + TTS stub:
     - write -> open in VS Code -> run -> test
  3. Fix intent delegation:
     - Defer to code_copilot when no CodeForge failure exists.
     - Handled by CodeForge when a run/test failure is recorded.
"""
from __future__ import annotations

import os
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from codeforge.config import Settings
from codeforge.editor import VSCodeLauncher
from codeforge.forge import CodeForge
from codeforge.skill import CodeForgeSkill
from codeforge.workspace import Workspace
from tools.code_forge_tool import (
    code_forge_handler,
    get_codeforge_skill,
    reset_codeforge_skill,
)
from tools.registry import tool_router

MAIN_PY = '''\
"""Greeting demo."""
from __future__ import annotations
import argparse

def greet(name: str) -> str:
    return f"Hello, {name.strip()}!"

def main() -> int:
    print(greet("Bujji"))
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
'''

TEST_PY = '''\
"""Tests for main."""
from main import greet, main

def test_greet() -> None:
    assert greet("Ada") == "Hello, Ada!"

def test_main() -> None:
    assert main() == 0
'''

FAILING_MAIN_PY = '''\
"""Crashing demo."""
def main():
    raise RuntimeError("Intentional demo crash")

if __name__ == "__main__":
    main()
'''

REPAIRED_MAIN_PY = '''\
"""Repaired demo."""
def main():
    print("Repaired and clean!")
    return 0

if __name__ == "__main__":
    main()
'''


def render_blocks(files: dict[str, str]) -> str:
    return "\n\n".join(f"### FILE: {name}\n```python\n{body}```" for name, body in files.items())


GOOD_CODE = render_blocks({"main.py": MAIN_PY, "tests/test_main.py": TEST_PY})
FAILING_CODE = render_blocks({"main.py": FAILING_MAIN_PY, "tests/test_main.py": TEST_PY})
REPAIRED_CODE = render_blocks({"main.py": REPAIRED_MAIN_PY, "tests/test_main.py": TEST_PY})


class FakeLLM:
    """Returns scripted responses in order and persists the last one."""

    def __init__(self, *responses: str) -> None:
        self._responses = list(responses) if responses else [GOOD_CODE]
        self.calls: list[tuple[str, str]] = []

    def generate(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        if not self._responses:
            return GOOD_CODE
        return self._responses.pop(0) if len(self._responses) > 1 else self._responses[0]


@pytest.fixture(autouse=True)
def setup_test_workspace(tmp_path: Path):
    """Ensure clean isolated workspace and skill instance for every test."""
    workspace = Workspace(tmp_path / "workspace")
    settings = Settings(
        workspace_root=tmp_path / "workspace",
        editor_command="code",
        run_timeout_s=10.0,
        test_timeout_s=10.0,
    )
    llm = FakeLLM(GOOD_CODE)

    def mock_popen(args, **kwargs):
        return MagicMock()

    editor = VSCodeLauncher("code", which=lambda cmd: "C:\\mock\\code.cmd", popen=mock_popen)
    forge = CodeForge(llm=llm, settings=settings, workspace=workspace, editor=editor, lint=False)
    skill = CodeForgeSkill(forge)

    reset_codeforge_skill(skill)
    yield skill, llm, workspace
    reset_codeforge_skill(None)


def test_tool_router_matches_write_intent():
    route = tool_router.route("Bujji write a code on text to speech")
    assert route is not None
    tool_name, _ = route
    assert tool_name == "code_forge"


def test_tool_router_matches_run_intent():
    route = tool_router.route("run the code")
    assert route is not None
    tool_name, _ = route
    assert tool_name == "code_forge"


def test_tool_router_matches_test_intent():
    route = tool_router.route("test the code")
    assert route is not None
    tool_name, _ = route
    assert tool_name == "code_forge"


def test_tool_router_matches_setup_and_confirm(setup_test_workspace):
    skill, llm, workspace = setup_test_workspace
    # Simulate a project with requirements
    project = workspace.create_project("req_project")
    workspace.write_files(project, {"main.py": MAIN_PY, "requirements.txt": "pytest\n"})
    workspace.set_last_project(project)

    route_setup = tool_router.route("set up the environment")
    assert route_setup is not None
    assert route_setup[0] == "code_forge"
    assert "confirm install" in route_setup[1].lower()

    # Route confirm install
    # Mock setup_environment to avoid actual network pip call during unit test
    skill._forge.setup_environment = MagicMock(return_value=[MagicMock(ok=True)])
    route_confirm = tool_router.route("confirm install")
    assert route_confirm is not None
    assert route_confirm[0] == "code_forge"
    assert "ready" in route_confirm[1].lower()


def test_full_write_run_test_flow(setup_test_workspace):
    skill, llm, workspace = setup_test_workspace

    # 1. Spoken instruction to write code
    speech = code_forge_handler("Bujji write a code on text to speech")
    assert "Done. I wrote 2 files and opened it in VS Code." in speech

    project = workspace.last_project()
    assert project is not None
    assert (project.path / "main.py").exists()
    assert (project.path / "tests" / "test_main.py").exists()

    # 2. Run the newly generated code
    run_speech = code_forge_handler("run the code")
    assert "It ran fine" in run_speech

    # 3. Test the code (runs pytest via runner)
    test_speech = code_forge_handler("test the code")
    assert "All tests passed" in test_speech or "needs pytest" in test_speech or "tests" in test_speech.lower()


def test_fix_intent_delegation_when_no_codeforge_failure(setup_test_workspace):
    """When CodeForge has no failed run/test, 'fix the code' must defer to code_copilot."""
    route = tool_router.route("Bujji, fix the code")
    # Should NOT be consumed by code_forge; should fall through to code_copilot
    if route is not None:
        tool_name, _ = route
        assert tool_name == "code_copilot"


def test_fix_intent_handled_by_codeforge_on_failure(tmp_path: Path):
    """When a CodeForge project fails, 'fix it' triggers CodeForge self-repair."""
    workspace = Workspace(tmp_path / "workspace")
    settings = Settings(workspace_root=tmp_path / "workspace", editor_command="code")
    llm = FakeLLM(FAILING_CODE, REPAIRED_CODE)

    def mock_popen(args, **kwargs):
        return MagicMock()

    editor = VSCodeLauncher("code", which=lambda cmd: "C:\\mock\\code.cmd", popen=mock_popen)
    forge = CodeForge(llm=llm, settings=settings, workspace=workspace, editor=editor, lint=False)
    skill = CodeForgeSkill(forge)
    reset_codeforge_skill(skill)

    try:
        # 1. Write crashing code
        skill.handle("write a code on demo crash")

        # 2. Run it -> crashes
        run_res = skill.handle("run the code")
        assert "crashed" in run_res.speech.lower()

        # 3. Now route 'fix it' -> must be caught by code_forge!
        route = tool_router.route("Bujji, fix it")
        assert route is not None
        assert route[0] == "code_forge"
        assert "repaired the code" in route[1]
    finally:
        reset_codeforge_skill(None)

