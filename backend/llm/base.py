"""LLM provider protocol — the rest of Bujji talks only to generate()."""
from __future__ import annotations

from typing import List, Optional, Protocol


class LLMProvider(Protocol):
    provider_name: str
    model: str
    base_url: str

    def generate(
        self,
        user_message: str,
        history: Optional[List[dict]] = None,
        extra_context: str = "",
        tool_result: Optional[str] = None,
        tool_name: Optional[str] = None,
        detected_language: str = "en",
        _override_system: Optional[str] = None,
    ) -> str:
        ...
