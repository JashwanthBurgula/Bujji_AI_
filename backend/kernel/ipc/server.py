"""Loopback-only authenticated asyncio TCP JSON-line server for the Agent Kernel."""

from __future__ import annotations

import asyncio
import json
import logging
from typing import Callable, Dict, Optional

from kernel.ipc.auth import verify_token
from kernel.ipc.protocol import IPCRequest, IPCResponse, MAX_MESSAGE_BYTES, PROTOCOL_VERSION

logger = logging.getLogger("bujji.kernel.ipc.server")

HandlerFn = Callable[[IPCRequest], Dict[str, object]]


class KernelIPCServer:
    """Binds strictly to 127.0.0.1 and authenticates every request with a bearer token."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = 8771,
        token: str,
        handlers: Dict[str, HandlerFn],
        max_message_bytes: int = MAX_MESSAGE_BYTES,
    ) -> None:
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise ValueError(f"Kernel IPC must bind loopback only, refusing host={host!r}")
        if not token:
            raise ValueError("Kernel IPC requires a non-empty per-launch bearer token")
        self.host = host
        self.port = port
        self._token = token
        self._handlers = dict(handlers)
        self._max_bytes = max_message_bytes
        self._server: Optional[asyncio.AbstractServer] = None

    @property
    def bound_port(self) -> int:
        if self._server and self._server.sockets:
            return int(self._server.sockets[0].getsockname()[1])
        return self.port

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._handle_connection,
            host=self.host,
            port=self.port,
            limit=self._max_bytes,
        )
        logger.info("[KernelIPC] Listening on %s:%d (auth=token, v=%d)", self.host, self.bound_port, PROTOCOL_VERSION)

    async def stop(self) -> None:
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def _handle_connection(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            raw = await asyncio.wait_for(reader.readline(), timeout=5.0)
            if not raw:
                return
            if len(raw) > self._max_bytes:
                resp = IPCResponse(ok=False, error="message_too_large")
            else:
                resp = self._dispatch_raw(raw)
            writer.write((resp.model_dump_json() + "\n").encode("utf-8"))
            await writer.drain()
        except asyncio.TimeoutError:
            try:
                writer.write((IPCResponse(ok=False, error="read_timeout").model_dump_json() + "\n").encode("utf-8"))
                await writer.drain()
            except Exception:
                pass
        except Exception as exc:
            logger.warning("[KernelIPC] Connection error: %s", exc)
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    def _dispatch_raw(self, raw: bytes) -> IPCResponse:
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            return IPCResponse(ok=False, error="invalid_json")

        try:
            req = IPCRequest.model_validate(data)
        except Exception:
            req_id = str(data.get("request_id", "")) if isinstance(data, dict) else ""
            return IPCResponse(request_id=req_id, ok=False, error="invalid_envelope")

        if req.v != PROTOCOL_VERSION:
            return IPCResponse(request_id=req.request_id, ok=False, error="unsupported_protocol_version")

        if not verify_token(self._token, req.token):
            logger.warning("[KernelIPC] Rejected unauthorized request op=%s id=%s", req.op, req.request_id)
            return IPCResponse(request_id=req.request_id, ok=False, error="unauthorized")

        handler = self._handlers.get(req.op)
        if handler is None:
            return IPCResponse(request_id=req.request_id, ok=False, error=f"unknown_op:{req.op}")

        try:
            result = handler(req)
            return IPCResponse(request_id=req.request_id, ok=True, data=result)
        except Exception as exc:
            logger.error("[KernelIPC] Handler error op=%s: %s", req.op, exc)
            return IPCResponse(request_id=req.request_id, ok=False, error="handler_error")
