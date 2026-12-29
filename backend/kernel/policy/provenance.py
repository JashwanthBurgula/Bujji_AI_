"""Provenance and workspace-boundary checks reusing security.untrusted_text."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, List, Mapping, Sequence

from kernel.contracts.plan import UNTRUSTED_SOURCES, Value
from security.untrusted_text import is_untrusted_text

_SENSITIVE_ARG_KEYS = frozenset({
    "recipient", "to", "contact", "phone", "email", "url", "href", "path",
    "file", "file_path", "target", "command", "cmd", "script", "args",
})


@dataclass(frozen=True)
class ProvenanceReport:
    has_untrusted: bool
    untrusted_keys: List[str]
    sensitive_untrusted_keys: List[str]
    sources: List[str]


def inspect_provenance(args: Mapping[str, Any]) -> ProvenanceReport:
    """Inspect arguments for untrusted provenance via Value.source and UntrustedText."""
    untrusted_keys: List[str] = []
    sensitive_keys: List[str] = []
    sources: List[str] = []

    for raw_k, val in (args or {}).items():
        key = str(raw_k).lower()
        found_untrusted = False
        if isinstance(val, Value):
            if val.source in UNTRUSTED_SOURCES:
                found_untrusted = True
                if val.source not in sources:
                    sources.append(val.source)
        elif is_untrusted_text(val):
            found_untrusted = True
            prov = getattr(val, "provenance", "web_page")
            if prov not in sources:
                sources.append(str(prov))

        if found_untrusted:
            untrusted_keys.append(str(raw_k))
            if key in _SENSITIVE_ARG_KEYS or any(s in key for s in ("recipient", "url", "path", "cmd", "command")):
                sensitive_keys.append(str(raw_k))

    return ProvenanceReport(
        has_untrusted=bool(untrusted_keys),
        untrusted_keys=untrusted_keys,
        sensitive_untrusted_keys=sensitive_keys,
        sources=sources,
    )


def is_path_within_workspaces(candidate: str, trusted_workspaces: Sequence[str]) -> bool:
    """True only when resolved path stays strictly inside one of the trusted workspace roots."""
    if not candidate or not trusted_workspaces:
        return False
    try:
        resolved = Path(candidate).expanduser().resolve()
    except Exception:
        return False

    for root_raw in trusted_workspaces:
        try:
            root = Path(root_raw).expanduser().resolve()
            if resolved == root or root in resolved.parents:
                return True
        except Exception:
            continue
    return False
