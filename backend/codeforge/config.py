"""Runtime settings for CodeForge."""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConfigError


@dataclass(frozen=True, slots=True)
class Settings:
    """Immutable configuration. Build with ``Settings.from_env()`` in production."""

    workspace_root: Path = field(default_factory=lambda: Path.home() / "BujjiProjects")
    editor_command: str = "code"
    run_timeout_s: float = 30.0
    test_timeout_s: float = 90.0
    setup_timeout_s: float = 600.0
    max_output_chars: int = 20_000
    max_generation_attempts: int = 3
    max_files: int = 8
    max_file_bytes: int = 200_000
    python_executable: str = sys.executable

    def __post_init__(self) -> None:
        positive = {
            "run_timeout_s": self.run_timeout_s,
            "test_timeout_s": self.test_timeout_s,
            "setup_timeout_s": self.setup_timeout_s,
            "max_output_chars": self.max_output_chars,
            "max_generation_attempts": self.max_generation_attempts,
            "max_files": self.max_files,
            "max_file_bytes": self.max_file_bytes,
        }
        for name, value in positive.items():
            if value <= 0:
                raise ConfigError(f"{name} must be positive, got {value!r}")
        if not self.editor_command.strip():
            raise ConfigError("editor_command must not be empty")

    @classmethod
    def from_env(cls, environ: Mapping[str, str] | None = None) -> Settings:
        """Read overrides from ``BUJJI_*`` environment variables."""
        env = os.environ if environ is None else environ
        kwargs: dict[str, object] = {}
        if root := env.get("BUJJI_WORKSPACE"):
            kwargs["workspace_root"] = Path(root).expanduser()
        if editor := env.get("BUJJI_EDITOR"):
            kwargs["editor_command"] = editor
        for key, attr in (
            ("BUJJI_RUN_TIMEOUT", "run_timeout_s"),
            ("BUJJI_TEST_TIMEOUT", "test_timeout_s"),
        ):
            if raw := env.get(key):
                try:
                    kwargs[attr] = float(raw)
                except ValueError as exc:
                    raise ConfigError(f"{key} must be a number, got {raw!r}") from exc
        return cls(**kwargs)  # type: ignore[arg-type]
