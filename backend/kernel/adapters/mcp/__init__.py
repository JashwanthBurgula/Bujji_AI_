"""MCP plugin gateway with pinned server allowlist and untrusted-output tainting (spec 2026-07-28)."""

from kernel.adapters.mcp.allowlist import MCPAllowlist, MCPServerEntry
from kernel.adapters.mcp.client import MCPGatewayClient, MCPToolCallResult

__all__ = [
    "MCPAllowlist",
    "MCPGatewayClient",
    "MCPServerEntry",
    "MCPToolCallResult",
]
