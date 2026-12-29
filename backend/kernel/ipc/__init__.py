"""Authenticated localhost-only IPC for Voice Core <-> Agent Kernel."""

from kernel.ipc.auth import generate_ipc_token, verify_token
from kernel.ipc.protocol import IPCRequest, IPCResponse, PROTOCOL_VERSION
from kernel.ipc.server import KernelIPCServer

__all__ = [
    "IPCRequest",
    "IPCResponse",
    "KernelIPCServer",
    "PROTOCOL_VERSION",
    "generate_ipc_token",
    "verify_token",
]
