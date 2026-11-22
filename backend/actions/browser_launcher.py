"""actions/browser_launcher.py -- Open URLs in the browser."""
from __future__ import annotations
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import time
import urllib.parse
import webbrowser
from typing import Dict, List, Optional, Tuple
from actions.models import ActionResult, ActionType

logger = logging.getLogger("bujji.actions.browser_launcher")

_KNOWN_SITES: Dict[str, str] = {
    "google": "https://www.google.com",
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "github": "https://github.com",
    "stackoverflow": "https://stackoverflow.com",
    "reddit": "https://www.reddit.com",
    "twitter": "https://twitter.com",
    "facebook": "https://www.facebook.com",
    "instagram": "https://www.instagram.com",
    "linkedin": "https://www.linkedin.com",
    "wikipedia": "https://www.wikipedia.org",
    "netflix": "https://www.netflix.com",
    "amazon": "https://www.amazon.in",
    "flipkart": "https://www.flipkart.com",
    "maps": "https://maps.google.com",
    "google maps": "https://maps.google.com",
    "whatsapp web": "https://web.whatsapp.com",
    "chatgpt": "https://chat.openai.com",
    "chat gpt": "https://chat.openai.com",
    "claude": "https://claude.ai",
    "claude ai": "https://claude.ai",
    "gemini": "https://gemini.google.com",
    "perplexity": "https://www.perplexity.ai",
}

_BROWSER_EXES: Dict[str, str] = {
    "chrome": "chrome.exe",
    "edge": "msedge.exe",
    "firefox": "firefox.exe",
    "opera": "opera.exe",
    "brave": "brave.exe",
}


def _normalize_url(target: str) -> str:
    target = target.strip()
    if target.startswith(("http://", "https://")):
        return target
    if target.startswith("www."):
        return "https://" + target
    if re.match(r"^[\w-]+\.[\w.-]+$", target):
        return "https://" + target
    return target


def _get_installed_browsers() -> Dict[str, str]:
    """Detect installed browsers with real absolute paths on Windows."""
    if platform.system() != "Windows":
        return {}

    candidates: Dict[str, List[str]] = {
        "chrome": [
            os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"),
        ],
        "edge": [
            os.path.expandvars(r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe"),
        ],
        "brave": [
            os.path.expandvars(r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application\brave.exe"),
            os.path.expandvars(r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe"),
        ],
        "firefox": [
            os.path.expandvars(r"%ProgramFiles%\Mozilla Firefox\firefox.exe"),
            os.path.expandvars(r"%ProgramFiles(x86)%\Mozilla Firefox\firefox.exe"),
        ],
        "opera": [
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Opera\launcher.exe"),
            os.path.expandvars(r"%LOCALAPPDATA%\Programs\Opera GX\launcher.exe"),
        ],
    }

    installed: Dict[str, str] = {}
    for name, paths in candidates.items():
        for p in paths:
            if os.path.exists(p):
                installed[name] = p
                break
        if name not in installed:
            which = shutil.which(_BROWSER_EXES.get(name, f"{name}.exe"))
            if which:
                installed[name] = which
    return installed


def _get_chrome_active_profile() -> str:
    """Read Chrome's Local State to find active/last_used profile, preventing profile picker popup."""
    try:
        local_state = os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\User Data\Local State")
        if os.path.exists(local_state):
            with open(local_state, "r", encoding="utf-8") as f:
                data = json.load(f)
            last_used = data.get("profile", {}).get("last_used")
            if last_used:
                return str(last_used)
    except Exception:
        pass
    return "Default"


def _verify_and_focus_browser_window(target_keyword: str = "", timeout: float = 1.6) -> bool:
    """Check if a browser window is visible and bring it to the foreground."""
    if platform.system() != "Windows":
        return True
    try:
        from computer.windows_agent import windows_agent
        end_time = time.time() + timeout
        keywords = [k.lower() for k in ("chrome", "edge", "brave", "firefox", "opera", "youtube", target_keyword) if k]
        while time.time() < end_time:
            windows = windows_agent.get_open_windows()
            for w in windows:
                title_low = w.get("title", "").lower()
                if any(kw in title_low for kw in keywords):
                    windows_agent.focus_window(w["hwnd"])
                    logger.info("[Browser] Verified and focused browser window: %r (hwnd=%s)", w.get("title"), w.get("hwnd"))
                    return True
            time.sleep(0.15)
    except Exception as e:
        logger.warning("[Browser] Error checking/focusing browser window: %s", e)
    return False


def _launch_browser_process(url: str, browser: Optional[str] = None) -> bool:
    """
    Launch browser with robust Windows process creation, profile handling,
    fail-safe browser failover (Chrome -> Edge), and foreground focus.
    """
    if platform.system() != "Windows":
        try:
            webbrowser.open(url)
            return True
        except Exception:
            return False

    installed = _get_installed_browsers()
    launch_order: List[Tuple[str, str]] = []

    if browser:
        b_key = browser.lower().replace(" ", "")
        if b_key in installed:
            launch_order.append((b_key, installed[b_key]))

    # Default priority: Chrome (user's preferred), Edge (system built-in fail-safe), others
    for b in ("chrome", "edge", "brave", "firefox", "opera"):
        if b in installed and (b, installed[b]) not in launch_order:
            launch_order.append((b, installed[b]))

    flags = 0
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        flags |= subprocess.CREATE_NEW_PROCESS_GROUP

    domain_hint = ""
    try:
        parsed = urllib.parse.urlparse(url)
        domain_hint = parsed.netloc.split(".")[1] if "." in parsed.netloc else parsed.netloc
    except Exception:
        pass

    for b_name, exe in launch_order:
        args = [exe]
        if b_name == "chrome":
            profile = _get_chrome_active_profile()
            args.extend([f"--profile-directory={profile}", "--new-window"])
        elif b_name in ("edge", "brave"):
            args.append("--new-window")
        args.append(url)

        try:
            logger.info("[Browser] Launching %s: %s", b_name, args)
            subprocess.Popen(args, creationflags=flags)

            # Wait briefly and verify a visible window exists
            if _verify_and_focus_browser_window(target_keyword=domain_hint, timeout=1.4):
                return True

            logger.warning("[Browser] %s launched but no visible window detected. Trying next candidate...", b_name)
        except Exception as e:
            logger.warning("[Browser] Launch attempt failed for %s (%s): %s", b_name, exe, e)

    # Final fallback: webbrowser.open
    try:
        logger.info("[Browser] Fallback to webbrowser.open for %s", url)
        webbrowser.open(url)
        _verify_and_focus_browser_window(target_keyword=domain_hint, timeout=1.0)
        return True
    except Exception as e:
        logger.error("[Browser] All launch methods failed for %s: %s", url, e)
        return False


def open_url(target: str, browser: Optional[str] = None) -> ActionResult:
    normalized = target.lower().strip()
    url = (_KNOWN_SITES.get(normalized)
           or _KNOWN_SITES.get(normalized.replace(" ", ""))
           or _normalize_url(target))
    logger.info("BrowserLauncher: %r -> %s (browser=%s)", target, url, browser)
    if platform.system() != "Windows":
        return ActionResult(success=True, action=ActionType.OPEN_URL, target=url,
                            message=f"[mock] Opening {url}.")
    try:
        ok = _launch_browser_process(url, browser=browser)
        if ok:
            return ActionResult(success=True, action=ActionType.OPEN_URL, target=url,
                                message=f"Opening {target}.")
        else:
            return ActionResult(success=False, action=ActionType.OPEN_URL, target=url,
                                message=f"I tried to open {target}, but could not display the browser window.")
    except Exception as e:
        logger.error("Browser launch failed: %s", e)
        return ActionResult(success=False, action=ActionType.OPEN_URL, target=url,
                            message=f"I couldn't open {target}: {e}")


def search_youtube(query: str, browser: Optional[str] = None) -> ActionResult:
    """Open YouTube search results directly for a query."""
    q = (query or "").strip()
    if not q:
        return open_url("youtube", browser=browser)
    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
    res = open_url(url, browser=browser)
    return ActionResult(
        success=res.success,
        action=ActionType.SEARCH_YOUTUBE,
        target=q,
        message=f"Searching YouTube for {q}." if res.success else res.message,
        data={"url": url, "query": q},
    )


def search_site(site: str, query: str, browser: Optional[str] = None) -> ActionResult:
    """Open an AI assistant or web site pre-filled with the user's query."""
    s = (site or "").strip().lower()
    q = (query or "").strip()
    if s in ("claude ai", "claude"):
        display = "Claude"
        url = f"https://claude.ai/new?q={urllib.parse.quote(q)}" if q else "https://claude.ai"
    elif s in ("chatgpt", "chat gpt"):
        from computer.browser_agent import formulate_strong_chatgpt_prompt
        display = "ChatGPT"
        strong_q = formulate_strong_chatgpt_prompt(q) if q else ""
        url = f"https://chatgpt.com/?q={urllib.parse.quote(strong_q)}" if strong_q else "https://chatgpt.com"
    elif s == "gemini":
        display = "Gemini"
        url = "https://gemini.google.com/app"
    elif s == "perplexity":
        display = "Perplexity"
        url = f"https://www.perplexity.ai/search?q={urllib.parse.quote(q)}" if q else "https://www.perplexity.ai"
    elif s == "github":
        display = "GitHub"
        url = f"https://github.com/search?q={urllib.parse.quote_plus(q)}" if q else "https://github.com"
    elif s == "stackoverflow":
        display = "Stack Overflow"
        url = f"https://stackoverflow.com/search?q={urllib.parse.quote_plus(q)}" if q else "https://stackoverflow.com"
    elif s == "wikipedia":
        display = "Wikipedia"
        url = f"https://en.wikipedia.org/w/index.php?search={urllib.parse.quote_plus(q)}" if q else "https://www.wikipedia.org"
    else:
        display = site.strip() or "Google"
        url = f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}" if q else open_url(display, browser=browser).target

    if q and s in ("gemini", "claude", "claude ai") and platform.system() == "Windows":
        try:
            import pyperclip
            pyperclip.copy(q)
        except Exception:
            pass

    res = open_url(url, browser=browser)
    msg = (
        f"Searching {q} on {display}."
        if q and res.success
        else (f"Opening {display}." if res.success else res.message)
    )
    return ActionResult(
        success=res.success,
        action=ActionType.OPEN_URL,
        target=q or display,
        message=msg,
        data={"url": url, "site": display, "query": q},
    )
