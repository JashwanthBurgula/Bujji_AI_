"""
orb_bridge.py -- Non-blocking local WebSocket bridge for the Bujji Orb overlay.

Runs a lightweight asyncio WebSocket server on 127.0.0.1:8765 inside a daemon
thread so voice_loop.py can push UI state updates safely from synchronous code:
  orb.send("idle", 0.0)
  orb.send("listening", 0.25)
  orb.send("thinking", 0.0)
  orb.send("speaking", 0.45)

Guarantees:
  - State transitions dispatch immediately; continuous RMS level updates in the
    same state are throttled (~30 Hz) to avoid flooding the queue.
  - Safe no-op when disabled (--no-orb), when no client is connected, or if
    the port is unavailable.
  - Re-sends the current active state immediately whenever Electron connects.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import secrets
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Set
from urllib.parse import parse_qs, urlparse

logger = logging.getLogger(__name__)

DEFAULT_ORB_HOST = "127.0.0.1"
DEFAULT_ORB_PORT = 8765
VALID_ORB_STATES = frozenset({"idle", "listening", "thinking", "acting", "speaking", "error"})
VALID_INBOUND_TYPES = frozenset({"approval.decision", "task.kill", "task.undo", "text.submit"})
_ALLOWED_ORIGINS = frozenset({"", "null", "file://", "http://127.0.0.1", "http://localhost"})
_LEVEL_THROTTLE_S = 0.030  # ~33 Hz cap for continuous RMS level updates


def _is_orb_auth_enabled() -> bool:
    return os.environ.get("BUJJI_ORB_AUTH", "false").strip().lower() in {"1", "true", "yes", "on"}


def _origin_allowed(origin: Optional[str]) -> bool:
    """Allow Electron file:// / empty Origin or explicit loopback origin; reject arbitrary websites."""
    if origin is None:
        return True
    cleaned = origin.strip().lower()
    if cleaned in _ALLOWED_ORIGINS:
        return True
    parsed = urlparse(cleaned)
    if parsed.scheme == "file":
        return True
    if parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
        return True
    return False


class OrbBridge:
    """Thread-safe synchronous facade over a local WebSocket state broadcaster."""

    def __init__(
        self,
        host: str = DEFAULT_ORB_HOST,
        port: int = DEFAULT_ORB_PORT,
        enabled: bool = True,
    ) -> None:
        self.host = host
        self.port = port
        self.enabled = enabled

        self._lock = threading.Lock()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._ready_event = threading.Event()
        self._clients: Set = set()

        self._current_state: str = "idle"
        self._current_level: float = 0.0
        self._version_label: str = ""
        self._last_level_sent_at: float = 0.0
        self._running = False
        self._bind_failed = False
        self._orb_proc: Optional[subprocess.Popen] = None
        self._auth_enabled: bool = _is_orb_auth_enabled()
        self._auth_token: str = os.environ.get("BUJJI_ORB_TOKEN", "").strip() or (
            secrets.token_urlsafe(32) if self._auth_enabled else ""
        )
        self._inbound_handler: Optional[Callable[[Dict[str, Any]], None]] = None
        self._last_reject_log: Dict[str, tuple[float, int]] = {}

    def set_inbound_handler(self, handler: Optional[Callable[[Dict[str, Any]], None]]) -> None:
        """Register callback for authenticated Orb actions (approve, deny, kill, undo)."""
        self._inbound_handler = handler

    def send_approval_request(self, payload: Dict[str, Any]) -> None:
        """Push an approval.request payload to the Orb Approval Card."""
        if not self.enabled or not self._loop or self._loop.is_closed():
            return
        msg = json.dumps({"type": "approval.request", **payload})
        try:
            self._loop.call_soon_threadsafe(self._schedule_broadcast, msg)
        except RuntimeError:
            pass

    def send_eye_state(self, active: bool, level: str = "L0", reason: str = "") -> None:
        """Show/hide the screen-capture eye indicator on the Orb."""
        if not self.enabled or not self._loop or self._loop.is_closed():
            return
        msg = json.dumps({"type": "eye.state", "active": bool(active), "level": level, "reason": reason[:80]})
        try:
            self._loop.call_soon_threadsafe(self._schedule_broadcast, msg)
        except RuntimeError:
            pass

    def send_task_update(self, task_id: str, state: str, summary: str = "") -> None:
        """Broadcast compact task status updates to the Orb."""
        if not self.enabled or not self._loop or self._loop.is_closed():
            return
        msg = json.dumps({"type": "task.update", "task_id": task_id, "state": state, "summary": summary[:160]})
        try:
            self._loop.call_soon_threadsafe(self._schedule_broadcast, msg)
        except RuntimeError:
            pass

    @property
    def is_running(self) -> bool:
        return self._running and not self._bind_failed

    @property
    def client_count(self) -> int:
        with self._lock:
            return len(self._clients)

    @property
    def current_state(self) -> str:
        with self._lock:
            return self._current_state

    def start(self, timeout_s: float = 2.0) -> None:
        """Starts the WebSocket server thread if enabled. No-op when disabled."""
        if not self.enabled:
            logger.info("[OrbBridge] Disabled (--no-orb); running without visual overlay.")
            return

        with self._lock:
            if self._running:
                return
            self._running = True
            self._bind_failed = False
            self._ready_event.clear()

        self._thread = threading.Thread(
            target=self._run_server_loop,
            daemon=True,
            name="bujji-orb-bridge",
        )
        self._thread.start()
        self._ready_event.wait(timeout=timeout_s)
        self._maybe_launch_electron_orb()

    def _maybe_launch_electron_orb(self) -> None:
        """Auto-spawn the local 180x180 Electron Orb overlay if no client is connected."""
        if not self.enabled or self._bind_failed:
            return
        if os.environ.get("BUJJI_TEST_MODE", "").strip() == "1":
            return
        if os.environ.get("BUJJI_AUTO_LAUNCH_ORB", "1").strip().lower() in {"0", "false", "no", "off"}:
            return
        # Give an already-running Orb (e.g. launched by start_bujji.bat) a moment to connect
        time.sleep(0.35)
        if self.client_count > 0:
            return
        orb_dir = Path(__file__).resolve().parent.parent / "orb"
        electron_exe = orb_dir / "node_modules" / "electron" / "dist" / "electron.exe"
        if not electron_exe.is_file():
            logger.debug("[OrbBridge] Electron executable not found at %s", electron_exe)
            return
        try:
            child_env = os.environ.copy()
            if self._auth_enabled and self._auth_token:
                child_env["BUJJI_ORB_AUTH"] = "1"
                child_env["BUJJI_ORB_TOKEN"] = self._auth_token
            self._orb_proc = subprocess.Popen(
                [str(electron_exe), "."],
                cwd=str(orb_dir),
                env=child_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            logger.info("[OrbBridge] Auto-launched Electron Orb overlay (pid=%d).", self._orb_proc.pid)
        except Exception as exc:
            logger.warning("[OrbBridge] Could not auto-launch Electron Orb: %s", exc)

    def send(self, state: str, level: float = 0.0) -> None:
        """
        Thread-safe non-blocking push of state and level to all connected orb clients.
        No-op if disabled, stopped, or no client is connected.
        """
        norm_state = (state or "idle").strip().lower()
        if norm_state not in VALID_ORB_STATES:
            logger.debug("[OrbBridge] Ignoring unknown state %r", state)
            return

        clamped_level = round(max(0.0, min(1.0, float(level))), 3)
        now = time.monotonic()

        with self._lock:
            state_changed = norm_state != self._current_state
            if not state_changed and (now - self._last_level_sent_at) < _LEVEL_THROTTLE_S:
                self._current_level = clamped_level
                return

            self._current_state = norm_state
            self._current_level = clamped_level
            self._last_level_sent_at = now

            if not self.enabled or not self._running or self._bind_failed:
                return
            loop = self._loop
            has_clients = bool(self._clients)

        if not loop or loop.is_closed() or not has_clients:
            return

        payload = json.dumps({"state": norm_state, "level": clamped_level})
        try:
            loop.call_soon_threadsafe(self._schedule_broadcast, payload)
        except RuntimeError:
            # Event loop already closing during shutdown
            pass

    def send_transcript(
        self,
        text: str,
        *,
        is_final: bool = False,
        turn_id: int = 0,
    ) -> None:
        """
        Thread-safe non-blocking push of live partial/final transcript text to Orb clients.
        No-op if disabled, stopped, or no client is connected.
        """
        with self._lock:
            if not self.enabled or not self._running or self._bind_failed:
                return
            loop = self._loop
            has_clients = bool(self._clients)

        if not loop or loop.is_closed() or not has_clients:
            return

        payload = json.dumps({
            "type": "transcript",
            "text": (text or "").strip(),
            "is_final": bool(is_final),
            "turn_id": int(turn_id),
        })
        try:
            loop.call_soon_threadsafe(self._schedule_broadcast, payload)
        except RuntimeError:
            pass

    def set_meta(self, version_label: str) -> None:
        """Broadcast runtime version/mode metadata to connected Orb clients."""
        label = (version_label or "").strip()[:80]
        with self._lock:
            self._version_label = label
            if not self.enabled or not self._running or self._bind_failed:
                return
            loop = self._loop
            has_clients = bool(self._clients)

        if not loop or loop.is_closed() or not has_clients:
            return

        payload = json.dumps({"type": "meta", "version": label})
        try:
            loop.call_soon_threadsafe(self._schedule_broadcast, payload)
        except RuntimeError:
            pass

    def stop(self) -> None:
        """Gracefully stops the WebSocket server and notifies connected clients to hide."""
        with self._lock:
            if not self._running:
                return
            self._running = False
            loop = self._loop
            stop_ev = self._stop_event

        if loop and not loop.is_closed():
            try:
                idle_payload = json.dumps({"state": "idle", "level": 0.0})
                loop.call_soon_threadsafe(self._schedule_broadcast, idle_payload)
                if stop_ev is not None:
                    loop.call_soon_threadsafe(stop_ev.set)
            except RuntimeError:
                pass

        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        proc = self._orb_proc
        self._orb_proc = None
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=2.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

    def _schedule_broadcast(self, payload: str) -> None:
        """Runs on the bridge asyncio event loop to fan out payload."""
        if self._loop and not self._loop.is_closed():
            self._loop.create_task(self._broadcast_async(payload))

    async def _broadcast_async(self, payload: str) -> None:
        with self._lock:
            clients = list(self._clients)
        if not clients:
            return

        dead = []
        for ws in clients:
            try:
                await ws.send(payload)
            except Exception:
                dead.append(ws)

        if dead:
            with self._lock:
                for ws in dead:
                    self._clients.discard(ws)

    @staticmethod
    def _extract_request_header_and_path(websocket) -> tuple[Optional[str], str]:
        """Compatible across websockets v12–v16."""
        req = getattr(websocket, "request", None)
        if req is not None:
            headers = getattr(req, "headers", None) or {}
            origin = headers.get("Origin") or headers.get("origin")
            path = str(getattr(req, "path", "") or "")
            return origin, path
        headers = getattr(websocket, "request_headers", None) or {}
        origin = headers.get("Origin") or headers.get("origin")
        path = str(getattr(websocket, "path", "") or "")
        return origin, path

    def _authorize_client(self, websocket) -> tuple[bool, str]:
        if not self._auth_enabled:
            return True, "auth_disabled"
        origin, path = self._extract_request_header_and_path(websocket)
        if not _origin_allowed(origin):
            return False, "forbidden_origin"
        qs = parse_qs(urlparse(path).query)
        provided = (qs.get("token") or [""])[0]
        if not provided and hasattr(websocket, "request") and getattr(websocket.request, "headers", None):
            hdr = websocket.request.headers.get("Authorization", "")
            if hdr.lower().startswith("bearer "):
                provided = hdr[7:].strip()
        if not self._auth_token or not provided:
            return False, "missing_token"
        if not hmac.compare_digest(self._auth_token.encode("utf-8"), provided.encode("utf-8")):
            return False, "invalid_token"
        return True, "ok"

    def _handle_inbound_message(self, raw_msg: str) -> None:
        if not self._auth_enabled:
            return
        try:
            data = json.loads(raw_msg)
        except Exception:
            return
        if not isinstance(data, dict):
            return
        msg_type = str(data.get("type") or "").strip()
        if msg_type not in VALID_INBOUND_TYPES:
            return
        if msg_type == "approval.decision":
            if data.get("decision") not in ("approve", "deny"):
                return
            action_hash = str(data.get("action_hash") or "")
            if len(action_hash) != 64:
                return
        if msg_type == "text.submit":
            text = str(data.get("text") or "").strip()
            if not text or len(text) > 500:
                return
            data = {
                "type": "text.submit",
                "text": text,
                "is_final": True,
                "origin": "orb_text",
            }
        cb = self._inbound_handler
        if cb is not None:
            try:
                cb(data)
            except Exception as exc:
                logger.warning("[OrbBridge] Inbound handler error for %s: %s", msg_type, exc)

    async def _handle_client(self, websocket) -> None:
        """Registers an Electron overlay client, enforces optional auth, and syncs state."""
        allowed, auth_reason = self._authorize_client(websocket)
        if not allowed:
            now_m = time.monotonic()
            prev_ts, suppressed = self._last_reject_log.get(auth_reason, (0.0, 0))
            if prev_ts == 0.0 or (now_m - prev_ts) >= 15.0:
                extra = f" ({suppressed} suppressed)" if suppressed else ""
                logger.warning("[OrbBridge] Rejected WebSocket client: %s%s", auth_reason, extra)
                self._last_reject_log[auth_reason] = (now_m, 0)
            else:
                self._last_reject_log[auth_reason] = (prev_ts, suppressed + 1)
            try:
                await websocket.close(code=1008, reason=auth_reason)
            except Exception:
                pass
            return

        with self._lock:
            self._clients.add(websocket)
            snapshot = json.dumps({
                "state": self._current_state,
                "level": self._current_level,
            })
            meta_snapshot = (
                json.dumps({"type": "meta", "version": self._version_label})
                if self._version_label
                else None
            )
            total = len(self._clients)

        logger.info("[OrbBridge] Orb overlay connected (%d active client(s)).", total)
        try:
            await websocket.send(snapshot)
            if meta_snapshot:
                await websocket.send(meta_snapshot)
            if self._auth_enabled:
                async for raw_msg in websocket:
                    if isinstance(raw_msg, str) and len(raw_msg) <= 16_384:
                        self._handle_inbound_message(raw_msg)
            else:
                await websocket.wait_closed()
        except Exception:
            pass
        finally:
            with self._lock:
                self._clients.discard(websocket)
                remaining = len(self._clients)
            logger.info("[OrbBridge] Orb overlay disconnected (%d remaining).", remaining)

    def _run_server_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.run_until_complete(self._serve_until_stopped())
        except Exception as exc:
            logger.warning("[OrbBridge] WebSocket server stopped with error: %s", exc)
        finally:
            try:
                pending = asyncio.all_tasks(loop)
                for task in pending:
                    task.cancel()
                if pending:
                    loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                loop.close()
            except Exception:
                pass
            with self._lock:
                self._clients.clear()
                self._loop = None
            self._ready_event.set()

    async def _serve_until_stopped(self) -> None:
        import websockets

        self._stop_event = asyncio.Event()
        try:
            server = await websockets.serve(self._handle_client, self.host, self.port)
        except OSError as exc:
            self._bind_failed = True
            self._ready_event.set()
            logger.warning(
                "[OrbBridge] Could not bind ws://%s:%d (%s). Continuing headless without orb.",
                self.host,
                self.port,
                exc,
            )
            return

        logger.info("[OrbBridge] Listening on ws://%s:%d", self.host, self.port)
        self._ready_event.set()
        try:
            await self._stop_event.wait()
        finally:
            server.close()
            await server.wait_closed()
