"""
tools/system_tools.py -- Deterministic tools for real-world data.

Every function here:
  - Runs locally, no network required (except weather, clearly marked)
  - Returns a plain English string ready for LLM injection
  - Never raises -- returns an error string on failure
  - Has zero dependency on TTS, STT, or LLM modules

Tools defined here:
  datetime_tool   -- current date + time from system clock
  battery_tool    -- battery level, charging status
  system_info_tool -- CPU, RAM, disk usage
  clipboard_tool  -- read current clipboard text
  weather_tool    -- (placeholder -- needs API key, see docstring)
"""

from __future__ import annotations

import logging
import os
import platform
import re
import subprocess
from datetime import datetime
from typing import Optional

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# datetime_tool
# ─────────────────────────────────────────────────────────────────────────────

def datetime_tool(user_text: str = "") -> str:
    """Return current date and time from the system clock."""
    now = datetime.now()
    text = user_text.lower()
    is_telugu = any("\u0C00" <= ch <= "\u0C7F" for ch in user_text) or any(
        w in text for w in ["samayam", "tedi", "eeroju", "varam", "roju", "entha", "enti", "cheppu"]
    )
    wants_time = any(w in text for w in ["time", "clock", "hour", "minute", "సమయం", "samayam", "ganta", "టైమ్"])
    wants_date = any(w in text for w in ["date", "day", "month", "year", "today", "tomorrow", "yesterday", "తేదీ", "tedi", "eeroju", "varam", "roju", "డేట్"])

    day_name = now.strftime("%A")           # Monday
    date_str = now.strftime("%B %d, %Y")   # July 28, 2026
    time_str = now.strftime("%I:%M %p")     # 06:15 PM

    if is_telugu:
        if wants_time and not wants_date:
            return f"ప్రస్తుతం సమయం {time_str}."
        elif wants_date and not wants_time:
            return f"ఈ రోజు {day_name}, {date_str}."
        else:
            return f"ఈ రోజు తేదీ {date_str}, మరియు సమయం {time_str}."
    else:
        if wants_time and not wants_date:
            return f"The current time is {time_str}."
        elif wants_date and not wants_time:
            return f"Today is {day_name}, {date_str}."
        else:
            return f"The current date is {day_name}, {date_str}, and the time is {time_str}."

def battery_tool(user_text: str = "") -> str:
    """Return battery level and charging status via psutil."""
    try:
        import psutil
        batt = psutil.sensors_battery()
        if batt is None:
            return "This device does not appear to have a battery (desktop PC)."
        pct = round(batt.percent, 1)
        charging = batt.power_plugged
        secs_left = batt.secsleft

        status = "charging" if charging else "discharging"
        if secs_left == psutil.POWER_TIME_UNLIMITED:
            time_info = " and fully charged."
        elif secs_left == psutil.POWER_TIME_UNKNOWN or secs_left < 0:
            time_info = "."
        else:
            hours, rem = divmod(secs_left, 3600)
            mins = rem // 60
            if hours > 0:
                time_info = f", approximately {hours}h {mins}m remaining."
            else:
                time_info = f", approximately {mins} minutes remaining."

        return f"Battery is at {pct}%{', ' + status}{time_info}"
    except ImportError:
        return "psutil is not installed. Run: pip install psutil"
    except Exception as e:
        return f"Could not read battery status: {e}"


# ─────────────────────────────────────────────────────────────────────────────
# system_info_tool
# ─────────────────────────────────────────────────────────────────────────────

def _top_resource_processes(metric: str = "cpu", limit: int = 3) -> list[str]:
    """Return formatted top CPU or RAM consuming process names in ~0.2s."""
    import psutil
    import time as _time

    procs = []
    if metric == "cpu":
        # Prime per-process cpu_percent counters over a tiny 150ms window
        for p in psutil.process_iter(["pid", "name"]):
            try:
                if p.info["pid"] in (0, 4) or (p.info.get("name") or "").lower() in ("system idle process", "idle"):
                    continue
                p.cpu_percent(interval=None)
                procs.append(p)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        _time.sleep(0.15)
        scored = []
        cores = psutil.cpu_count(logical=True) or 1
        for p in procs:
            try:
                pct = (p.cpu_percent(interval=None) or 0.0) / cores
                name = (p.info.get("name") or "unknown").removesuffix(".exe")
                if pct > 0.1:
                    scored.append((pct, name))
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                pass
        # Aggregate duplicate worker processes (e.g. Chrome/Electron renderers)
        agg: dict[str, float] = {}
        for pct, name in scored:
            agg[name] = agg.get(name, 0.0) + pct
        top = sorted(agg.items(), key=lambda x: -x[1])[:limit]
        return [f"{n} ({v:.1f}%)" for n, v in top]

    # RAM
    agg_mem: dict[str, float] = {}
    for p in psutil.process_iter(["name", "memory_info"]):
        try:
            mi = p.info.get("memory_info")
            if mi is None:
                continue
            mb = mi.rss / (1024 * 1024)
            name = (p.info.get("name") or "unknown").removesuffix(".exe")
            if name.lower() in ("system idle process", "idle"):
                continue
            agg_mem[name] = agg_mem.get(name, 0.0) + mb
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    top = sorted(agg_mem.items(), key=lambda x: -x[1])[:limit]
    return [f"{n} ({v:.0f} MB)" for n, v in top]


def system_info_tool(user_text: str = "") -> str:
    """Return CPU, RAM, disk usage, and top consuming apps when asked."""
    try:
        import psutil
        text = user_text.lower()
        wants_procs = any(w in text for w in ["process", "processes", "app", "apps", "program", "using my", "consuming", "highest", "top"])

        parts = []

        # CPU
        if any(w in text for w in ["cpu", "processor", "performance", "system"]):
            cpu_pct = psutil.cpu_percent(interval=0.25)
            cpu_count = psutil.cpu_count(logical=True)
            msg = f"CPU usage is {cpu_pct}% across {cpu_count} logical cores"
            if wants_procs:
                top_cpu = _top_resource_processes("cpu", limit=3)
                if top_cpu:
                    msg += f". Top CPU apps: {', '.join(top_cpu)}"
            parts.append(msg)

        # RAM
        if any(w in text for w in ["ram", "memory", "mem", "system"]):
            mem = psutil.virtual_memory()
            used_gb = mem.used / 1e9
            total_gb = mem.total / 1e9
            msg = f"RAM usage is {mem.percent}% ({used_gb:.1f} GB used of {total_gb:.1f} GB)"
            if wants_procs and "cpu" not in text:
                top_ram = _top_resource_processes("ram", limit=3)
                if top_ram:
                    msg += f". Top memory apps: {', '.join(top_ram)}"
            parts.append(msg)

        # Disk
        if any(w in text for w in ["disk", "storage", "space", "drive", "system"]):
            disk = psutil.disk_usage("/")
            free_gb = disk.free / 1e9
            total_gb = disk.total / 1e9
            parts.append(
                f"Disk has {free_gb:.1f} GB free of {total_gb:.1f} GB total ({disk.percent}% used)"
            )

        # Top processes without explicit cpu/ram keyword
        if not parts and wants_procs:
            top_cpu = _top_resource_processes("cpu", limit=3)
            if top_cpu:
                parts.append(f"Top active apps by CPU: {', '.join(top_cpu)}")

        # Fallback: return all three
        if not parts:
            cpu_pct = psutil.cpu_percent(interval=0.25)
            mem = psutil.virtual_memory()
            disk = psutil.disk_usage("/")
            return (
                f"CPU: {cpu_pct}% | "
                f"RAM: {mem.percent}% ({mem.used / 1e9:.1f}/{mem.total / 1e9:.1f} GB) | "
                f"Disk: {disk.free / 1e9:.1f} GB free"
            )

        return ". ".join(parts) + "."

    except ImportError:
        return "psutil is not installed. Run: pip install psutil"
    except Exception as e:
        return f"Could not read system info: {e}"


# ─────────────────────────────────────────────────────────────────────────────
# clipboard_tool
# ─────────────────────────────────────────────────────────────────────────────

def clipboard_tool(user_text: str = "") -> str:
    """Read the current clipboard contents."""
    try:
        import pyperclip
        content = pyperclip.paste()
        if not content or not content.strip():
            return "The clipboard is currently empty."
        preview = content[:300]
        suffix = "..." if len(content) > 300 else ""
        return f"Clipboard contains: {preview}{suffix}"
    except ImportError:
        return "pyperclip is not installed. Run: pip install pyperclip"
    except Exception as e:
        return f"Could not read clipboard: {e}"


# ─────────────────────────────────────────────────────────────────────────────
# weather_tool (placeholder -- requires API key)
# ─────────────────────────────────────────────────────────────────────────────

def weather_tool(user_text: str = "") -> str:
    """Current weather via wttr.in (free, no API key, no paid SDK)."""
    import urllib.parse
    import urllib.request

    location = os.environ.get("BUJJI_LOCATION", "Hyderabad")
    encoded = urllib.parse.quote(location)
    url = f"https://wttr.in/{encoded}?format=%l:+%C+%t,+humidity+%h,+wind+%w"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "BujjiAI/1.0"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            body = resp.read().decode("utf-8", errors="replace").strip()
        if body:
            return f"Weather: {body}."
        return "Weather service returned an empty response."
    except Exception as e:
        return f"Could not fetch weather: {e}"


# ─────────────────────────────────────────────────────────────────────────────
# volume_tool
# ─────────────────────────────────────────────────────────────────────────────

def _get_master_volume_interface():
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    devices = AudioUtilities.GetSpeakers()
    if hasattr(devices, "EndpointVolume"):
        return devices.EndpointVolume
    from ctypes import cast, POINTER
    from comtypes import CLSCTX_ALL
    interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
    return cast(interface, POINTER(IAudioEndpointVolume))


def volume_tool(user_text: str = "") -> str:
    """Get or set system volume, mute, unmute, or adjust on Windows."""
    text = user_text.lower().strip()
    try:
        volume = _get_master_volume_interface()

        # Handle mute / unmute
        if "unmute" in text:
            volume.SetMute(0, None)
            current = round(volume.GetMasterVolumeLevelScalar() * 100)
            return f"System audio unmuted. Volume is at {current}%."

        if any(w in text for w in ("mute", "silence", "silent", "quiet")):
            volume.SetMute(1, None)
            return "System audio muted."

        # Parse explicit number: "set volume to 50" or "volume 70%" or "50%"
        match = re.search(r"(\d{1,3})\s*(?:percent|%)?", text)
        set_keywords = ["set", "change", "turn", "put", "make", "to"]
        if match and any(kw in text for kw in set_keywords):
            level = max(0, min(100, int(match.group(1))))
            volume.SetMute(0, None)
            volume.SetMasterVolumeLevelScalar(level / 100.0, None)
            return f"Volume set to {level}%."

        # Relative adjustments: "turn up", "louder", "increase", "volume up"
        if any(kw in text for kw in ("up", "louder", "increase", "raise", "boost", "higher")):
            delta = int(match.group(1)) if match else 10
            current = round(volume.GetMasterVolumeLevelScalar() * 100)
            new_level = min(100, current + delta)
            volume.SetMute(0, None)
            volume.SetMasterVolumeLevelScalar(new_level / 100.0, None)
            return f"Volume increased to {new_level}%."

        # Relative adjustments: "turn down", "softer", "decrease", "lower", "volume down"
        if any(kw in text for kw in ("down", "lower", "softer", "decrease", "reduce")):
            delta = int(match.group(1)) if match else 10
            current = round(volume.GetMasterVolumeLevelScalar() * 100)
            new_level = max(0, current - delta)
            volume.SetMasterVolumeLevelScalar(new_level / 100.0, None)
            return f"Volume decreased to {new_level}%."

        # Otherwise, report current volume and mute status
        current = round(volume.GetMasterVolumeLevelScalar() * 100)
        muted = bool(volume.GetMute())
        if muted:
            return f"System volume is muted (was at {current}% before mute)."
        return f"System volume is at {current}%."

    except ImportError:
        return "Volume control requires pycaw. Run: pip install pycaw comtypes."
    except Exception as e:
        return f"Could not read/set volume: {e}"
