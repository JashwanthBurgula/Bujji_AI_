"""Shared fixtures: a scripted fake LLM, a fake editor, and a known-good project."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest

from codeforge import CodeForge, Settings
from codeforge.editor import VSCodeLauncher

MAIN_PY = '''\
"""Greeting demo."""

from __future__ import annotations

import argparse


def greet(name: str) -> str:
    """Return a greeting for ``name``."""
    if not name.strip():
        raise ValueError("name must not be empty")
    return f"Hello, {name.strip()}!"


def main(argv: list[str] | None = None) -> int:
    """CLI entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--name", default="Bujji")
    args = parser.parse_args(argv)
    print(greet(args.name))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''

TEST_PY = '''\
"""Tests for main."""

import pytest

from main import greet, main


def test_greet() -> None:
    assert greet(" Ada ") == "Hello, Ada!"


def test_greet_rejects_blank() -> None:
    with pytest.raises(ValueError):
        greet("  ")


def test_main_prints(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--name", "Zed"]) == 0
    assert "Hello, Zed!" in capsys.readouterr().out
'''


def render(files: dict[str, str]) -> str:
    return "\n\n".join(f"### FILE: {name}\n```python\n{body}```" for name, body in files.items())


GOOD_RAW = render({"main.py": MAIN_PY, "test_main.py": TEST_PY})


class FakeLLM:
    """Returns scripted responses in order and records every prompt it receives."""

    def __init__(self, *responses: str) -> None:
        self._responses = list(responses)
        self.prompts: list[tuple[str, str]] = []

    def generate(self, system: str, user: str) -> str:
        self.prompts.append((system, user))
        if not self._responses:
            raise AssertionError("FakeLLM ran out of scripted responses")
        return self._responses.pop(0) if len(self._responses) > 1 else self._responses[0]


class FakePopen:
    calls: list[list[str]]

    def __init__(self) -> None:
        self.calls = []

    def __call__(self, args: list[str], **_kwargs: object) -> None:
        self.calls.append(args)


@pytest.fixture
def popen() -> FakePopen:
    return FakePopen()


@pytest.fixture
def editor(popen: FakePopen) -> VSCodeLauncher:
    return VSCodeLauncher("code", which=lambda _cmd: "/usr/bin/code", popen=popen)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(workspace_root=tmp_path / "projects", run_timeout_s=20, test_timeout_s=60)


@pytest.fixture
def make_forge(settings: Settings, editor: VSCodeLauncher) -> Callable[..., CodeForge]:
    def factory(llm: FakeLLM, **kwargs: object) -> CodeForge:
        kwargs.setdefault("lint", False)
        kwargs.setdefault("editor", editor)
        return CodeForge(llm, settings, **kwargs)  # type: ignore[arg-type]

    return factory
