"""
tools/code_forge_tool.py — Bujji CodeForge Tool

Bridges CodeForge (autonomous professional code writing, execution, testing,
and self-repair) into Bujji's ToolRouter and Voice Loop.

Intents handled:
  • "Bujji, write a code on text to speech" (IntentKind.WRITE)
  • "Bujji, run the code"                  (IntentKind.RUN)
  • "Bujji, test the code"                 (IntentKind.TEST)
  • "Bujji, set up the environment"        (IntentKind.SETUP)
  • "Bujji, confirm install"               (IntentKind.CONFIRM)
  • "Bujji, fix it"                        (IntentKind.FIX — for CodeForge failures)
  • "Bujji, open the project"              (IntentKind.OPEN)
"""
from __future__ import annotations

import logging
import os
import re
from typing import Optional

from codeforge import (
    CodeForge,
    CodeForgeSkill,
    IntentKind,
    LLMClient,
    Settings,
    SkillReply,
    llm_from_env,
    parse_intent,
)

logger = logging.getLogger("bujji.codeforge")

# ─────────────────────────────────────────────────────────────────────────────
# LLM Adapter for Bujji's existing Gemini / GenAI Provider
# ─────────────────────────────────────────────────────────────────────────────
class BujjiGeminiLLMAdapter:
    """Adapts Bujji's existing Gemini provider to CodeForge's LLMClient protocol."""

    def __init__(self, provider=None):
        if provider is None:
            try:
                from llm.factory import create_llm
                self._provider = create_llm()
            except Exception as e:
                logger.warning("[CodeForge] create_llm failed: %s; falling back to direct client", e)
                self._provider = None
        else:
            self._provider = provider

    def generate(self, system: str, user: str) -> str:
        # 1. If google.genai Client is available, call it directly with fast model failover
        if self._provider is not None and hasattr(self._provider, "_client") and self._provider._client:
            from google.genai import types
            primary = getattr(self._provider, "model", None) or os.getenv("BUJJI_GEMINI_MODEL") or os.getenv("LLM_MODEL") or "gemini-3.5-flash-lite"
            models_to_try = [primary]
            for cand in ("gemini-3.5-flash-lite", "gemini-flash-lite-latest", "gemini-3.1-flash-lite"):
                if cand not in models_to_try:
                    models_to_try.append(cand)
            last_exc = None
            for mdl in models_to_try:
                try:
                    resp = self._provider._client.models.generate_content(
                        model=mdl,
                        contents=user,
                        config=types.GenerateContentConfig(
                            system_instruction=system,
                            temperature=0.2,
                        ),
                    )
                    text = (resp.text or "").strip()
                    if text:
                        return text
                except Exception as exc:
                    last_exc = exc
                    logger.warning("[CodeForge] Model %s error (%s); trying next fallback", mdl, exc)
                    continue
            if last_exc is not None:
                logger.warning("[CodeForge] All GenAI models failed (%s); trying provider / env fallback", last_exc)

        # 2. If provider.generate exists, call with _override_system
        if self._provider is not None and hasattr(self._provider, "generate"):
            try:
                return self._provider.generate(user_message=user, _override_system=system)
            except Exception as exc:
                logger.warning("[CodeForge] provider.generate failed: %s; trying env fallback", exc)

        # 3. Direct fallback via codeforge.llm.llm_from_env
        fallback = llm_from_env()
        return fallback.generate(system, user)


def get_codeforge_llm() -> LLMClient:
    """Instantiate the best available LLMClient for CodeForge."""
    # Check if BUJJI_LLM is explicitly set to ollama
    if os.getenv("BUJJI_LLM", "").lower() == "ollama":
        return llm_from_env()

    # Otherwise prefer Bujji's configured Gemini provider
    api_key = os.getenv("GEMINI_API_KEY", "")
    if api_key:
        try:
            return BujjiGeminiLLMAdapter()
        except Exception as exc:
            logger.warning("[CodeForge] Adapter init failed: %s; using llm_from_env", exc)

    return llm_from_env()


# ─────────────────────────────────────────────────────────────────────────────
# Session State (Keep exactly one CodeForgeSkill per session)
# ─────────────────────────────────────────────────────────────────────────────
_skill_instance: Optional[CodeForgeSkill] = None


def get_codeforge_skill() -> CodeForgeSkill:
    """Return the active CodeForgeSkill singleton for the session."""
    global _skill_instance
    if _skill_instance is None:
        settings = Settings.from_env()
        llm = get_codeforge_llm()
        forge = CodeForge(llm=llm, settings=settings)
        _skill_instance = CodeForgeSkill(forge)
        logger.info("[CodeForge] Initialized CodeForgeSkill (workspace=%s)", settings.workspace_root)
    return _skill_instance


def reset_codeforge_skill(skill: Optional[CodeForgeSkill] = None) -> None:
    """Reset or inject the CodeForgeSkill singleton (used for testing)."""
    global _skill_instance
    _skill_instance = skill


def has_codeforge_failure() -> bool:
    """Check if CodeForge has an active recorded failure waiting for repair."""
    global _skill_instance
    if _skill_instance is None:
        return False
    project = _skill_instance._forge.workspace.last_project()
    if project is None:
        return False
    return project.name in _skill_instance._forge._failures


# ─────────────────────────────────────────────────────────────────────────────
# Tool Router Handler
# ─────────────────────────────────────────────────────────────────────────────
def code_forge_handler(user_text: str) -> Optional[str]:
    """
    Main handler for CodeForge tool in Bujji's ToolRouter.
    Executes CodeForgeSkill and returns spoken speech for TTS.
    """
    intent = parse_intent(user_text)
    if intent.kind == IntentKind.UNKNOWN:
        return None

    # CRITICAL: "fix the code" should stay with the existing copilot fixer
    # unless CodeForge itself generated a project that failed during run/test!
    if intent.kind == IntentKind.FIX and not has_codeforge_failure():
        logger.debug("[CodeForge] No active CodeForge failure; deferring FIX intent to copilot_tool.")
        return None

    # "open file ..." or specific workspace project belongs to copilot_tool
    if intent.kind == IntentKind.OPEN and re.search(r"\bopen\s+file\b", user_text, re.IGNORECASE):
        return None

    skill = get_codeforge_skill()
    logger.info("[CodeForge] Dispatching intent '%s' (topic=%r)", intent.kind.value, intent.topic)

    reply: SkillReply = skill.handle(user_text)

    # Output detailed report to terminal / log for the user to see
    if reply.details:
        print(f"\n  [CodeForge Report]\n{reply.details}\n")
        logger.info("[CodeForge Details] %s: %s", reply.intent.value, reply.details.replace("\n", " | "))

    return reply.speech


# ─────────────────────────────────────────────────────────────────────────────
# Keywords for ToolRouter Registration
# ─────────────────────────────────────────────────────────────────────────────
CODE_FORGE_KEYWORDS = [
    # 1. Write / create code intents (avoid stealing "open VS Code app" via "Code" + "app")
    r"(?:\b(?:write|create|make|build|generate|develop)\b|^\s*(?:(?:hey\s+)?bujji[,\s]+)?(?:please\s+)?code\b).*(?:\b(?:code|program|script|app|tool|project|function|bot|cli)\b)",
    # 2. Run / execute generated code
    r"\b(?:run|execute|start|launch)\s+(?:the\s+|this\s+|that\s+|my\s+)?(?:code|program|script|project|app|it|game)\b",
    r"\b(?:run|execute|start|launch|play)\b.*(?:snake|game|code|project|program|script)\b",
    # 3. Test generated code
    r"\b(?:test|check)\s+(?:the\s+|this\s+|that\s+|my\s+)?(?:code|program|script|project|app|it)\b",
    r"\brun\s+(?:the\s+|all\s+|my\s+)?(?:tests?|test cases)\b",
    r"^test\s+it$",
    # 4. Setup venv / dependencies
    r"\b(?:set\s*up|prepare|create)\b.*\b(?:environment|env|venv)\b",
    r"\binstall\b.*\b(?:dependencies|requirements|packages)\b",
    # 5. Confirm install
    r"^(?:yes[ ,]*)?(?:confirm(?:\s+install(?:ation)?)?|go ahead|proceed)$",
    # 6. Open CodeForge project in VS Code (without stealing generic "Open VS Code")
    r"\bopen\s+(?:the\s+|this\s+|that\s+|my\s+)?(?:project|codeforge)\b",
    r"\bopen\s+(?:the\s+|this\s+|that\s+|my\s+)?(?:project|code|it)\s+in\s+(?:vs\s*code|vscode|visual\s+studio\s+code)\b",
    # 7. Fix (checked dynamically in handler)
    r"\b(?:fix|repair|debug)\b\s+(?:(?:the\s+|this\s+|that\s+|my\s+)?(?:code|error|bug|problem|program|script|project)|it)\b",
]
