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
import json
import logging
import os
import subprocess
import threading
import time
from pathlib import Path
from typing import Optional, Set

logger = logging.getLogger(__name__)

DEFAULT_ORB_HOST = "127.0.0.1"
DEFAULT_ORB_PORT = 8765
VALID_ORB_STATES = frozenset({"idle", "listening", "thinking", "acting", "speaking", "error"})
_LEVEL_THROTTLE_S = 0.030  # ~33 Hz cap for continuous RMS level updates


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
            self._orb_proc = subprocess.Popen(
                [str(electron_exe), "."],
                cwd=str(orb_dir),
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

    async def _handle_client(self, websocket) -> None:
        """Registers an Electron overlay client and syncs current state."""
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
