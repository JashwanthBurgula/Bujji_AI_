"""CodeForge: Bujji's professional code-writing copilot."""

from .config import Settings
from .errors import (
    CodeForgeError,
    ConfigError,
    EditorError,
    GenerationError,
    LLMError,
    RunnerError,
    WorkspaceError,
)
from .forge import CodeForge, WriteResult
from .intents import Intent, IntentKind, parse_intent
from .llm import GeminiClient, LLMClient, OllamaClient, llm_from_env
from .runner import RunResult
from .skill import CodeForgeSkill, SkillReply

__all__ = [
    "CodeForge",
    "CodeForgeError",
    "CodeForgeSkill",
    "ConfigError",
    "EditorError",
    "GeminiClient",
    "GenerationError",
    "Intent",
    "IntentKind",
    "LLMClient",
    "LLMError",
    "OllamaClient",
    "RunResult",
    "RunnerError",
    "Settings",
    "SkillReply",
    "WorkspaceError",
    "WriteResult",
    "llm_from_env",
    "parse_intent",
]

__version__ = "0.1.0"
