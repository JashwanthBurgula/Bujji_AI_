"""MCP Gateway Client: enforces pinned allowlist and wraps ALL tool descriptions/outputs as UntrustedText."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional

from pydantic import BaseModel, ConfigDict

from kernel.adapters.mcp.allowlist import MCPAllowlist
from security.untrusted_text import UntrustedText


class MCPToolCallResult(BaseModel):
    model_config = ConfigDict(frozen=True, arbitrary_types_allowed=True)

    allowed: bool
    server_id: str
    tool_name: str
    output: Optional[UntrustedText] = None
    reason: str = ""


TransportCallFn = Callable[[str, str, Dict[str, Any]], str]


class MCPGatewayClient:
    """Treats every third-party MCP server, description, and response as untrusted."""

    def __init__(
        self,
        *,
        allowlist: MCPAllowlist,
        transport_fn: Optional[TransportCallFn] = None,
    ) -> None:
        self.allowlist = allowlist
        self._transport_fn = transport_fn

    def wrap_tool_description(self, server_id: str, description: str) -> UntrustedText:
        return UntrustedText(description, provenance=f"mcp_desc:{server_id}")

    def call_tool(
        self,
        *,
        server_id: str,
        version: str,
        tool_name: str,
        args: Optional[Dict[str, Any]] = None,
    ) -> MCPToolCallResult:
        ok, reason = self.allowlist.check(server_id=server_id, version=version, tool_name=tool_name)
        if not ok:
            return MCPToolCallResult(allowed=False, server_id=server_id, tool_name=tool_name, reason=reason)
        if self._transport_fn is None:
            return MCPToolCallResult(
                allowed=False,
                server_id=server_id,
                tool_name=tool_name,
                reason="mcp_transport_unconfigured",
            )
        raw = self._transport_fn(server_id, tool_name, dict(args or {}))
        return MCPToolCallResult(
            allowed=True,
            server_id=server_id,
            tool_name=tool_name,
            output=UntrustedText(raw, provenance=f"mcp:{server_id}:{tool_name}"),
            reason="ok",
        )
