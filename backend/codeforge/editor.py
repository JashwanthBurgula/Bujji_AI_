"""Launch VS Code on a generated project."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .errors import EditorError

_WINDOWS_DETACHED = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP


class VSCodeLauncher:
    """Opens a project folder and file in VS Code via its ``code`` command-line launcher.

    ``which`` and ``popen`` are injectable so tests never start a real editor.
    """

    def __init__(
        self,
        command: str = "code",
        *,
        which: Callable[[str], str | None] = shutil.which,
        popen: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        self._command = command
        self._which = which
        self._popen = popen

    def executable(self) -> str | None:
        """Absolute path of the launcher, or ``None`` if VS Code's CLI is not on PATH."""
        return self._which(self._command)

    def open(self, folder: Path, file: Path | None = None) -> None:
        """Open ``folder`` (and ``file`` inside it) in VS Code without blocking."""
        exe = self.executable()
        if exe is None:
            raise EditorError(
                f"Could not find '{self._command}' on PATH. In VS Code run the command "
                "'Shell Command: Install code command in PATH' (macOS) or reinstall with "
                "'Add to PATH' ticked (Windows)."
            )
        args = [exe, "--reuse-window", str(folder)]
        if file is not None:
            args.append(str(file))

        kwargs: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if os.name == "nt":
            kwargs["creationflags"] = _WINDOWS_DETACHED
        else:
            kwargs["start_new_session"] = True
        try:
            self._popen(args, **kwargs)
        except OSError as exc:
            raise EditorError(f"Failed to launch VS Code: {exc}") from exc
