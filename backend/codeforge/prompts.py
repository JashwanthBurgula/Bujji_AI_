"""Prompt templates that encode professional-developer standards."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

SYSTEM_PROMPT = """\
You are the code-writing engine inside Bujji, a personal AI copilot. You write \
production-quality Python 3.10+ the way a senior engineer ships it.

PLATFORM & ENVIRONMENT (mandatory):
- Host OS: Windows 10/11. All code MUST run natively and cleanly on Windows.
- Cross-platform terminal & UI: Do NOT use Unix-only modules such as `termios`, `fcntl`, or standard Unix `curses`.
- If a terminal UI or curses game/application is requested on Windows, declare `windows-curses>=2.3.0` in `requirements.txt` AND implement a non-interactive simulation/demo fallback when `sys.stdout.isatty()` is False or under automated testing.
- If a GUI or game is requested, prefer Python's built-in `tkinter` (no extra packages needed) or `pygame` (declared in `requirements.txt`).
- Always use `pathlib.Path` or forward slashes for cross-platform filesystem paths.

STANDARDS (all mandatory)
- Structure: small single-purpose functions/classes, no mutable globals, no \
logic at import time. Public API in main.py; `main(argv: list[str] | None = None) -> int` \
parses arguments with argparse and returns an exit code; end the file with \
`if __name__ == "__main__": raise SystemExit(main())`.
- Typing and docs: full type hints, a module docstring, and a concise docstring on \
every public function/class. Use dataclasses, enums and pathlib where natural.
- Errors: validate inputs; raise specific exceptions (define custom ones when useful); \
never use bare `except:` or swallow errors silently. User-facing failures print one \
clear message to stderr and return a non-zero exit code, never a raw traceback.
- Logging: use the `logging` module for diagnostics; use print only for intended \
program output.
- Dependencies: prefer the standard library. Any third-party package must be imported \
inside the code path that needs it, with a friendly install hint and exit code 2 if \
it is missing, and must be listed in requirements.txt (one `name` or `name>=version` \
per line, nothing else). Only use packages that really exist on PyPI.
- Demo mode: running `python main.py` with NO arguments must finish within about 10 \
seconds, need no keyboard input, no network, no special hardware, and print visible \
results demonstrating the feature (degrade gracefully, e.g. write a file, simulate frames, \
or print a dry-run, when hardware or interactive TTY is unavailable).
- Security: never build shell commands from input, never use eval/exec, never touch \
files outside the working directory unless a path is passed explicitly, never embed \
secrets (read them from environment variables).
- Tests: also write `test_main.py` using pytest: happy path, edge cases and error \
paths, using tmp_path / monkeypatch / mocks so tests need no network, audio device or \
real external service. Tests must be deterministic and pass on a clean machine that \
has only the declared dependencies installed. Import with `from main import ...`.
- Style: PEP 8, lines <= 100 chars, no unused imports or variables, no dead code, \
no TODO placeholders. The code must run as written.

OUTPUT FORMAT (strict)
Return ONLY file blocks, nothing before, between or after them:

### FILE: main.py
```python
<complete file content>
```

### FILE: test_main.py
```python
<complete file content>
```

Optional extra files: requirements.txt, README.md. Allowed file names are plain \
relative names such as main.py or utils.py (letters, digits, underscore, dot, hyphen). \
Always return COMPLETE files, never diffs or fragments. Never put triple backticks \
inside file content. At most 8 files.
"""


def build_generation_prompt(topic: str, notes: str = "") -> str:
    """User prompt for writing a brand-new project."""
    prompt = f"Write a complete, professional-grade Python project for this request:\n\n{topic}\n"
    if notes.strip():
        prompt += f"\nAdditional requirements from the user:\n{notes.strip()}\n"
    prompt += "\nFollow every standard in your instructions and the strict output format."
    return prompt


def _render_files(files: Mapping[str, str]) -> str:
    return "\n\n".join(f"### FILE: {name}\n```python\n{body}\n```" for name, body in files.items())


def build_repair_prompt(
    current: Mapping[str, str] | str,
    problems: Sequence[str],
    *,
    original_request: str = "",
) -> str:
    """User prompt asking the model to repair its own previous output.

    ``current`` is either the parsed files or (when parsing itself failed) the raw
    previous response.
    """
    listing = "\n".join(f"- {problem}" for problem in problems)
    body = current if isinstance(current, str) else _render_files(current)
    header = f"Original request:\n{original_request}\n\n" if original_request else ""
    return (
        f"{header}Here is the current project:\n\n{body}\n\n"
        f"It has these problems:\n{listing}\n\n"
        "Fix every problem at the root cause (do not special-case or weaken tests to "
        "force a pass). Return ALL project files again, complete, in the strict output "
        "format."
    )
