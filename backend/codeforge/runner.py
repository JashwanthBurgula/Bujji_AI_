"""Run generated code safely-ish: no shell, timeout, scrubbed environment, capped output.

IMPORTANT: this is *containment hygiene*, not a sandbox. Generated code still runs
with your user's file and network permissions. See README for the threat model.
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

from .errors import RunnerError

# Only these variables reach the child process, so API keys such as GEMINI_API_KEY
# in Bujji's own environment are never visible to generated code.
_ENV_ALLOWLIST = (
    "PATH", "SYSTEMROOT", "SYSTEMDRIVE", "COMSPEC", "PATHEXT", "WINDIR",
    "TEMP", "TMP", "TMPDIR", "LANG", "LC_ALL", "HOME", "USERPROFILE",
    "APPDATA", "LOCALAPPDATA", "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS", "PULSE_SERVER",
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
    "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class RunResult:
    """Outcome of one subprocess execution."""

    command: tuple[str, ...]
    returncode: int | None
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool = False
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def last_error_line(self) -> str:
        """Most informative single line of stderr (e.g. the exception message)."""
        for line in reversed(self.stderr.strip().splitlines()):
            if line.strip():
                return line.strip()
        return ""

    def report(self, limit: int = 6000) -> str:
        """Compact text block describing the run, for humans and for repair prompts."""
        status = "TIMED OUT" if self.timed_out else f"exit code {self.returncode}"
        text = (
            f"Command: {' '.join(self.command)}\nResult: {status} after {self.duration_s:.1f}s\n"
            f"--- stdout ---\n{self.stdout.strip()}\n--- stderr ---\n{self.stderr.strip()}"
        )
        return _clip(text, limit)


def _clip(text: str, limit: int) -> str:
    """Keep the head and tail of long text so both the start and the traceback survive."""
    if len(text) <= limit:
        return text
    half = limit // 2
    return f"{text[:half]}\n...[{len(text) - limit} characters omitted]...\n{text[-half:]}"


def _clean_env() -> dict[str, str]:
    env = {key: os.environ[key] for key in _ENV_ALLOWLIST if key in os.environ}
    env.update(PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", PYTHONUNBUFFERED="1")
    return env


def _kill_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate the child *and* anything it spawned."""
    try:
        if os.name == "nt":
            subprocess.run(  # noqa: S603
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],  # noqa: S607
                capture_output=True,
                check=False,
            )
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except OSError:  # includes ProcessLookupError and PermissionError
        pass
    with contextlib.suppress(OSError):
        proc.kill()


def run_process(
    args: Sequence[str],
    *,
    cwd: Path,
    timeout_s: float,
    max_output_chars: int,
    stdin_text: str | None = None,
    extra_env: Mapping[str, str] | None = None,
) -> RunResult:
    """Run ``args`` (never through a shell) and capture its output.

    stdin is closed by default, so a program that calls ``input()`` fails fast with
    ``EOFError`` instead of hanging the voice session.
    """
    env = _clean_env()
    if extra_env:
        env.update(extra_env)
    kwargs: dict[str, object] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True

    started = time.monotonic()
    try:
        proc = subprocess.Popen(  # noqa: S603
            list(args),
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE if stdin_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **kwargs,  # type: ignore[arg-type]
        )
    except OSError as exc:
        raise RunnerError(f"Could not start {args[0]!r}: {exc}") from exc

    timed_out = False
    try:
        stdout, stderr = proc.communicate(input=stdin_text, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_tree(proc)
        try:
            stdout, stderr = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            stdout, stderr = "", "(output lost: process did not release its pipes)"

    truncated = len(stdout) > max_output_chars or len(stderr) > max_output_chars
    return RunResult(
        command=tuple(args),
        returncode=proc.returncode,
        stdout=_clip(stdout, max_output_chars),
        stderr=_clip(stderr, max_output_chars),
        duration_s=time.monotonic() - started,
        timed_out=timed_out,
        truncated=truncated,
    )
