import sys
import time
from pathlib import Path

import pytest

from codeforge.errors import RunnerError
from codeforge.runner import run_process


def run(code: str, tmp_path: Path, **kwargs: object):
    return run_process(
        [sys.executable, "-c", code],
        cwd=tmp_path,
        timeout_s=kwargs.pop("timeout_s", 10),  # type: ignore[arg-type]
        max_output_chars=kwargs.pop("max_output_chars", 10_000),  # type: ignore[arg-type]
        **kwargs,  # type: ignore[arg-type]
    )


def test_captures_stdout_and_exit_code(tmp_path: Path) -> None:
    result = run("print('hi')", tmp_path)
    assert result.ok and result.stdout.strip() == "hi" and result.returncode == 0


def test_failure_exposes_last_error_line(tmp_path: Path) -> None:
    result = run("raise ValueError('boom')", tmp_path)
    assert not result.ok
    assert result.last_error_line() == "ValueError: boom"
    assert "exit code 1" in result.report()


def test_timeout_kills_process_and_grandchildren(tmp_path: Path) -> None:
    marker = tmp_path / "grandchild_alive.txt"
    marker_posix = marker.as_posix()
    code = (
        "import subprocess, sys, time\n"
        f"subprocess.Popen([sys.executable, '-c', \"import time, pathlib; time.sleep(3); "
        f"pathlib.Path('{marker_posix}').write_text('alive')\"])\n"
        "time.sleep(60)\n"
    )
    started = time.monotonic()
    result = run(code, tmp_path, timeout_s=1)
    assert result.timed_out and not result.ok
    assert time.monotonic() - started < 10
    time.sleep(3.5)
    assert not marker.exists(), "grandchild survived the timeout"


def test_environment_is_scrubbed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "super-secret")
    result = run("import os; print(os.environ.get('GEMINI_API_KEY', 'absent'))", tmp_path)
    assert result.stdout.strip() == "absent"


def test_stdin_is_closed_so_input_fails_fast(tmp_path: Path) -> None:
    result = run("input('name? ')", tmp_path)
    assert not result.ok and "EOFError" in result.stderr


def test_stdin_text_is_delivered_when_given(tmp_path: Path) -> None:
    result = run("print(input().upper())", tmp_path, stdin_text="bujji\n")
    assert result.stdout.strip() == "BUJJI"


def test_long_output_is_clipped_keeping_head_and_tail(tmp_path: Path) -> None:
    result = run("print('HEAD' + 'x' * 50000 + 'TAIL')", tmp_path, max_output_chars=200)
    assert result.truncated
    assert result.stdout.startswith("HEAD") and result.stdout.strip().endswith("TAIL")
    assert "omitted" in result.stdout and len(result.stdout) < 400


def test_missing_executable_raises_runner_error(tmp_path: Path) -> None:
    with pytest.raises(RunnerError):
        run_process(["definitely-not-a-real-binary"], cwd=tmp_path, timeout_s=1, max_output_chars=10)
