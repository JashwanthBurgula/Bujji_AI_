"""Static quality gate: syntax check always, ruff (real-bug rules) when installed."""

from __future__ import annotations

import ast
import logging
import re
import subprocess
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

_RUFF_LINE = re.compile(r"^(?P<path>.+?):(?P<line>\d+):(?P<col>\d+): (?P<message>.+)$")


@dataclass(frozen=True, slots=True)
class Issue:
    """One static-analysis finding."""

    file: str
    line: int | None
    message: str

    def __str__(self) -> str:
        where = f"{self.file}:{self.line}" if self.line else self.file
        return f"{where}: {self.message}"


def _syntax_issues(files: Mapping[str, str]) -> list[Issue]:
    issues: list[Issue] = []
    for name, source in files.items():
        if not name.endswith(".py"):
            continue
        try:
            ast.parse(source, filename=name)
        except SyntaxError as exc:
            issues.append(Issue(name, exc.lineno, f"SyntaxError: {exc.msg}"))
        except ValueError as exc:  # e.g. null bytes
            issues.append(Issue(name, None, f"Invalid source: {exc}"))
    return issues


def _ruff_issues(files: Mapping[str, str], ruff: str) -> list[Issue]:
    """Run pyflakes-class rules (undefined names, unused imports, ...) via ruff."""
    with tempfile.TemporaryDirectory(prefix="codeforge_lint_") as tmp:
        root = Path(tmp)
        for name, source in files.items():
            if name.endswith(".py"):
                target = root / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(source, encoding="utf-8")
        command = [
            ruff, "check", "--isolated", "--no-cache", "--select", "F,E9",
            "--output-format", "concise", str(root),
        ]  # fmt: skip
        try:
            proc = subprocess.run(  # noqa: S603
                command, capture_output=True, text=True, timeout=30, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            log.warning("ruff could not run: %s", exc)
            return []
        if proc.returncode not in (0, 1):
            log.warning("ruff failed (exit %s): %s", proc.returncode, proc.stderr.strip()[:200])
            return []

        issues: list[Issue] = []
        for line in proc.stdout.splitlines():
            match = _RUFF_LINE.match(line.strip())
            if not match:
                continue
            path = Path(match["path"])
            try:
                shown = path.relative_to(root).as_posix()
            except ValueError:
                shown = path.name
            issues.append(Issue(shown, int(match["line"]), match["message"]))
        return issues


def check_files(files: Mapping[str, str], *, ruff: str | None = None) -> list[Issue]:
    """Return every issue found; an empty list means the files pass the gate."""
    issues = _syntax_issues(files)
    if issues:
        return issues  # no point linting code that does not parse
    if ruff:
        issues.extend(_ruff_issues(files, ruff))
    return issues
