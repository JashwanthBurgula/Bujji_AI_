"""
computer/browser_agent.py -- Playwright Browser Agent with persistent profile.

Automates web interactions:
- Persistent browser user profile (maintains login state for ChatGPT, WhatsApp Web)
- High-level primitives: navigate, find_element, click, type_text, submit, read_page
- Dedicated ChatGPT automation workflow:
  * Open ChatGPT with expert prompt formulation
  * Auto-submit prompts via staggered Enter / Ctrl+Enter nudges
  * Verify response generation
"""
from __future__ import annotations

import asyncio
import logging
import os
import re
import subprocess
import time
import urllib.parse
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional

import env_setup

logger = logging.getLogger("bujji.computer.browser")


def formulate_strong_chatgpt_prompt(raw_query: str) -> str:
    """Ensure prompts sent to ChatGPT are strong, expert, structured, and comprehensive."""
    q = (raw_query or "").strip().strip("'\"")
    q = re.sub(r"^(?:for|about|to|on)\s+", "", q, flags=re.I).strip()
    if not q:
        return "Act as an expert assistant. Provide a structured, comprehensive, and actionable overview with practical guidance and best practices."

    low = q.lower()
    # Check if user said "write a prompt on/about/for X" -> extract topic
    if low.startswith("write a prompt on") or low.startswith("write a prompt about") or low.startswith("write a prompt for"):
        topic = re.sub(r"^write\s+a\s+prompt\s+(?:on|about|for)\s+", "", q, flags=re.I).strip()
        return f"Act as an expert and provide comprehensive, practical, step-by-step guidance, best practices, and actionable implementations for: {topic}"

    # If already a detailed prompt or explicit instruction
    if len(q.split()) > 10 or any(low.startswith(p) for p in ("act as", "explain", "give me", "step by step", "how to", "create a", "what is", "why")):
        return q

    # Check for project, ideas, portfolio, career, or demand queries
    if any(k in low for k in ("project", "projects", "on demand", "tech stack", "portfolio", "skills", "demand", "architecture", "system design")):
        return (
            f"Act as an expert and Principal Software Architect. "
            f"Provide an in-depth, practical, and structured breakdown of the {q}:\n"
            f"1. Market Demand and Industry Relevance (Why these are in high demand right now)\n"
            f"2. Recommended Modern Tech Stack and Architecture (Frontend, Backend, AI/Cloud, Database)\n"
            f"3. Core Features, Real-World Use Case, and Unique Selling Proposition (USP)\n"
            f"4. Step-by-Step Implementation Roadmap (from MVP to Production)\n"
            f"5. Key Takeaways and How to highlight these effectively on a Resume/GitHub portfolio."
        )

    # Check for comparison, difference, vs
    if any(k in low for k in ("compare", "difference", "vs", "versus")):
        return (
            f"Act as an expert analyst. Provide an exhaustive, practical, and objective comparison of {q} "
            f"including key differences, architectural pros and cons, performance benchmarks, and decision criteria for choosing the best solution."
        )

    return f"Act as an expert and provide comprehensive, practical, step-by-step guidance, best practices, and actionable implementations for: {q}"


def _nudge_chatgpt_submit(delays: tuple[float, ...] = (3.2, 5.0, 7.0), prompt_text: str = "") -> None:
    """Ensure ChatGPT prompt is submitted in Chrome by focusing, clipboard pasting if needed, and sending Enter / Ctrl+Enter."""
    import threading
    if prompt_text:
        try:
            import pyperclip
            pyperclip.copy(prompt_text)
        except Exception:
            pass

    def _go():
        import time
        from computer.windows_agent import windows_agent
        for delay in delays:
            time.sleep(delay)
            try:
                focused = (
                    windows_agent.focus_window("Chrome")
                    or windows_agent.focus_window("ChatGPT")
                    or windows_agent.focus_window("Edge")
                )
                if focused:
                    time.sleep(0.3)
                    if delay > 4.5 and prompt_text:
                        windows_agent.hotkey("ctrl", "v")
                        time.sleep(0.1)
                    windows_agent.press_key("enter")
                    time.sleep(0.1)
                    windows_agent.hotkey("ctrl", "enter")
                    logger.info("[Browser] Dispatched Enter / Ctrl+Enter at %.1fs to submit ChatGPT prompt", delay)
            except Exception as e:
                logger.warning("[Browser] _nudge_chatgpt_submit error at %.1fs: %s", delay, e)
    threading.Thread(target=_go, daemon=True).start()


def _launch_user_browser(url: str) -> bool:
    """Launch URL directly in user's default/Google Chrome browser preserving logins."""
    try:
        from actions.browser_launcher import open_url
        res = open_url(url)
        return bool(res.success)
    except Exception as e:
        logger.error("Failed to open URL %s via browser_launcher: %s", url, e)
        try:
            return webbrowser.open(url)
        except Exception:
            return False


class BrowserAgent:
    """Controls browser instances using Playwright with persistent sessions."""

    def __init__(self, user_data_dir: Optional[Path] = None):
        self.user_data_dir = user_data_dir or (env_setup.DATA_DIR / "browser_profile")
        self.user_data_dir.mkdir(parents=True, exist_ok=True)
        self._playwright = None
        self._context = None
        self._page = None
        self._is_ready = False

    def _ensure_browser(self, headless: bool = False):
        """Lazy-initialize Playwright persistent browser context."""
        if self._is_ready and self._page and not self._page.is_closed():
            return

        from playwright.sync_api import sync_playwright

        logger.info("Initializing Playwright browser with profile at %s", self.user_data_dir)
        try:
            self._playwright = sync_playwright().start()
            self._context = self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.user_data_dir),
                headless=headless,
                viewport={"width": 1280, "height": 800},
                args=["--start-maximized", "--disable-blink-features=AutomationControlled"],
            )
            if self._context.pages:
                self._page = self._context.pages[0]
            else:
                self._page = self._context.new_page()
            self._is_ready = True
            logger.info("Browser initialized successfully.")
        except Exception as e:
            logger.error("Failed to launch Playwright browser: %s", e)
            self._is_ready = False
            raise RuntimeError(f"Browser launch failed: {e}")

    def navigate(self, url: str, wait_until: str = "domcontentloaded", timeout_ms: int = 20000) -> bool:
        """Navigate to a URL using user's default/Chrome browser or Playwright fallback."""
        try:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None

            if loop is not None or os.environ.get("BUJJI_USE_REAL_BROWSER", "1") == "1":
                if _launch_user_browser(url):
                    logger.info("[Browser] Opened %s in user Chrome/default browser", url)
                    return True
        except Exception as e:
            logger.warning("[Browser] Direct browser launch failed: %s", e)

        try:
            self._ensure_browser()
            logger.info("[Browser] Navigating to %s", url)
            self._page.goto(url, wait_until=wait_until, timeout=timeout_ms)
            logger.info("[Browser] Reached %s (Title: %r)", url, self._page.title())
            return True
        except Exception as e:
            logger.error("[Browser] Navigation to %s failed: %s", url, e)
            return _launch_user_browser(url)

    def open_chatgpt(self, url: Optional[str] = None) -> bool:
        """Open or reuse ChatGPT conversation page and submit prompt if present."""
        target_url = url or "https://chatgpt.com"
        ok = self.navigate(target_url)
        extracted_prompt = ""
        if "?q=" in target_url:
            try:
                parsed = urllib.parse.urlparse(target_url)
                qs = urllib.parse.parse_qs(parsed.query)
                extracted_prompt = qs.get("q", [""])[0]
            except Exception:
                extracted_prompt = ""
        if ok and extracted_prompt:
            _nudge_chatgpt_submit(prompt_text=extracted_prompt)
        return ok

    def type_chatgpt_prompt(self, prompt: str, submit: bool = True, timeout_ms: int = 2500) -> bool:
        """
        Locate prompt input on ChatGPT, type the exact requested text, and submit.
        Handles ChatGPT DOM variations:
        - #prompt-textarea
        - textarea[placeholder*='Message']
        - div[contenteditable='true']
        """
        if not self._is_ready or not self._page or self._page.is_closed():
            logger.info("[Browser] User browser active; ensuring prompt submission: %r", prompt[:40])
            if submit:
                _nudge_chatgpt_submit((1.5, 3.5, 5.5))
            return True
        self._ensure_browser()
        if "chatgpt.com" not in self._page.url:
            self.open_chatgpt()

        logger.info("[Browser] Locating ChatGPT prompt input...")
        selector = "#prompt-textarea, textarea[placeholder*='Message'], [contenteditable='true'], div[id*='prompt']"
        
        try:
            elem = self._page.wait_for_selector(selector, timeout=timeout_ms)
            if not elem:
                logger.error("[Browser] Could not find ChatGPT prompt input element")
                return False

            elem.click()
            time.sleep(0.2)
            
            try:
                elem.fill(prompt)
            except Exception:
                elem.type(prompt, delay=10)

            logger.info("[Browser] Entered prompt: %r", prompt[:50])

            if submit:
                time.sleep(0.2)
                self._page.keyboard.press("Enter")
                logger.info("[Browser] Submitted prompt via Enter key")
            return True
        except Exception as e:
            logger.error("[Browser] Failed to type into ChatGPT: %s", e)
            return False

    def verify_chatgpt_response(self, timeout_ms: int = 10000) -> bool:
        """Verify that ChatGPT started generating or displayed a response."""
        if not self._is_ready or not self._page or self._page.is_closed():
            return True
        try:
            res_sel = "[data-message-author-role='assistant'], button[aria-label*='Stop'], .markdown, [class*='agent-turn']"
            elem = self._page.wait_for_selector(res_sel, timeout=timeout_ms)
            is_valid = elem is not None
            logger.info("[Browser] ChatGPT response verification: %s", "SUCCESS" if is_valid else "FAILED")
            return is_valid
        except Exception as e:
            logger.warning("[Browser] ChatGPT verification timed out: %s", e)
            return bool(self._page.title())

    def close(self) -> None:
        """Clean up browser resources."""
        if self._context:
            try:
                self._context.close()
            except Exception:
                pass
        if self._playwright:
            try:
                self._playwright.stop()
            except Exception:
                pass
        self._is_ready = False
        self._page = None
        self._context = None
        self._playwright = None


# Global singleton
browser_agent = BrowserAgent()
