"""Strict allowlist pinning approved MCP servers and exact versions (unknown = DENY)."""

from __future__ import annotations

from typing import Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class MCPServerEntry(BaseModel):
    model_config = ConfigDict(frozen=True)

    server_id: str
    pinned_version: str
    allowed_tools: List[str] = Field(default_factory=list)


class MCPAllowlist:
    """Fail-closed allowlist ensuring only pinned third-party MCP servers & tools can run."""

    def __init__(self, entries: Optional[List[MCPServerEntry]] = None) -> None:
        self._entries: Dict[str, MCPServerEntry] = {
            e.server_id.strip().lower(): e for e in (entries or [])
        }

    def check(self, *, server_id: str, version: str, tool_name: str) -> tuple[bool, str]:
        entry = self._entries.get((server_id or "").strip().lower())
        if entry is None:
            return False, f"mcp_server_not_allowlisted:{server_id}"
        if (version or "").strip() != entry.pinned_version.strip():
            return False, f"mcp_version_mismatch:{version}!={entry.pinned_version}"
        if tool_name not in entry.allowed_tools:
            return False, f"mcp_tool_not_allowlisted:{tool_name}"
        return True, "ok"
