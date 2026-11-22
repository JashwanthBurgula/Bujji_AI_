"""
backend/security/untrusted_text.py -- Provenance tracking and indirect prompt injection mitigation.

Wraps all textual data extracted from untrusted external sources (web pages, DOM text, external files)
as a non-string container so that the StructuredToolRegistry and PermissionPolicy can identify and
prevent hostile page text from being passed as arguments to MODERATE or HIGH_IMPACT tools (ADR-004).

Design & Guarantees:
- Does NOT subclass `str` to avoid implicit string coercion and taint-stripping operations.
- Direct string operations (slicing, concat) fail fast with TypeError.
- String interpolation (__str__, __format__, __repr__) emits only safe placeholders
  (e.g., '[untrusted text, N chars]') to prevent sensitive/hostile page leakage in logs.
- Underlying text can only be accessed via explicit, audited accessors:
  - reveal_for_display(): for authorized UI/operator presentation.
  - as_llm_data(): for authorized LLM prompt construction under structured prompt boundaries.
- Authorized callers are enforced via a source-scan test.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Set, Tuple


@dataclass(frozen=True)
class UntrustedText:
    """
    Non-string wrapper for untrusted text originating from external sources.
    Prevents implicit string coercion and taint loss under string manipulation.
    """
    value: str
    provenance: str = "web_page"

    def __init__(self, value: str, provenance: Optional[str] = None, source: Optional[str] = None) -> None:
        object.__setattr__(self, "value", str(value) if value is not None else "")
        prov = provenance or source or "web_page"
        object.__setattr__(self, "provenance", str(prov))

    @property
    def source(self) -> str:
        """Alias for provenance for backward compatibility."""
        return self.provenance

    @property
    def char_count(self) -> int:
        return len(self.value)

    def __len__(self) -> int:
        return len(self.value)

    def __str__(self) -> str:
        return f"[untrusted text, {len(self.value)} chars]"

    def __repr__(self) -> str:
        return f"UntrustedText([untrusted text, {len(self.value)} chars], provenance={self.provenance!r})"

    def __format__(self, format_spec: str) -> str:
        return f"[untrusted text, {len(self.value)} chars]"

    def __eq__(self, other: Any) -> bool:
        if isinstance(other, UntrustedText):
            return self.value == other.value and self.provenance == other.provenance
        return False

    def __hash__(self) -> int:
        return hash((self.value, self.provenance))

    @classmethod
    def __get_pydantic_core_schema__(cls, source_type: Any, handler: Any) -> Any:
        try:
            from pydantic_core import core_schema
            return core_schema.is_instance_schema(cls)
        except ImportError:
            return None

    def reveal_for_display(self) -> str:
        """
        Explicit accessor for authorized display/operator presentation ONLY.
        WARNING: Revealing the raw string loses the wrapper-level taint tracking.
        """
        return self.value

    def as_llm_data(self) -> str:
        """
        Explicit accessor for authorized LLM context inclusion ONLY.
        WARNING: Revealing the raw string loses the wrapper-level taint tracking.
        """
        return self.value


def is_untrusted_text(val: Any) -> bool:
    """
    Recursively inspects an object (UntrustedText, list, tuple, set, dict, or Pydantic model)
    and returns True if any contained value is an UntrustedText instance or flagged as untrusted.
    """
    if isinstance(val, UntrustedText):
        return True
    if getattr(val, "_is_untrusted", False) or getattr(val, "source", None) == "web_page":
        return True

    if isinstance(val, (list, tuple, set, frozenset)):
        return any(is_untrusted_text(item) for item in val)

    if isinstance(val, dict):
        return any(is_untrusted_text(k) or is_untrusted_text(v) for k, v in val.items())

    if hasattr(val, "__dict__") and not isinstance(val, type):
        # Inspect dataclass or Pydantic model fields
        return any(is_untrusted_text(v) for k, v in val.__dict__.items() if not k.startswith("_"))

    return False


def wrap_untrusted(val: Any, source: str = "web_page") -> Any:
    """Convenience helper to wrap strings in UntrustedText."""
    if isinstance(val, str):
        return UntrustedText(val, source=source)
    if isinstance(val, list):
        return [wrap_untrusted(x, source=source) for x in val]
    if isinstance(val, dict):
        return {k: wrap_untrusted(v, source=source) for k, v in val.items()}
    return val
