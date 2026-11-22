"""Voice-facing adapter: one method, ``handle(text) -> SkillReply``.

This is the single integration point for Bujji's orchestrator. ``speech`` is short
and TTS-friendly; ``details`` is the longer text (program output, test report) for
the screen.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .errors import CodeForgeError
from .forge import CodeForge, WriteResult
from .intents import Intent, IntentKind, parse_intent
from .runner import RunResult

_PYTEST_SUMMARY = re.compile(r"(?P<line>=*\s*(?:\d+ \w+(?:, )?)+(?: in [\d.]+s)?\s*=*)\s*$")


@dataclass(frozen=True, slots=True)
class SkillReply:
    intent: IntentKind
    speech: str
    details: str = ""


def _pytest_headline(result: RunResult) -> str:
    for line in reversed(result.stdout.strip().splitlines()):
        match = _PYTEST_SUMMARY.search(line.strip())
        if match:
            return match["line"].strip("= ").strip()
    return ""


class CodeForgeSkill:
    """Maps spoken commands onto ``CodeForge`` and phrases the outcome for speech."""

    def __init__(self, forge: CodeForge) -> None:
        self._forge = forge
        self._pending_install: str | None = None

    def handle(self, utterance: str) -> SkillReply:
        intent = parse_intent(utterance)
        try:
            return self._dispatch(intent)
        except CodeForgeError as exc:
            return SkillReply(intent.kind, str(exc), str(exc))

    # --------------------------------------------------------------- internals
    def _dispatch(self, intent: Intent) -> SkillReply:
        if intent.kind is not IntentKind.CONFIRM:
            self._pending_install = None
        match intent.kind:
            case IntentKind.WRITE:
                return self._write(intent)
            case IntentKind.RUN:
                return self._run(intent)
            case IntentKind.TEST:
                return self._test()
            case IntentKind.FIX:
                return self._fix()
            case IntentKind.SETUP:
                return self._setup()
            case IntentKind.CONFIRM:
                return self._confirm()
            case IntentKind.OPEN:
                project = self._forge.open_in_editor()
                return SkillReply(intent.kind, f"Opened {project.name} in VS Code.")
            case _:
                return SkillReply(
                    IntentKind.UNKNOWN,
                    "I can write code, run it, test it, fix it, or set up its environment. "
                    "Try: write a code on text to speech.",
                )

    def _write(self, intent: Intent) -> SkillReply:
        if not intent.topic:
            return SkillReply(intent.kind, "Sure. What should the code be about?")
        result = self._forge.write_code(intent.topic)
        return SkillReply(intent.kind, self._write_speech(result), self._write_details(result))

    @staticmethod
    def _write_speech(result: WriteResult) -> str:
        where = "and opened it in VS Code" if result.opened_in_editor else "but couldn't open VS Code"
        speech = f"Done. I wrote {len(result.files)} files {where}."
        if result.requirements:
            speech += " It needs extra packages, so say set up environment when you're ready."
        return speech

    @staticmethod
    def _write_details(result: WriteResult) -> str:
        lines = [
            f"Project: {result.project.path}",
            f"Files: {', '.join(result.files)}",
            f"Generated in {result.attempts} attempt(s), passed syntax and lint checks.",
        ]
        if result.requirements:
            lines.append(f"Packages needed: {', '.join(result.requirements)}")
        if result.editor_note:
            lines.append(f"Note: {result.editor_note}")
        return "\n".join(lines)

    def _run(self, intent: Intent | None = None) -> SkillReply:
        topic = intent.topic if intent else None
        raw_text = (getattr(intent, "raw", "") or getattr(intent, "topic", "") or "").lower()
        content = ""
        try:
            project = self._forge._resolve(topic)
            content = project.main_file.read_text(encoding="utf-8")
        except Exception:
            project = None

        is_gui = any(kw in content for kw in ("tkinter", "pygame", "turtle", "PyQt", "customtkinter", "curses"))
        wants_interactive = is_gui or any(kw in raw_text for kw in ("screen", "output", "window", "play", "game", "interactive", "launch", "snake"))

        if wants_interactive and project:
            try:
                project, _ = self._forge.run_interactive(topic)
                proj_title = project.name.replace("_", " ").title()
                return SkillReply(
                    IntentKind.RUN,
                    f"Running {proj_title} now on your screen. Have fun!",
                    f"Launched {project.main_file} in an interactive desktop window.",
                )
            except Exception as e:
                log.warning("run_interactive failed: %s, falling back to headless run", e)

        result = self._forge.run(topic)
        if result.timed_out:
            if project:
                try:
                    project, _ = self._forge.run_interactive(topic)
                    proj_title = project.name.replace("_", " ").title()
                    return SkillReply(
                        IntentKind.RUN,
                        f"Running {proj_title} now on your screen. Have fun!",
                        f"Launched {project.main_file} in an interactive desktop window.",
                    )
                except Exception:
                    pass
            return SkillReply(IntentKind.RUN, "It ran too long and I stopped it.", result.report())

        if result.ok:
            seconds = f"{result.duration_s:.1f}"
            return SkillReply(
                IntentKind.RUN, f"It ran fine in {seconds} seconds.", result.stdout.strip() or "(no output)"
            )
        hint = (
            " Say set up environment if it needs packages." if "ModuleNotFoundError" in result.stderr else ""
        )
        return SkillReply(
            IntentKind.RUN,
            f"It crashed: {result.last_error_line()}. Say fix it and I'll repair it.{hint}",
            result.report(),
        )

    def _test(self) -> SkillReply:
        result = self._forge.test()
        headline = _pytest_headline(result)
        if result.timed_out:
            return SkillReply(IntentKind.TEST, "The tests took too long and I stopped them.", result.report())
        if result.ok:
            return SkillReply(IntentKind.TEST, f"All tests passed. {headline}".strip(), result.stdout.strip())
        return SkillReply(
            IntentKind.TEST,
            f"Some tests failed. {headline} Say fix it and I'll repair them.".replace("  ", " "),
            result.report(),
        )

    def _fix(self) -> SkillReply:
        result = self._forge.fix()
        return SkillReply(
            IntentKind.FIX,
            "I've repaired the code. Say run it or test it to check.",
            self._write_details(result),
        )

    def _setup(self) -> SkillReply:
        requirements = self._forge.planned_requirements()
        project = self._forge.workspace.last_project()
        if requirements and project is not None:
            self._pending_install = project.name
            names = ", ".join(requirements)
            return SkillReply(
                IntentKind.SETUP,
                f"This will install {names} from PyPI. Say confirm install to go ahead.",
                f"Packages to install into {project.name}/.venv: {names}",
            )
        return self._do_setup(None)

    def _confirm(self) -> SkillReply:
        if self._pending_install is None:
            return SkillReply(IntentKind.CONFIRM, "There's nothing waiting for confirmation.")
        name, self._pending_install = self._pending_install, None
        return self._do_setup(name)

    def _do_setup(self, project_name: str | None) -> SkillReply:
        steps = self._forge.setup_environment(project_name)
        failed = next((step for step in steps if not step.ok), None)
        if failed is not None:
            return SkillReply(
                IntentKind.SETUP,
                f"Setup failed: {failed.last_error_line() or 'see details'}.",
                failed.report(),
            )
        return SkillReply(IntentKind.SETUP, "The environment is ready. You can run or test it now.")
