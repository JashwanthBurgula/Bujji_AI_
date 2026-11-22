"""
backend/computer/browser_primitives.py -- Core browser automation primitives.

Provides structured, timed, and verified execution of browser primitives:
- open_url
- find
- click
- type_text (fill for long text, press for short)
- press_key
- scroll
- wait_for
- read_page (wraps output in UntrustedText)
- screenshot
- current_url
- title

Priority: Role/ARIA -> Label/Text -> CSS
"""
from __future__ import annotations

import logging
import os
import pathlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from computer.session_manager import BrowserSessionManager, browser_session
from computer.selector_registry import SelectorRegistry, SelectorStrategy, selector_registry
from security.untrusted_text import UntrustedText
from core.errors import (
    ApplicationNotFoundError,
    BrowserNotRunningError,
    ActionTimeoutError,
    DOMChangedError,
)

logger = logging.getLogger("bujji.computer.primitives")


@dataclass
class BrowserResult:
    """Standardized structured result returned by every browser primitive."""
    success: bool
    data: Any = None
    error: Optional[str] = None
    message: str = ""
    duration_ms: float = 0.0
    observation: Optional[Dict[str, Any]] = None


class BrowserPrimitives:
    """Executes high-level browser primitives on top of BrowserSessionManager."""

    def __init__(
        self,
        session_manager: Optional[BrowserSessionManager] = None,
        selectors: Optional[SelectorRegistry] = None,
    ):
        self.session = session_manager or browser_session
        self.selectors = selectors or selector_registry

    def _locate_element_async(self, page: Any, selector_or_strategies: Union[str, List[SelectorStrategy]]) -> Any:
        """
        Locates an element using priority selection:
        1. Role and ARIA
        2. Label or text
        3. CSS
        """
        if isinstance(selector_or_strategies, str):
            # Direct selector string
            return page.locator(selector_or_strategies).first

        # List of strategies in priority order
        for strat in selector_or_strategies:
            try:
                if strat.type == "role":
                    loc = page.get_by_role(strat.role, name=strat.name)
                    return loc.first
                elif strat.type == "aria_label":
                    loc = page.locator(f"[aria-label='{strat.value}']")
                    return loc.first
                elif strat.type == "text":
                    loc = page.get_by_text(strat.value)
                    return loc.first
                elif strat.type == "label":
                    loc = page.get_by_label(strat.value)
                    return loc.first
                elif strat.type == "css" and strat.value:
                    loc = page.locator(strat.value)
                    return loc.first
            except Exception as e:
                logger.debug("Strategy %s failed: %s", strat, e)

        raise DOMChangedError("Could not locate element using any registered strategy.")

    # ── 1. open_url ────────────────────────────────────────────────────────────

    def open_url(self, url: str, wait_until: str = "domcontentloaded", timeout_ms: int = 15000) -> BrowserResult:
        """Navigates to the specified URL."""
        t0 = time.perf_counter()

        async def _action():
            page = await self.session._async_get_active_page()
            resp = await page.goto(url, wait_until=wait_until, timeout=timeout_ms)
            status_code = resp.status if resp else None
            title = await page.title()
            return {
                "url": page.url,
                "title": title,
                "status": status_code,
            }

        try:
            res_data = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 5.0)
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=True,
                data=res_data,
                message=f"Opened {url}",
                duration_ms=dur,
                observation=res_data,
            )
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            logger.error("[BrowserPrimitives] open_url failed: %s", e)
            return BrowserResult(
                success=False,
                error=type(e).__name__,
                message=str(e),
                duration_ms=dur,
            )

    # ── 2. find ───────────────────────────────────────────────────────────────

    def find(self, target: Union[str, Tuple[str, str]], timeout_ms: int = 5000) -> BrowserResult:
        """
        Locates an element by direct CSS selector or (site, element_name) pair.
        Returns element bounding box and state.
        """
        t0 = time.perf_counter()

        async def _action():
            page = await self.session._async_get_active_page()
            if isinstance(target, tuple):
                site, elem_name = target
                strats = self.selectors.get_strategies_in_priority(site, elem_name)
                loc = self._locate_element_async(page, strats)
            else:
                loc = page.locator(target).first

            await loc.wait_for(state="attached", timeout=timeout_ms)
            box = await loc.bounding_box()
            is_visible = await loc.is_visible()
            is_enabled = await loc.is_enabled()
            return {
                "visible": is_visible,
                "enabled": is_enabled,
                "bounding_box": box,
            }

        try:
            res_data = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 5.0)
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=True,
                data=res_data,
                message=f"Found element {target!r}",
                duration_ms=dur,
                observation=res_data,
            )
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=False,
                error=type(e).__name__,
                message=str(e),
                duration_ms=dur,
            )

    # ── 3. click ──────────────────────────────────────────────────────────────

    def click(self, target: Union[str, Tuple[str, str]], timeout_ms: int = 5000) -> BrowserResult:
        """Clicks an element using priority resolution."""
        t0 = time.perf_counter()

        async def _action():
            page = await self.session._async_get_active_page()
            if isinstance(target, tuple):
                site, elem_name = target
                strats = self.selectors.get_strategies_in_priority(site, elem_name)
                loc = self._locate_element_async(page, strats)
            else:
                loc = page.locator(target).first

            await loc.wait_for(state="visible", timeout=timeout_ms)
            await loc.click(timeout=timeout_ms)
            return {"clicked": True, "target": str(target)}

        try:
            res_data = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 5.0)
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=True,
                data=res_data,
                message=f"Clicked {target!r}",
                duration_ms=dur,
                observation=res_data,
            )
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=False,
                error=type(e).__name__,
                message=str(e),
                duration_ms=dur,
            )

    # ── 4. type_text ──────────────────────────────────────────────────────────

    def type_text(
        self,
        target: Union[str, Tuple[str, str]],
        text: str,
        press_enter: bool = False,
        timeout_ms: int = 5000,
    ) -> BrowserResult:
        """
        Types text into an input or contenteditable element.
        Typing rule: uses fill() for long text (>= 20 chars), keypresses for short.
        """
        t0 = time.perf_counter()

        async def _action():
            page = await self.session._async_get_active_page()
            if isinstance(target, tuple):
                site, elem_name = target
                strats = self.selectors.get_strategies_in_priority(site, elem_name)
                loc = self._locate_element_async(page, strats)
            else:
                loc = page.locator(target).first

            await loc.wait_for(state="visible", timeout=timeout_ms)
            await loc.click(timeout=timeout_ms)

            # Rule: Fill for long text, type for short text
            if len(text) >= 20:
                try:
                    await loc.fill(text, timeout=timeout_ms)
                except Exception:
                    await loc.press_sequentially(text, delay=10)
            else:
                try:
                    await loc.press_sequentially(text, delay=15)
                except Exception:
                    await loc.fill(text, timeout=timeout_ms)

            if press_enter:
                await page.keyboard.press("Enter")

            return {"typed_length": len(text), "enter_pressed": press_enter}

        try:
            res_data = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 5.0)
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=True,
                data=res_data,
                message=f"Typed {len(text)} characters into {target!r}",
                duration_ms=dur,
                observation=res_data,
            )
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=False,
                error=type(e).__name__,
                message=str(e),
                duration_ms=dur,
            )

    # ── 5. press_key ──────────────────────────────────────────────────────────

    def press_key(self, key: str, timeout_ms: int = 3000) -> BrowserResult:
        """Presses a single keyboard key (e.g. Enter, Tab, Escape, ArrowDown)."""
        t0 = time.perf_counter()

        async def _action():
            page = await self.session._async_get_active_page()
            await page.keyboard.press(key)
            return {"key": key}

        try:
            res_data = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 3.0)
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=True,
                data=res_data,
                message=f"Pressed key {key}",
                duration_ms=dur,
            )
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=False,
                error=type(e).__name__,
                message=str(e),
                duration_ms=dur,
            )

    # ── 6. scroll ─────────────────────────────────────────────────────────────

    def scroll(self, direction: str = "down", amount: int = 300, timeout_ms: int = 3000) -> BrowserResult:
        """Scrolls the page up or down."""
        t0 = time.perf_counter()
        delta_y = amount if direction == "down" else -amount

        async def _action():
            page = await self.session._async_get_active_page()
            await page.mouse.wheel(0, delta_y)
            return {"direction": direction, "amount": amount}

        try:
            res_data = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 3.0)
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=True,
                data=res_data,
                message=f"Scrolled {direction} by {amount}px",
                duration_ms=dur,
            )
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=False,
                error=type(e).__name__,
                message=str(e),
                duration_ms=dur,
            )

    # ── 7. wait_for ───────────────────────────────────────────────────────────

    def wait_for(self, target: str, state: str = "visible", timeout_ms: int = 10000) -> BrowserResult:
        """Waits for an element or selector state."""
        t0 = time.perf_counter()

        async def _action():
            page = await self.session._async_get_active_page()
            loc = page.locator(target).first
            await loc.wait_for(state=state, timeout=timeout_ms)
            return {"target": target, "state": state}

        try:
            res_data = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 5.0)
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=True,
                data=res_data,
                message=f"Element {target!r} reached state {state}",
                duration_ms=dur,
            )
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=False,
                error=type(e).__name__,
                message=str(e),
                duration_ms=dur,
            )

    # ── 8. read_page (UNTRUSTED TEXT GUARANTEED) ───────────────────────────────

    def read_page(self, selector: Optional[str] = None, timeout_ms: int = 5000) -> BrowserResult:
        """
        Extracts visible text content from the page or a container.
        MANDATORY: Returns text wrapped strictly in UntrustedText to prevent indirect prompt injection.
        """
        t0 = time.perf_counter()

        async def _action():
            page = await self.session._async_get_active_page()
            if selector:
                loc = page.locator(selector).first
                raw_text = await loc.inner_text(timeout=timeout_ms)
            else:
                raw_text = await page.locator("body").inner_text(timeout=timeout_ms)
            return raw_text or ""

        try:
            raw_text = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 5.0)
            # Wrap in UntrustedText
            untrusted = UntrustedText(raw_text, source="web_page")
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=True,
                data=untrusted,
                message=f"Read {len(untrusted)} characters (UntrustedText)",
                duration_ms=dur,
                observation={"char_count": len(untrusted), "source": "web_page"},
            )
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=False,
                error=type(e).__name__,
                message=str(e),
                duration_ms=dur,
            )

    # ── 9. screenshot ─────────────────────────────────────────────────────────

    def screenshot(self, save_path: Optional[Path | str] = None, timeout_ms: int = 5000) -> BrowserResult:
        """Captures page screenshot and saves to file."""
        t0 = time.perf_counter()
        target_path = Path(save_path) if save_path else (self.session.quarantine_dir / f"screenshot_{int(time.time()*1000)}.png")
        target_path.parent.mkdir(parents=True, exist_ok=True)

        async def _action():
            page = await self.session._async_get_active_page()
            await page.screenshot(path=str(target_path), full_page=False, timeout=timeout_ms)
            return str(target_path)

        try:
            saved_str = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 5.0)
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=True,
                data=saved_str,
                message=f"Screenshot saved to {saved_str}",
                duration_ms=dur,
                observation={"path": saved_str},
            )
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(
                success=False,
                error=type(e).__name__,
                message=str(e),
                duration_ms=dur,
            )

    # ── 10. current_url & 11. title ───────────────────────────────────────────

    def current_url(self, timeout_ms: int = 3000) -> BrowserResult:
        """Returns the current page URL."""
        t0 = time.perf_counter()

        async def _action():
            page = await self.session._async_get_active_page()
            return page.url

        try:
            url_str = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 3.0)
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(success=True, data=url_str, message=url_str, duration_ms=dur)
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(success=False, error=type(e).__name__, message=str(e), duration_ms=dur)

    def title(self, timeout_ms: int = 3000) -> BrowserResult:
        """Returns the current page title."""
        t0 = time.perf_counter()

        async def _action():
            page = await self.session._async_get_active_page()
            return await page.title()

        try:
            title_str = self.session.run_sync(_action, timeout=(timeout_ms / 1000.0) + 3.0)
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(success=True, data=title_str, message=title_str, duration_ms=dur)
        except Exception as e:
            dur = (time.perf_counter() - t0) * 1000.0
            return BrowserResult(success=False, error=type(e).__name__, message=str(e), duration_ms=dur)


# Global singleton
browser_primitives = BrowserPrimitives()
