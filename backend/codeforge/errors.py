"""Exception hierarchy for CodeForge.

Every error raised on purpose by this package derives from ``CodeForgeError`` so
callers (e.g. the Bujji orchestrator) can catch one type and speak a friendly
message instead of crashing the voice loop.
"""

from __future__ import annotations


class CodeForgeError(Exception):
    """Base class for all CodeForge errors."""


class ConfigError(CodeForgeError):
    """Invalid or missing configuration."""


class LLMError(CodeForgeError):
    """The language-model backend failed or returned an unusable response."""


class GenerationError(CodeForgeError):
    """The model's output could not be turned into valid, safe project files."""


class WorkspaceError(CodeForgeError):
    """A project or file path was invalid, unsafe, or missing."""


class EditorError(CodeForgeError):
    """VS Code could not be launched."""


class RunnerError(CodeForgeError):
    """A subprocess could not be started or a prerequisite was missing."""
