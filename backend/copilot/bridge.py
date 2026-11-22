"""
copilot/bridge.py — Python WebSocket client for the Bujji VS Code bridge.

Reads %LOCALAPPDATA%\Bujji\copilot_bridge.json (written by the extension)
to find the port and auth token, then speaks to the extension over a short-lived
WebSocket connection.

All methods are synchronous wrappers around asyncio to keep integration with
the existing Bujji tool layer (which is sync) straightforward.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import uuid
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("bujji.copilot.bridge")

# ─── Bridge file location ─────────────────────────────────────────────────────
def _bridge_file() -> Path:
    local_app = os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData" / "Local"))
    return Path(local_app) / "Bujji" / "copilot_bridge.json"


def _read_bridge() -> Optional[dict]:
    """Return {'port': int, 'token': str} or None if bridge is not running."""
    bf = _bridge_file()
    if not bf.exists():
        return None
    try:
        with open(bf, encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        logger.warning("[Bridge] Cannot read bridge file: %s", exc)
        return None


# ─── Async core ───────────────────────────────────────────────────────────────
async def _send_command(port: int, token: str, command: str, args: Optional[dict] = None) -> Any:
    """
    Open a WebSocket, send one command, wait for the response, close.
    Returns the 'result' field, or raises RuntimeError on error.
    """
    try:
        import websockets  # type: ignore
    except ImportError:
        raise RuntimeError(
            "websockets library is not installed. Run: pip install websockets"
        )

    msg_id = str(uuid.uuid4())
    payload = {"id": msg_id, "token": token, "command": command, "args": args or {}}

    uri = f"ws://127.0.0.1:{port}"
    async with websockets.connect(uri, open_timeout=5, close_timeout=5) as ws:
        await ws.send(json.dumps(payload))
        raw = await asyncio.wait_for(ws.recv(), timeout=30)

    response = json.loads(raw)
    if "error" in response:
        raise RuntimeError(f"VS Code bridge error: {response['error']}")
    return response.get("result")


def _run(coro):
    """Run an async coroutine synchronously (Bujji tools are sync)."""
    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            # Inside an existing event loop (unlikely in Bujji but safe)
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor() as pool:
                future = pool.submit(asyncio.run, coro)
                return future.result()
        return loop.run_until_complete(coro)
    except RuntimeError:
        return asyncio.run(coro)


# ─── Public API ───────────────────────────────────────────────────────────────
class BridgeNotRunningError(Exception):
    """Raised when the VS Code extension bridge is not active."""


def _get_bridge() -> dict:
    info = _read_bridge()
    if info is None:
        raise BridgeNotRunningError(
            "VS Code bridge is not running. Open VS Code with the Bujji Copilot extension installed."
        )
    return info


def get_active_context() -> dict:
    """
    Returns the active VS Code editor context:
    filePath, language, text, selection, cursor, diagnostics, imports.
    Raises BridgeNotRunningError if VS Code is not open.
    """
    info = _get_bridge()
    result = _run(_send_command(info["port"], info["token"], "getActiveContext"))
    if isinstance(result, dict) and "error" in result:
        raise RuntimeError(result["error"])
    return result  # type: ignore[return-value]


def open_file_in_vscode(file_path: str, line: Optional[int] = None) -> bool:
    """Open a file in VS Code at the given line. Returns True on success."""
    info = _get_bridge()
    result = _run(_send_command(
        info["port"], info["token"], "openFile",
        {"path": file_path, "line": line}
    ))
    return isinstance(result, dict) and result.get("ok", False)


def apply_edit(edits: list[dict], file_path: Optional[str] = None) -> dict:
    """
    Apply a list of edits to the file in VS Code.
    edits: [{"range": {"startLine":1,"startCol":1,"endLine":1,"endCol":5}, "newText":"..."}]
    """
    info = _get_bridge()
    payload = {"edits": edits}
    if file_path:
        payload["filePath"] = file_path
    return _run(_send_command(info["port"], info["token"], "applyEdit", payload))  # type: ignore[return-value]


def run_task(command: str, cwd: Optional[str] = None) -> dict:
    """
    Run a shell command in VS Code's workspace and return {exitCode, stdout, stderr, ok}.
    """
    info = _get_bridge()
    return _run(_send_command(  # type: ignore[return-value]
        info["port"], info["token"], "runTask", {"command": command, "cwd": cwd}
    ))


def show_analysis_panel(analysis: dict) -> None:
    """Push analysis data to the VS Code Analysis WebView panel."""
    info = _get_bridge()
    _run(_send_command(info["port"], info["token"], "showAnalysis", {"analysis": analysis}))


def is_bridge_running() -> bool:
    """Returns True if the VS Code extension bridge file exists."""
    return _bridge_file().exists()
