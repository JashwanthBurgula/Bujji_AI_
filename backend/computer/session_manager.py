"""
backend/computer/session_manager.py -- Thread-safe Playwright browser session manager.

Architecture:
- Persistent dedicated Chrome automation profile outside the repository.
- Single long-lived instance owned by BrowserSessionManager.
- Runs Playwright Async API in a dedicated background worker thread with its own asyncio event loop.
- Synchronous callers dispatch actions via thread-safe futures with strict timeouts.
- Graceful crash recovery, timeout handling, and leak-free process shutdown.
- Quarantines all downloads to prevent execution of downloaded artifacts.
"""
from __future__ import annotations

import asyncio
import logging
import os
import pathlib
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Coroutine, Dict, List, Optional, Tuple

from core.errors import (
    ApplicationNotFoundError,
    BrowserNotRunningError,
    ActionTimeoutError,
    DOMChangedError,
)

logger = logging.getLogger("bujji.computer.session_manager")

try:
    from paths import BROWSER_PROFILE_DIR, QUARANTINE_DIR
    _DEFAULT_PROFILE_DIR = BROWSER_PROFILE_DIR
    _DEFAULT_QUARANTINE_DIR = QUARANTINE_DIR
except Exception:
    _DEFAULT_PROFILE_DIR = (Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "Bujji" / "browser_profile").resolve()
    _DEFAULT_QUARANTINE_DIR = (Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData" / "Local")) / "Bujji" / "quarantine").resolve()


@dataclass
class SessionStatus:
    is_running: bool
    channel: str
    profile_dir: str
    quarantine_dir: str
    active_pages: int
    worker_alive: bool
    chrome_pid: Optional[int] = None


class BrowserSessionManager:
    """
    Manages a single persistent real-Chrome session via Playwright across threads.
    Thread-safe command queue dispatches to dedicated worker thread.
    """

    def __init__(
        self,
        profile_dir: Optional[Path | str] = None,
        quarantine_dir: Optional[Path | str] = None,
        headless: bool = False,
        channel: str = "chrome",
        cdp_port: Optional[int] = None,
    ):
        raw_prof = profile_dir or os.environ.get("BUJJI_CHROME_PROFILE_DIR") or _DEFAULT_PROFILE_DIR
        self.profile_dir = Path(raw_prof).resolve()
        
        raw_quar = quarantine_dir or os.environ.get("BUJJI_QUARANTINE_DIR") or _DEFAULT_QUARANTINE_DIR
        self.quarantine_dir = Path(raw_quar).resolve()

        self.headless = headless
        self.channel = channel
        self.cdp_port = cdp_port

        self._lock = threading.RLock()
        self._worker_thread: Optional[threading.Thread] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._loop_ready = threading.Event()
        self._stop_requested = threading.Event()

        # Playwright resources (owned exclusively by worker thread)
        self._playwright: Any = None
        self._context: Any = None
        self._page: Any = None
        self._chrome_pid: Optional[int] = None

    def _worker_loop_entry(self) -> None:
        """Dedicated thread entry point with private asyncio event loop."""
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop_ready.set()
        logger.info("[BrowserSession] Worker thread event loop started")

        try:
            self._loop.run_forever()
        finally:
            # Drain and close loop
            try:
                pending = asyncio.all_tasks(self._loop)
                if pending:
                    self._loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                self._loop.close()
            except Exception as e:
                logger.warning("[BrowserSession] Error closing worker loop: %s", e)
            logger.info("[BrowserSession] Worker thread event loop stopped")

    def _ensure_worker(self) -> None:
        """Ensure the background worker thread and event loop are active."""
        with self._lock:
            if self._worker_thread is None or not self._worker_thread.is_alive():
                self._loop_ready.clear()
                self._stop_requested.clear()
                self._worker_thread = threading.Thread(
                    target=self._worker_loop_entry,
                    name="BujjiBrowserWorker",
                    daemon=True,
                )
                self._worker_thread.start()
                if not self._loop_ready.wait(timeout=5.0):
                    raise RuntimeError("Failed to start browser worker thread event loop")

    def run_sync(self, coro_func: Callable[..., Coroutine[Any, Any, Any]], *args: Any, timeout: float = 30.0) -> Any:
        """
        Dispatches an async coroutine to the browser worker thread and synchronously waits for result.
        """
        self._ensure_worker()
        assert self._loop is not None

        fut = asyncio.run_coroutine_threadsafe(coro_func(*args), self._loop)
        try:
            return fut.result(timeout=timeout)
        except (TimeoutError, asyncio.TimeoutError) as e:
            fut.cancel()
            logger.error("[BrowserSession] Command timed out after %.1fs", timeout)
            raise ActionTimeoutError(f"Browser action timed out after {timeout}s") from e
        except Exception:
            raise

    # ── Async Internal Implementation (Runs in worker thread) ─────────────────

    async def _async_init_browser(self) -> None:
        if self._context is not None:
            # Check context validity
            try:
                if self._page and not self._page.is_closed():
                    return
                if self._context.pages:
                    self._page = self._context.pages[0]
                    return
            except Exception:
                logger.warning("[BrowserSession] Existing context invalid; restarting")
                await self._async_close()

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.quarantine_dir.mkdir(parents=True, exist_ok=True)

        from playwright.async_api import async_playwright

        try:
            self._playwright = await async_playwright().start()
        except Exception as e:
            logger.error("[BrowserSession] Failed to initialize Playwright: %s", e)
            raise RuntimeError(f"Playwright initialization failed: {e}") from e

        launch_args = [
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-blink-features=AutomationControlled",
        ]
        if self.cdp_port:
            launch_args.append(f"--remote-debugging-port={self.cdp_port}")
            launch_args.append("--remote-debugging-address=127.0.0.1")

        try:
            logger.info("Launching Chrome with profile %s (channel=%s, headless=%s)",
                        self.profile_dir, self.channel, self.headless)
            self._context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                channel=self.channel,
                headless=self.headless,
                downloads_path=str(self.quarantine_dir),
                accept_downloads=True,
                viewport={"width": 1280, "height": 800},
                args=launch_args,
            )

            # Record PID of browser process
            try:
                import psutil
                prof_str = str(self.profile_dir).lower()
                for p in psutil.process_iter(['name', 'cmdline', 'pid']):
                    if p.info['name'] and 'chrome' in p.info['name'].lower():
                        cmdline = ' '.join(p.info['cmdline'] or []).lower()
                        if prof_str in cmdline:
                            self._chrome_pid = p.info['pid']
                            break
            except Exception:
                self._chrome_pid = None

            if self._context.pages:
                self._page = self._context.pages[0]
            else:
                self._page = await self._context.new_page()

            logger.info("Chrome launched successfully (PID: %s)", self._chrome_pid)
        except Exception as e:
            err_msg = str(e).lower()
            await self._async_close()
            if "executable doesn't exist" in err_msg or "distribution 'chrome' not found" in err_msg or "cannot find" in err_msg or "unsupported chromium channel" in err_msg:
                logger.error("[BrowserSession] Chrome executable not found: %s", e)
                raise ApplicationNotFoundError(f"Google Chrome is not installed or unavailable: {e}") from e
            raise RuntimeError(f"Failed to launch Chrome browser context: {e}") from e

    async def _async_get_active_page(self) -> Any:
        await self._async_init_browser()
        if self._page is None or self._page.is_closed():
            if self._context and self._context.pages:
                self._page = self._context.pages[0]
            else:
                self._page = await self._context.new_page()
        return self._page

    async def _async_close(self) -> None:
        """Closes browser context and Playwright cleanly."""
        if self._context is not None:
            try:
                await self._context.close()
            except Exception as e:
                logger.debug("[BrowserSession] Error closing context: %s", e)
            self._context = None
            self._page = None

        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception as e:
                logger.debug("[BrowserSession] Error stopping Playwright: %s", e)
            self._playwright = None

        self._chrome_pid = None

    # ── Public Synchronous Control API ────────────────────────────────────────

    def start(self, timeout: float = 25.0) -> None:
        """Explicitly starts the browser session."""
        self.run_sync(self._async_init_browser, timeout=timeout)

    def get_page(self, timeout: float = 15.0) -> Any:
        """Returns the active Playwright page, launching if necessary."""
        return self.run_sync(self._async_get_active_page, timeout=timeout)

    def close(self, timeout: float = 10.0) -> None:
        """Gracefully shuts down the browser context and stops Playwright."""
        with self._lock:
            if self._worker_thread and self._worker_thread.is_alive() and self._loop and self._loop.is_running():
                try:
                    self.run_sync(self._async_close, timeout=timeout)
                except Exception as e:
                    logger.warning("[BrowserSession] Error during async close: %s", e)

            # Stop the loop and join worker thread
            if self._loop and self._loop.is_running():
                self._loop.call_soon_threadsafe(self._loop.stop)
            if self._worker_thread and self._worker_thread.is_alive():
                self._worker_thread.join(timeout=3.0)

            self._worker_thread = None
            self._loop = None
            self._chrome_pid = None

    def restart(self, timeout: float = 25.0) -> None:
        """Restarts browser session safely."""
        self.close()
        self.start(timeout=timeout)

    def get_status(self) -> SessionStatus:
        """Returns current operational status of the browser manager."""
        with self._lock:
            is_running = (self._context is not None)
            worker_alive = (self._worker_thread is not None and self._worker_thread.is_alive())
            pages_count = 0
            if self._context:
                try:
                    pages_count = len(self._context.pages)
                except Exception:
                    pages_count = 0

            return SessionStatus(
                is_running=is_running,
                channel=self.channel,
                profile_dir=str(self.profile_dir),
                quarantine_dir=str(self.quarantine_dir),
                active_pages=pages_count,
                worker_alive=worker_alive,
                chrome_pid=self._chrome_pid,
            )


# Global singleton instance
browser_session = BrowserSessionManager()
