"""Live Playwright executor bound strictly to isolated data/browser_profile + CAPTCHA/payment handoff."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, Optional

from kernel.adapters.browser.forms import detect_human_handoff
from kernel.adapters.browser.session import default_bujji_profile_dir, validate_bujji_profile_dir
from kernel.orchestrator.reader import QuarantinedReader, ReaderExtraction
from security.untrusted_text import UntrustedText

logger = logging.getLogger("bujji.kernel.browser.live")


class LivePlaywrightExecutor:
    """Dedicated persistent-context Playwright controller enforcing isolated profile & human handoff."""

    def __init__(
        self,
        *,
        profile_dir: Optional[Path | str] = None,
        headless: bool = False,
        reader: Optional[QuarantinedReader] = None,
    ) -> None:
        self.profile_dir = validate_bujji_profile_dir(profile_dir or default_bujji_profile_dir())
        self.headless = headless
        self._reader = reader or QuarantinedReader()
        self._pw: Any = None
        self._context: Any = None
        self._page: Any = None

    def start(self) -> None:
        if self._context is not None:
            return
        from playwright.sync_api import sync_playwright

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._pw = sync_playwright().start()
        self._context = self._pw.chromium.launch_persistent_context(
            user_data_dir=str(self.profile_dir),
            headless=self.headless,
        )
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        logger.info("[LivePlaywright] Started isolated profile at %s", self.profile_dir)

    def stop(self) -> None:
        try:
            if self._context is not None:
                self._context.close()
        finally:
            self._context = None
            self._page = None
            if self._pw is not None:
                try:
                    self._pw.stop()
                finally:
                    self._pw = None

    def _require_page(self) -> Any:
        if self._page is None:
            self.start()
        return self._page

    def goto_and_read(self, url: str, *, timeout_ms: int = 15_000) -> Dict[str, Any]:
        """Navigate, detect CAPTCHA/payment handoff, and return QuarantinedReader extraction."""
        page = self._require_page()
        page.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
        cur_url = str(page.url)
        body_text = str(page.inner_text("body") or "")[:12_000]
        handoff = detect_human_handoff(cur_url, body_text)
        if handoff is not None:
            return {
                "status": "human_handoff_required",
                "handoff_reason": handoff,
                "url": cur_url,
                "extraction": None,
            }
        wrapped = UntrustedText(body_text, provenance=f"web:{cur_url}")
        extraction: ReaderExtraction = self._reader.extract(wrapped, source="web")
        return {
            "status": "ok",
            "url": cur_url,
            "title": str(page.title() or ""),
            "extraction": extraction,
        }

    def fill_field(self, selector: str, value: str, *, timeout_ms: int = 8_000) -> Dict[str, Any]:
        page = self._require_page()
        body_text = str(page.inner_text("body") or "")[:4_000]
        handoff = detect_human_handoff(str(page.url), body_text)
        if handoff is not None:
            return {"ok": False, "status": "human_handoff_required", "handoff_reason": handoff}
        page.locator(selector).first.fill(value, timeout=timeout_ms)
        return {"ok": True, "status": "filled", "selector": selector}

    def click(self, selector: str, *, timeout_ms: int = 8_000) -> Dict[str, Any]:
        page = self._require_page()
        body_text = str(page.inner_text("body") or "")[:4_000]
        handoff = detect_human_handoff(str(page.url), body_text)
        if handoff is not None:
            return {"ok": False, "status": "human_handoff_required", "handoff_reason": handoff}
        page.locator(selector).first.click(timeout=timeout_ms)
        return {"ok": True, "status": "clicked", "selector": selector}

    def scroll(self, delta_y: int = 500) -> Dict[str, Any]:
        page = self._require_page()
        page.mouse.wheel(0, int(delta_y))
        return {"ok": True, "status": "scrolled", "delta_y": int(delta_y)}
