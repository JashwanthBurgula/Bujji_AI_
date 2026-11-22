"""
backend/intent/structured_parser.py -- Structured Intent Parser (Ollama Primary).

Evaluates user utterances against tool schemas to produce structured JSON intents.
Ollama is the primary local provider. The Gemini backend is allowed ONLY when
`cloud_intent_parsing=True` (default False in code). Otherwise returns MODEL_UNAVAILABLE
or graceful fallback without crashing.
Strict privacy: Only the utterance and tool schemas are sent to LLMs; contacts and
memory context are completely excluded.
"""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field

from core.errors import ErrorCode, ModelUnavailableError, InvalidArgumentsError

logger = logging.getLogger(__name__)

INTENT_SYSTEM_PROMPT = """You are Bujji's structured intent classifier.
Analyze the user's spoken command and select the matching tool from the available tools schema.
Output ONLY a JSON object with this exact structure:
{
  "tool_name": "<name of tool or 'fallback'>",
  "action": "<action identifier>",
  "parameters": { ... },
  "confidence": <float between 0.0 and 1.0>
}
Do not include explanations or markdown outside the JSON block."""


class StructuredIntentSchema(BaseModel):
    """Pydantic validation schema for structured intent LLM outputs."""
    tool_name: str
    action: str
    parameters: Dict[str, Any] = Field(default_factory=dict)
    confidence: float = 0.0


@dataclass
class StructuredIntentResult:
    tool_name: str
    action: str
    parameters: Dict[str, Any] = field(default_factory=dict)
    confidence: float = 0.0
    provider_used: str = "none"
    raw_response: str = ""


class StructuredIntentParser:
    """
    Parses unstructured spoken utterances into structured intents using local Ollama.
    Falls back to cloud Gemini ONLY if cloud_intent_parsing is explicitly True.
    """

    def __init__(
        self,
        cloud_intent_parsing: bool = False,
        ollama_model: str = "qwen2.5:7b",
        ollama_host: str = "http://localhost:11434",
    ) -> None:
        self.cloud_intent_parsing = cloud_intent_parsing or (
            os.environ.get("BUJJI_CLOUD_INTENT_PARSING", "false").lower() in ("true", "1")
        )
        self.ollama_model = ollama_model
        self.ollama_host = ollama_host

    @staticmethod
    def format_prompt_payload(utterance: str, tool_schemas: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Constructs the payload sent to the LLM.
        Guarantees that ONLY the utterance and schemas are included.
        Zero contacts, phone numbers, or long-term memories exist in this payload.
        """
        return {
            "system_prompt": INTENT_SYSTEM_PROMPT,
            "tool_schemas": tool_schemas,
            "utterance": utterance,
        }

    def _call_ollama(self, utterance: str, tool_schemas: List[Dict[str, Any]]) -> str:
        """Invokes local Ollama endpoint."""
        try:
            import urllib.request
            import urllib.error

            payload = {
                "model": self.ollama_model,
                "prompt": f"Available tools:\n{json.dumps(tool_schemas, indent=2)}\n\nUser command: '{utterance}'\nOutput JSON:",
                "system": INTENT_SYSTEM_PROMPT,
                "stream": False,
                "options": {
                    "temperature": 0.0,
                    "num_ctx": 2048,
                },
            }
            req = urllib.request.Request(
                f"{self.ollama_host}/api/generate",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("response", "")
        except Exception as e:
            logger.info("Local Ollama intent parsing failed or offline: %s", e)
            raise ModelUnavailableError(f"Ollama offline: {e}")

    def _call_gemini(self, utterance: str, tool_schemas: List[Dict[str, Any]]) -> str:
        """Invokes Google Gemini API if cloud_intent_parsing is enabled."""
        if not self.cloud_intent_parsing:
            raise ModelUnavailableError("Cloud intent parsing is disabled (cloud_intent_parsing=False).")

        from llm.gemini import GeminiLLM
        gemini = GeminiLLM()
        prompt = (
            f"Available tools:\n{json.dumps(tool_schemas, indent=2)}\n\n"
            f"User command: '{utterance}'\n"
            "Return JSON matching the schema."
        )
        return gemini.generate(
            user_message=prompt,
            system_prompt=INTENT_SYSTEM_PROMPT,
        )

    def _invoke_llm(self, utterance: str, schemas: List[Dict[str, Any]]) -> tuple[str, str]:
        """Invokes LLM according to provider policy (Ollama -> Gemini fallback)."""
        provider_used = "ollama"
        try:
            raw_output = self._call_ollama(utterance, schemas)
            return raw_output, provider_used
        except ModelUnavailableError:
            if self.cloud_intent_parsing:
                logger.info("Falling back to Gemini for intent parsing (cloud_intent_parsing=True)")
                raw_output = self._call_gemini(utterance, schemas)
                return raw_output, "gemini"
            else:
                logger.warning("Intent parsing failed: Ollama offline and cloud_intent_parsing=False")
                raise ModelUnavailableError(
                    "Local intent parser is offline and cloud_intent_parsing is disabled."
                )

    def _validate_and_extract(self, raw_output: str, provider_used: str) -> Optional[StructuredIntentResult]:
        """Extracts and validates JSON output against StructuredIntentSchema."""
        try:
            match = re.search(r'\{.*\}', raw_output, re.DOTALL)
            json_str = match.group(0) if match else raw_output
            data = json.loads(json_str)
            parsed = StructuredIntentSchema(**data)
            return StructuredIntentResult(
                tool_name=parsed.tool_name,
                action=parsed.action,
                parameters=parsed.parameters,
                confidence=float(parsed.confidence),
                provider_used=provider_used,
                raw_response=raw_output,
            )
        except Exception as e:
            logger.warning("Intent validation error on output %r: %s", raw_output[:80], e)
            return None

    def parse(
        self,
        utterance: str,
        tool_schemas: Optional[List[Dict[str, Any]]] = None,
        raise_on_unavailable: bool = True,
    ) -> StructuredIntentResult:
        """
        Parses the utterance into a structured intent with retry-once logic.
        1. Tries local Ollama.
        2. If Ollama fails, checks `cloud_intent_parsing`.
        3. If True, calls Gemini. If False, raises ModelUnavailableError (or falls back if not raise_on_unavailable).
        4. Validates output against Pydantic schema; retries once on invalid JSON/schema mismatch.
        """
        if not utterance or not utterance.strip():
            raise InvalidArgumentsError("Utterance is empty.")

        schemas = tool_schemas or []
        provider_used = "none"

        try:
            raw_output, provider_used = self._invoke_llm(utterance, schemas)
        except ModelUnavailableError as e:
            if raise_on_unavailable:
                raise
            return StructuredIntentResult(
                tool_name="fallback",
                action="unavailable",
                parameters={},
                confidence=0.0,
                provider_used="none",
                raw_response=str(e),
            )

        # Attempt 1: Validation
        result = self._validate_and_extract(raw_output, provider_used)
        if result is not None:
            return result

        # Attempt 2: Retry once on schema mismatch or malformed JSON
        logger.info("Retrying structured intent extraction once...")
        try:
            raw_retry, provider_used = self._invoke_llm(utterance, schemas)
            retry_res = self._validate_and_extract(raw_retry, provider_used)
            if retry_res is not None:
                return retry_res
            raw_output = raw_retry
        except Exception as retry_err:
            logger.warning("Retry invocation failed: %s", retry_err)

        # Fail safe
        return StructuredIntentResult(
            tool_name="fallback",
            action="unparsed",
            parameters={},
            confidence=0.0,
            provider_used=provider_used,
            raw_response=raw_output,
        )
