"""The CodeForge engine: write -> open in VS Code -> run -> test -> repair."""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from .config import Settings
from .editor import VSCodeLauncher
from .errors import CodeForgeError, EditorError, GenerationError, RunnerError, WorkspaceError
from .llm import LLMClient
from .parsing import parse_files
from .prompts import SYSTEM_PROMPT, build_generation_prompt, build_repair_prompt
from .quality import check_files
from .requirements import parse_requirements
from .runner import RunResult, run_process
from .workspace import Project, Workspace

log = logging.getLogger(__name__)

Runner = Callable[..., RunResult]

_MAX_TOPIC_CHARS = 500


@dataclass(frozen=True, slots=True)
class WriteResult:
    """What happened when code was written (or repaired)."""

    project: Project
    files: tuple[str, ...]
    attempts: int
    opened_in_editor: bool
    editor_note: str | None = None
    requirements: tuple[str, ...] = ()


class CodeForge:
    """Orchestrates LLM code generation, quality gating, editor launch and execution."""

    def __init__(
        self,
        llm: LLMClient,
        settings: Settings | None = None,
        *,
        workspace: Workspace | None = None,
        editor: VSCodeLauncher | None = None,
        runner: Runner = run_process,
        lint: bool = True,
    ) -> None:
        self.settings = settings or Settings()
        self.workspace = workspace or Workspace(self.settings.workspace_root)
        self._llm = llm
        self._editor = editor or VSCodeLauncher(self.settings.editor_command)
        self._run = runner
        self._ruff = shutil.which("ruff") if lint else None
        self._failures: dict[str, RunResult] = {}
        self._requests: dict[str, str] = {}

    # ------------------------------------------------------------------ writing
    def write_code(self, topic: str, notes: str = "", *, open_editor: bool = True) -> WriteResult:
        """Generate a new project for ``topic``, save it, and open it in VS Code."""
        topic = topic.strip()
        if not topic:
            raise CodeForgeError("Tell me what the code should be about.")
        if len(topic) > _MAX_TOPIC_CHARS:
            raise CodeForgeError(f"Topic is too long (max {_MAX_TOPIC_CHARS} characters).")

        request = build_generation_prompt(topic, notes)
        files, attempts = self._generate(request, original_request=topic)
        project = self.workspace.create_project(topic)
        self.workspace.write_files(project, files)
        self.workspace.set_last_project(project)
        self._requests[project.name] = topic
        return self._finish_write(project, files, attempts, open_editor)

    def fix(self, project_name: str | None = None, *, open_editor: bool = True) -> WriteResult:
        """Repair a project using the output of its most recent failed run/test."""
        project = self._resolve(project_name)
        failure = self._failures.get(project.name)
        if failure is None:
            raise CodeForgeError("Nothing to fix yet. Run or test the project first.")

        current = self.workspace.read_files(project)
        if not current:
            raise WorkspaceError(f"Project {project.name!r} has no source files.")
        prompt = build_repair_prompt(
            current,
            [f"The last run failed:\n{failure.report()}"],
            original_request=self._requests.get(project.name, ""),
        )
        files, attempts = self._generate(prompt, original_request=self._requests.get(project.name, ""))
        self.workspace.write_files(project, files)
        self.workspace.set_last_project(project)
        self._failures.pop(project.name, None)
        return self._finish_write(project, files, attempts, open_editor)

    def _finish_write(
        self, project: Project, files: Mapping[str, str], attempts: int, open_editor: bool
    ) -> WriteResult:
        opened, note = False, None
        if open_editor:
            try:
                self._editor.open(project.path, project.main_file)
                opened = True
            except EditorError as exc:
                note = str(exc)
        try:
            reqs = tuple(parse_requirements(files.get("requirements.txt", "")))
        except CodeForgeError as exc:
            reqs, note = (), f"{note + ' ' if note else ''}{exc}"
        return WriteResult(
            project=project,
            files=tuple(sorted(files)),
            attempts=attempts,
            opened_in_editor=opened,
            editor_note=note,
            requirements=reqs,
        )

    def _generate(self, prompt: str, *, original_request: str) -> tuple[dict[str, str], int]:
        """Ask the model, validate the result, and let it repair itself if needed."""
        problems: list[str] = []
        for attempt in range(1, self.settings.max_generation_attempts + 1):
            raw = self._llm.generate(SYSTEM_PROMPT, prompt)
            files: dict[str, str] | None = None
            try:
                files = parse_files(
                    raw,
                    max_files=self.settings.max_files,
                    max_file_bytes=self.settings.max_file_bytes,
                )
                problems = self._validate(files)
            except GenerationError as exc:
                problems = [str(exc)]
            if not problems:
                assert files is not None
                return files, attempt
            log.info("Generation attempt %d rejected: %s", attempt, problems)
            prompt = build_repair_prompt(
                files if files is not None else raw[:20_000],
                problems,
                original_request=original_request,
            )
        raise GenerationError(
            f"I couldn't produce clean code after {self.settings.max_generation_attempts} "
            f"attempts. Last problems: {'; '.join(problems[:3])}"
        )

    def _validate(self, files: Mapping[str, str]) -> list[str]:
        problems: list[str] = []
        if "main.py" not in files:
            problems.append("main.py is missing (it is the required entry point).")
        if not any(Path(name).name.startswith("test_") and name.endswith(".py") for name in files):
            problems.append("No pytest file (test_main.py) was provided; tests are mandatory.")
        problems.extend(str(issue) for issue in check_files(files, ruff=self._ruff))
        return problems

    # ---------------------------------------------------------------- executing
    def run(self, project_name: str | None = None, *, stdin_text: str | None = None) -> RunResult:
        """Run ``main.py`` of the project and return its captured result."""
        project = self._resolve(project_name)
        if not project.main_file.is_file():
            raise RunnerError(f"{project.name} has no main.py to run.")

        # Autonomous environment auto-setup if requirements exist but .venv has not been built
        reqs = self.planned_requirements(project.name)
        venv_python = self._venv_python(project)

        # Automatic Windows platform healing: detect curses and install windows-curses
        content = ""
        try:
            content = project.main_file.read_text(encoding="utf-8")
        except Exception:
            pass

        if os.name == "nt" and "curses" in content and not any("windows-curses" in r for r in reqs):
            req_file = project.path / "requirements.txt"
            existing = req_file.read_text(encoding="utf-8") if req_file.is_file() else ""
            req_file.write_text((existing.strip() + "\nwindows-curses>=2.3.0\n").strip() + "\n", encoding="utf-8")
            reqs.append("windows-curses>=2.3.0")
            log.info("[CodeForge] Injected windows-curses for Windows terminal curses app")
            self.setup_environment(project.name)
        elif reqs and not venv_python.exists():
            self.setup_environment(project.name)

        result = self._run(
            [self._python_for(project), "-X", "utf8", "main.py"],
            cwd=project.path,
            timeout_s=self.settings.run_timeout_s,
            max_output_chars=self.settings.max_output_chars,
            stdin_text=stdin_text,
        )
        self._record(project, result)
        return result

    def test(self, project_name: str | None = None) -> RunResult:
        """Run the project's pytest suite and return the captured result."""
        project = self._resolve(project_name)
        python = self._python_for(project)
        probe = self._run(
            [python, "-c", "import pytest"],
            cwd=project.path,
            timeout_s=30,
            max_output_chars=2000,
        )
        if not probe.ok:
            raise RunnerError(
                "pytest isn't installed for this project yet. Ask me to set up the environment."
            )
        result = self._run(
            [python, "-m", "pytest", "-q", "--tb=short", "-p", "no:cacheprovider"],
            cwd=project.path,
            timeout_s=self.settings.test_timeout_s,
            max_output_chars=self.settings.max_output_chars,
        )
        self._record(project, result)
        return result

    def planned_requirements(self, project_name: str | None = None) -> list[str]:
        """Validated third-party packages the project asks for (may be empty)."""
        project = self._resolve(project_name)
        req_file = project.path / "requirements.txt"
        if not req_file.is_file():
            return []
        return parse_requirements(req_file.read_text(encoding="utf-8"))

    def setup_environment(self, project_name: str | None = None) -> list[RunResult]:
        """Create ``.venv`` and install pytest plus the validated requirements.

        Callers must have shown ``planned_requirements()`` to the user first.
        """
        project = self._resolve(project_name)
        requirements = self.planned_requirements(project.name)
        steps: list[RunResult] = []

        venv_python = self._venv_python(project)
        if not venv_python.exists():
            steps.append(self._setup_step([self.settings.python_executable, "-m", "venv", ".venv"], project))
            if not steps[-1].ok:
                return steps

        command = [str(venv_python), "-m", "pip", "install", "--disable-pip-version-check",
                   "--no-input", "pytest"]  # fmt: skip
        if requirements:
            command += ["-r", "requirements.txt"]
        steps.append(self._setup_step(command, project))
        return steps

    def _setup_step(self, command: list[str], project: Project) -> RunResult:
        return self._run(
            command,
            cwd=project.path,
            timeout_s=self.settings.setup_timeout_s,
            max_output_chars=self.settings.max_output_chars,
        )

    # ------------------------------------------------------------------ helpers
    def run_interactive(self, project_name: str | None = None) -> tuple[Project, bool]:
        """Launch the project in a visible, interactive window on the desktop so the user sees the output."""
        project = self._resolve(project_name)
        if not project.main_file.is_file():
            raise RunnerError(f"{project.name} has no main.py to run.")

        reqs = self.planned_requirements(project.name)
        venv_python = self._venv_python(project)

        # Automatic Windows platform healing: detect curses and install windows-curses
        content = ""
        try:
            content = project.main_file.read_text(encoding="utf-8")
        except Exception:
            pass

        if os.name == "nt" and "curses" in content and not any("windows-curses" in r for r in reqs):
            req_file = project.path / "requirements.txt"
            existing = req_file.read_text(encoding="utf-8") if req_file.is_file() else ""
            req_file.write_text((existing.strip() + "\nwindows-curses>=2.3.0\n").strip() + "\n", encoding="utf-8")
            reqs.append("windows-curses>=2.3.0")
            log.info("[CodeForge] Injected windows-curses for Windows terminal curses app")
            self.setup_environment(project.name)
        elif reqs and not venv_python.exists():
            self.setup_environment(project.name)

        python_exe = str(self._python_for(project))
        launched = False

        # 1. Native desktop launcher (instant 0.05s launch, non-blocking)
        if os.name == "nt":
            content = ""
            try:
                content = project.main_file.read_text(encoding="utf-8")
            except Exception:
                pass

            is_gui = any(kw in content for kw in ("tkinter", "pygame", "turtle", "PyQt", "customtkinter"))
            try:
                if is_gui:
                    subprocess.Popen([python_exe, "main.py"], cwd=str(project.path))
                else:
                    cmd = f'start "Bujji: {project.name}" cmd /c "title Bujji: {project.name} & cd /d "{project.path}" & "{python_exe}" main.py & echo. & pause"'
                    subprocess.Popen(cmd, shell=True, cwd=str(project.path))
                launched = True
            except Exception as e:
                log.warning("Native launcher failed: %s, falling back to VS Code bridge", e)

        # 2. VS Code bridge fallback
        if not launched:
            try:
                from copilot.bridge import is_bridge_running, run_task
                if is_bridge_running():
                    p_win = str(project.path).replace("\\", "/")
                    py_win = python_exe.replace("\\", "/")
                    bridge_cmd = f'start cmd.exe /c start "" "{py_win}" "{p_win}/main.py"'
                    run_task(bridge_cmd, cwd=str(project.path))
                    launched = True
            except Exception as e:
                log.warning("VS Code bridge launch attempt failed: %s", e)

        if not launched:
            subprocess.Popen([python_exe, "main.py"], cwd=str(project.path))
            launched = True

        # 3. Focus window after launching
        try:
            from computer.windows_agent import windows_agent
            import time
            time.sleep(0.4)
            windows_agent.focus_window(project.name.replace("_", " "))
        except Exception:
            pass

        return project, launched

    def open_in_editor(self, project_name: str | None = None) -> Project:
        """(Re)open a project in VS Code. Raises ``EditorError`` if VS Code is missing."""
        project = self._resolve(project_name)
        self._editor.open(project.path, project.main_file)
        return project

    def _resolve(self, name: str | None) -> Project:
        if name:
            found = self.workspace.find_project(name)
            if found:
                self.workspace.set_last_project(found)
                return found
            try:
                found = self.workspace.get_project(name)
                self.workspace.set_last_project(found)
                return found
            except WorkspaceError:
                pass

        # Check if active file in VS Code belongs to a workspace project
        try:
            from copilot.bridge import get_active_context, is_bridge_running
            if is_bridge_running():
                ctx = get_active_context()
                file_path = ctx.get("filePath")
                if file_path:
                    p = Path(file_path).resolve()
                    if self.workspace.root in p.parents:
                        rel = p.relative_to(self.workspace.root)
                        proj_name = rel.parts[0]
                        found = self.workspace.get_project(proj_name)
                        self.workspace.set_last_project(found)
                        return found
        except Exception:
            pass

        project = self.workspace.last_project()
        if project is None:
            raise WorkspaceError("There's no project yet. Ask me to write some code first.")
        return project

    def _record(self, project: Project, result: RunResult) -> None:
        if result.ok:
            self._failures.pop(project.name, None)
        else:
            self._failures[project.name] = result

    @staticmethod
    def _venv_python(project: Project) -> Path:
        sub = "Scripts/python.exe" if os.name == "nt" else "bin/python"
        return project.path / ".venv" / sub

    def _python_for(self, project: Project) -> str:
        venv_python = self._venv_python(project)
        if venv_python.exists():
            return str(venv_python)
        exe = self.settings.python_executable
        if exe.lower().endswith("pythonw.exe"):
            return exe[:-5] + ".exe"
        return exe
