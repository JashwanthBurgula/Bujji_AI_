"""
tools/brain_tool.py -- Registers the Bujji SI Core Executive Brain into ToolRouter.

Bridges natural-language voice input to the ExecutiveBrain:
- WhatsApp messaging with Contact Resolution
- ChatGPT browser automation with prompt entry and response verification
- Compound multi-step task planning
- High-level computer control
"""
from __future__ import annotations

import logging
from typing import Optional

from brain.executive_brain import executive_brain
from brain.intent_engine import intent_engine
from brain.task_state import TaskType

logger = logging.getLogger("bujji.brain_tool")

BRAIN_TOOL_KEYWORDS = [
    # WhatsApp & messaging (avoid matching generic conversational "then" or "message")
    r"\b(?:whatsapp|send\s+(?:a\s+)?whatsapp|tell\s+my\s+brother|tell\s+annaya|tell\s+anna)\b",
    r"\b(?:message|text|ping)\s+\w+",
    r"\bsend\s+(?:a\s+)?(?:message|text)\b",
    r"\bsend\s+.+\s+to\s+\w+",
    r"\b(?:voice|video)?\s*call\s+(?:to\s+)?\w+\b",
    r"\bcall\s+.*\b(?:with|on|via)\s+whatsapp\b",
    r"\bwhatsapp\s+call\b",

    # ChatGPT computer automation - matches ANY ChatGPT query
    r"\b(?:chat\s*g?pt|chatgpt|chatsypt|charge\s*g?pt|chargept|chat\s*jpt)\b",

    # Compound multi-step commands only when chaining another action
    r"\b(?:and\s+then|after\s+that)\b.*\b(?:open|launch|send|message|text|call|play|search|close|set|mute)\b",
]


def brain_tool_handler(user_text: str) -> Optional[str]:
    """
    Executes the user request via ExecutiveBrain.
    Returns spoken confirmation (e.g. "Done.") or None if it should fall through to conversational LLM.
    """
    text = user_text.strip()
    logger.info("[BrainTool] Handling request: %r", text)

    try:
        # Short-circuit pure knowledge/conversational queries BEFORE ExecutiveBrain
        # so we never fire a wasted LLM call that gets discarded on line below.
        pre_task = intent_engine.parse(text)
        if pre_task.task_type == TaskType.KNOWLEDGE_QUERY:
            logger.debug("[BrainTool] Pre-check classified %r as knowledge query; falling through", text)
            return None

        reply, task = executive_brain.process_utterance(text, task_override=pre_task)
        if task.task_type == TaskType.KNOWLEDGE_QUERY:
            # Fall through to conversational LLM
            logger.debug("[BrainTool] Query classified as knowledge/conversational, falling through to LLM")
            return None
        return reply
    except Exception as e:
        logger.error("[BrainTool] ExecutiveBrain processing failed: %s", e, exc_info=True)
        return "I encountered an error trying to process that request."
