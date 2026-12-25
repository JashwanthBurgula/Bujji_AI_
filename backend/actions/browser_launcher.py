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


_DOMAIN_RE = re.compile(
    r"^(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,}(?:/[^\s]*)?$"
)


def _normalize_url(target: str) -> str:
    target = target.strip()
    if target.startswith(("http://", "https://")):
        return target
    if target.startswith("www."):
        return "https://" + target
    if re.match(r"^[\w-]+\.[\w.-]+$", target):
        return "https://" + target
    return target


def validate_and_normalize_url(target: str) -> Tuple[bool, str, str]:
    """Validate a site alias, domain, or http(s) URL before launching any browser.

    Returns (is_valid, normalized_url, error_reason).
    Prose phrases like 'tell me a joke' or invalid schemes are strictly rejected.
    """
    raw = (target or "").strip()
    if not raw:
        return False, "", "empty URL target"
    if any(ch.isspace() for ch in raw):
        # Allow multi-word aliases only if explicitly in _KNOWN_SITES (e.g. 'whatsapp web', 'google maps')
        alias = _KNOWN_SITES.get(raw.lower())
        if alias:
            return True, alias, ""
        return False, "", f"target {raw!r} contains spaces and is not a known site"

    alias = _KNOWN_SITES.get(raw.lower())
    if alias:
        return True, alias, ""

    candidate = _normalize_url(raw)
    parsed = urllib.parse.urlparse(candidate)
    if parsed.scheme not in ("http", "https"):
        return False, "", f"unsupported or missing scheme for {raw!r}"
    if not parsed.netloc or "." not in parsed.netloc or any(ch.isspace() for ch in parsed.netloc):
        return False, "", f"invalid domain {parsed.netloc!r}"
    if parsed.hostname and not _DOMAIN_RE.match(parsed.hostname) and parsed.hostname != "localhost":
        return False, "", f"invalid hostname {parsed.hostname!r}"
    return True, candidate, ""


def _expected_site_keyword(target: str, url: str) -> str:
    """Derive a specific site/domain verification keyword (never generic 'chrome'/'edge')."""
    t_low = (target or "").strip().lower()
    if t_low in _KNOWN_SITES:
        return t_low.replace("web", "").replace("google ", "").strip() or t_low
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        parts = [p for p in host.split(".") if p and p not in ("www", "m", "com", "org", "in", "ai", "net", "co", "io")]
        if parts:
            return parts[0]
    except Exception:
        pass
    return t_low


def _get_foreground_hwnd() -> Optional[int]:
    """Capture currently focused window handle on Windows so background launches restore focus."""
    if platform.system() != "Windows":
        return None
    try:
        import ctypes

        hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        return hwnd or None
    except Exception:
        return None


def _restore_foreground_hwnd(hwnd: Optional[int]) -> None:
    if not hwnd or platform.system() != "Windows":
        return
    try:
        from computer.windows_agent import windows_agent

        windows_agent.focus_window(hwnd)
    except Exception as exc:
        logger.debug("[Browser] Could not restore previous focus hwnd=%s: %s", hwnd, exc)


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


def _verify_and_focus_browser_window(
    target_keyword: str = "",
    timeout: float = 2.0,
    *,
    show_foreground: bool = False,
    prev_hwnd: Optional[int] = None,
) -> bool:
    """Verify a window matching the expected site/domain keyword opened.

    Never accepts an arbitrary unrelated browser window as proof of success.
    Only focuses the browser tab when show_foreground=True; otherwise restores prev_hwnd.
    """
    if platform.system() != "Windows":
        return True
    kw = (target_keyword or "").strip().lower()
    if not kw:
        return False
    try:
        from computer.windows_agent import windows_agent

        end_time = time.time() + timeout
        while time.time() < end_time:
            windows = windows_agent.get_open_windows()
            for w in windows:
                title_low = w.get("title", "").lower()
                if kw in title_low and "err_" not in title_low:
                    if show_foreground:
                        windows_agent.focus_window(w["hwnd"])
                    elif prev_hwnd and prev_hwnd != w.get("hwnd"):
                        _restore_foreground_hwnd(prev_hwnd)
                    logger.info(
                        "[Browser] Verified window %r for keyword=%r (fg=%s)",
                        w.get("title"),
                        kw,
                        show_foreground,
                    )
                    return True
            time.sleep(0.15)
    except Exception as e:
        logger.warning("[Browser] Error verifying browser window for %r: %s", kw, e)
    if not show_foreground and prev_hwnd:
        _restore_foreground_hwnd(prev_hwnd)
    return False


def _launch_browser_process(
    url: str,
    browser: Optional[str] = None,
    *,
    target_keyword: str = "",
    show_foreground: bool = False,
) -> bool:
    """
    Launch browser with robust Windows process creation, profile handling,
    honest site-title verification, and focus discipline (background by default).
    """
    if platform.system() != "Windows":
        try:
            webbrowser.open(url)
            return True
        except Exception:
            return False

    prev_hwnd = _get_foreground_hwnd()
    installed = _get_installed_browsers()
    launch_order: List[Tuple[str, str]] = []

    if browser:
        b_key = browser.lower().replace(" ", "")
        if b_key in installed:
            launch_order.append((b_key, installed[b_key]))

    for b in ("chrome", "edge", "brave", "firefox", "opera"):
        if b in installed and (b, installed[b]) not in launch_order:
            launch_order.append((b, installed[b]))

    flags = 0
    if hasattr(subprocess, "CREATE_NEW_PROCESS_GROUP"):
        flags |= subprocess.CREATE_NEW_PROCESS_GROUP

    domain_hint = target_keyword or _expected_site_keyword("", url)

    for b_name, exe in launch_order:
        args = [exe]
        if b_name == "chrome":
            profile = _get_chrome_active_profile()
            args.extend([f"--profile-directory={profile}", "--new-window"])
            if not show_foreground:
                args.append("--start-minimized")
        elif b_name in ("edge", "brave"):
            args.append("--new-window")
            if not show_foreground:
                args.append("--start-minimized")
        args.append(url)

        try:
            logger.info("[Browser] Launching %s (fg=%s): %s", b_name, show_foreground, url)
            subprocess.Popen(args, creationflags=flags)

            if _verify_and_focus_browser_window(
                target_keyword=domain_hint,
                timeout=2.2,
                show_foreground=show_foreground,
                prev_hwnd=prev_hwnd,
            ):
                return True

            logger.warning(
                "[Browser] %s window title did not verify keyword=%r. Trying next candidate...",
                b_name,
                domain_hint,
            )
        except Exception as e:
            logger.warning("[Browser] Launch attempt failed for %s (%s): %s", b_name, exe, e)

    # Final fallback: webbrowser.open — STILL must pass honest window verification!
    try:
        logger.info("[Browser] Fallback to webbrowser.open for %s", url)
        webbrowser.open(url)
        return _verify_and_focus_browser_window(
            target_keyword=domain_hint,
            timeout=1.5,
            show_foreground=show_foreground,
            prev_hwnd=prev_hwnd,
        )
    except Exception as e:
        logger.error("[Browser] All launch methods failed for %s: %s", url, e)
        return False


def open_url(
    target: str,
    browser: Optional[str] = None,
    *,
    show_foreground: bool = False,
) -> ActionResult:
    valid, url, reason = validate_and_normalize_url(target)
    if not valid:
        logger.warning("BrowserLauncher rejected invalid URL target %r: %s", target, reason)
        return ActionResult(
            success=False,
            action=ActionType.OPEN_URL,
            target=target,
            message=f"I didn't open that because {reason}.",
        )

    keyword = _expected_site_keyword(target, url)
    logger.info(
        "BrowserLauncher: %r -> %s (browser=%s, keyword=%r, fg=%s)",
        target,
        url,
        browser,
        keyword,
        show_foreground,
    )
    if platform.system() != "Windows":
        return ActionResult(
            success=True,
            action=ActionType.OPEN_URL,
            target=url,
            message=f"[mock] Opening {url}.",
        )
    try:
        ok = _launch_browser_process(
            url,
            browser=browser,
            target_keyword=keyword,
            show_foreground=show_foreground,
        )
        if ok:
            return ActionResult(
                success=True,
                action=ActionType.OPEN_URL,
                target=url,
                message=f"Opening {target}.",
            )
        return ActionResult(
            success=False,
            action=ActionType.OPEN_URL,
            target=url,
            message=f"I tried to open {target}, but could not verify that {keyword} loaded.",
        )
    except Exception as e:
        logger.error("Browser launch failed: %s", e)
        return ActionResult(
            success=False,
            action=ActionType.OPEN_URL,
            target=url,
            message=f"I couldn't open {target}: {e}",
        )


def search_youtube(
    query: str,
    browser: Optional[str] = None,
    *,
    show_foreground: bool = False,
) -> ActionResult:
    """Open YouTube search results directly for a query."""
    q = (query or "").strip()
    if not q:
        return open_url("youtube", browser=browser, show_foreground=show_foreground)
    url = f"https://www.youtube.com/results?search_query={urllib.parse.quote_plus(q)}"
    res = open_url(url, browser=browser, show_foreground=show_foreground)
    return ActionResult(
        success=res.success,
        action=ActionType.SEARCH_YOUTUBE,
        target=q,
        message=f"Searching YouTube for {q}." if res.success else res.message,
        data={"url": url, "query": q},
    )


def search_site(
    site: str,
    query: str,
    browser: Optional[str] = None,
    *,
    show_foreground: bool = False,
) -> ActionResult:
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
        if q:
            url = f"https://www.google.com/search?q={urllib.parse.quote_plus(q)}"
        else:
            fallback_res = open_url(display, browser=browser, show_foreground=show_foreground)
            if not fallback_res.success:
                return fallback_res
            url = fallback_res.target

    if q and s in ("gemini", "claude", "claude ai") and platform.system() == "Windows":
        try:
            import pyperclip
            pyperclip.copy(q)
        except Exception:
            pass

    res = open_url(url, browser=browser, show_foreground=show_foreground)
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
