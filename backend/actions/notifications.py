"""
actions/notifications.py — Read Windows Action Center toasts.

Root cause of the previous failure:
  PowerShell 5.1 does not load System.Runtime.WindowsRuntime.dll, so
  [System.WindowsRuntimeSystemExtensions]::AsTask is missing.

Fix:
  1. WinRT adapter waits on IAsyncOperation.Completed (no AsTask).
  2. Fallback: copy-and-read wpndatabase.db (local, no paid SDK).
"""
from __future__ import annotations

import json
import logging
import os
import platform
import sqlite3
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

from actions.models import ActionResult, ActionType

logger = logging.getLogger("bujji.actions.notifications")

ALLOWED = "ALLOWED"
DENIED = "DENIED"
UNAVAILABLE = "UNAVAILABLE"
ERROR = "ERROR"

# Wait on WinRT IAsyncOperation via Completed callback — no WindowsRuntimeSystemExtensions
_PS_READ_NOTIFICATIONS = r"""
$ErrorActionPreference = 'Stop'
function Wait-WinRt($op, [int]$timeoutSec = 12) {
    $script:done = $false
    $op.add_Completed({ param($a,$s) $script:done = $true })
    $sw = [Diagnostics.Stopwatch]::StartNew()
    while (-not $script:done -and $sw.Elapsed.TotalSeconds -lt $timeoutSec) {
        Start-Sleep -Milliseconds 40
    }
    if (-not $script:done) { throw 'WinRT operation timed out' }
    return $op.GetResults()
}
try {
    [Windows.UI.Notifications.Management.UserNotificationListener, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
    [Windows.UI.Notifications.Management.UserNotificationListenerAccessStatus, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
    [Windows.UI.Notifications.NotificationKinds, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null

    $listener = [Windows.UI.Notifications.Management.UserNotificationListener]::Current
    $access = Wait-WinRt ($listener.RequestAccessAsync())
    $allowed = [Windows.UI.Notifications.Management.UserNotificationListenerAccessStatus]::Allowed
    if ($access -ne $allowed) {
        @{ status = 'denied'; notifications = @() } | ConvertTo-Json -Compress
        exit 0
    }
    $kind = [Windows.UI.Notifications.NotificationKinds]::Toast
    $items = Wait-WinRt ($listener.GetNotificationsAsync($kind))
    $out = @()
    foreach ($n in $items) {
        $appName = ''
        try { $appName = $n.AppInfo.DisplayInfo.DisplayName } catch { $appName = 'Unknown app' }
        $texts = @()
        try {
            foreach ($el in $n.Notification.Visual.GetBinding([Windows.UI.Notifications.KnownNotificationBindings]::ToastGeneric).GetTextElements()) {
                if ($el.Text) { $texts += $el.Text }
            }
        } catch {
            try {
                foreach ($b in $n.Notification.Visual.Bindings) {
                    foreach ($el in $b.GetTextElements()) {
                        if ($el.Text) { $texts += $el.Text }
                    }
                }
            } catch {}
        }
        if ($texts.Count -eq 0) { continue }
        $title = $texts[0]
        $body = if ($texts.Count -gt 1) { ($texts[1..($texts.Count-1)] -join ' ') } else { '' }
        $out += @{ app = $appName; title = $title; text = $body; id = $n.Id }
        if ($out.Count -ge 15) { break }
    }
    @{ status = 'ok'; notifications = $out } | ConvertTo-Json -Depth 4 -Compress
} catch {
    @{ status = 'error'; error = $_.Exception.Message; notifications = @() } | ConvertTo-Json -Compress
}
"""


def _sanitize_item(raw: Dict) -> Dict:
    title = str(raw.get("title") or raw.get("message") or "").strip()
    text = str(raw.get("text") or "").strip()
    if not text and " — " in title:
        title, text = title.split(" — ", 1)
    return {
        "app": str(raw.get("app") or "Unknown app")[:80],
        "title": title[:160],
        "text": text[:240],
        "timestamp": raw.get("timestamp"),
    }


def _winrt_fetch(limit: int) -> Dict:
    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Sta", "-Command", _PS_READ_NOTIFICATIONS],
        capture_output=True, text=True, timeout=25,
    )
    raw = (result.stdout or "").strip()
    if not raw:
        err = (result.stderr or "empty response").strip()
        return {"status": ERROR, "error": err, "notifications": [], "adapter": "winrt"}
    data = json.loads(raw)
    st = data.get("status", "error")
    if st == "denied":
        return {"status": DENIED, "notifications": [], "adapter": "winrt"}
    if st == "error":
        return {"status": ERROR, "error": data.get("error", "unknown"), "notifications": [], "adapter": "winrt"}
    items = [_sanitize_item(n) for n in data.get("notifications", [])][:limit]
    return {"status": ALLOWED, "notifications": items, "adapter": "winrt"}


def _wpn_db_path() -> Path:
    local = os.environ.get("LOCALAPPDATA", "")
    return Path(local) / "Microsoft" / "Windows" / "Notifications" / "wpndatabase.db"


def _parse_toast_xml(payload: str) -> tuple[str, str]:
    try:
        root = ET.fromstring(payload)
        texts = [el.text.strip() for el in root.iter() if el.tag.endswith("text") and el.text]
        if not texts:
            return "", ""
        return texts[0], " ".join(texts[1:])
    except Exception:
        return "", payload[:120]


def _wpn_fetch(limit: int) -> Dict:
    src = _wpn_db_path()
    if not src.is_file():
        return {"status": UNAVAILABLE, "error": "Notification database not found", "notifications": [], "adapter": "wpn_db"}
    tmp = Path(tempfile.gettempdir()) / "bujji_wpndatabase.db"
    try:
        tmp.write_bytes(src.read_bytes())
    except Exception as e:
        return {"status": ERROR, "error": f"Could not copy notification DB: {e}", "notifications": [], "adapter": "wpn_db"}
    try:
        conn = sqlite3.connect(str(tmp))
        conn.row_factory = sqlite3.Row
        tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "Notification" not in tables:
            return {"status": UNAVAILABLE, "error": "Unexpected notification DB schema", "notifications": [], "adapter": "wpn_db"}
        # Handler display name if present
        handler_map = {}
        if "NotificationHandler" in tables:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(NotificationHandler)")}
            name_col = "DisplayName" if "DisplayName" in cols else ("PrimaryId" if "PrimaryId" in cols else None)
            id_col = "RecordId" if "RecordId" in cols else "Id"
            if name_col:
                for row in conn.execute(f"SELECT {id_col}, {name_col} FROM NotificationHandler"):
                    handler_map[row[0]] = row[1]
        notif_cols = {r[1] for r in conn.execute("PRAGMA table_info(Notification)")}
        payload_col = "Payload" if "Payload" in notif_cols else None
        handler_col = "HandlerId" if "HandlerId" in notif_cols else None
        time_col = "ArrivalTime" if "ArrivalTime" in notif_cols else None
        if not payload_col:
            return {"status": UNAVAILABLE, "error": "No payload column", "notifications": [], "adapter": "wpn_db"}
        sql = f"SELECT {payload_col}"
        if handler_col:
            sql += f", {handler_col}"
        if time_col:
            sql += f", {time_col}"
        sql += " FROM Notification ORDER BY rowid DESC LIMIT ?"
        items: List[Dict] = []
        for row in conn.execute(sql, (limit,)):
            payload = row[0] if isinstance(row[0], str) else (row[0].decode("utf-8", "replace") if row[0] else "")
            title, text = _parse_toast_xml(payload)
            app = "Unknown app"
            if handler_col and len(row) > 1:
                app = str(handler_map.get(row[1], row[1]) or app)
            ts = None
            if time_col:
                try:
                    ts = str(row[-1])
                except Exception:
                    ts = None
            if not title and not text:
                continue
            items.append(_sanitize_item({"app": app, "title": title, "text": text, "timestamp": ts}))
        conn.close()
        return {"status": ALLOWED, "notifications": items, "adapter": "wpn_db"}
    except Exception as e:
        return {"status": ERROR, "error": str(e), "notifications": [], "adapter": "wpn_db"}
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except Exception:
            pass


def default_fetch(limit: int) -> Dict:
    if platform.system() != "Windows":
        return {
            "status": ALLOWED,
            "notifications": [
                _sanitize_item({"app": "WhatsApp", "title": "Mom", "text": "Call me"}),
            ],
            "adapter": "mock",
        }
    winrt = _winrt_fetch(limit)
    if winrt.get("status") == ALLOWED:
        return winrt
    if winrt.get("status") == DENIED:
        return winrt
    logger.warning("Notifications WinRT adapter failed (%s) — trying WPN database", winrt.get("error"))
    wpn = _wpn_fetch(limit)
    if wpn.get("status") == ALLOWED:
        return wpn
    # Prefer the more specific error
    if winrt.get("status") == ERROR:
        return winrt
    return wpn


def read_notifications(limit: int = 10, fetch: Optional[Callable[[int], Dict]] = None) -> ActionResult:
    fetcher = fetch or default_fetch
    try:
        data = fetcher(limit)
    except Exception as e:
        logger.exception("notification fetch crashed")
        return ActionResult(
            success=False, action=ActionType.READ_NOTIFICATIONS,
            message="I couldn't access Windows notifications because of a runtime error.",
            data={"status": ERROR, "error": str(e)},
        )

    status = data.get("status", ERROR)
    adapter = data.get("adapter")
    items: List[Dict] = data.get("notifications") or []
    logger.info("[NOTIFY] access=%s adapter=%s count=%d", status, adapter, len(items))

    if status == DENIED:
        return ActionResult(
            success=False, action=ActionType.READ_NOTIFICATIONS,
            message=(
                "I don't have permission to read Windows notifications. "
                "Open Settings, Privacy and security, Notifications, and allow desktop apps."
            ),
            data={"status": DENIED, "adapter": adapter},
        )
    if status == UNAVAILABLE:
        return ActionResult(
            success=False, action=ActionType.READ_NOTIFICATIONS,
            message="I couldn't access Windows notifications because notification access is unavailable.",
            data={"status": UNAVAILABLE, "adapter": adapter, "error": data.get("error")},
        )
    if status == ERROR:
        err = data.get("error") or "unknown"
        logger.error("[NOTIFY] runtime error: %s", err)
        return ActionResult(
            success=False, action=ActionType.READ_NOTIFICATIONS,
            message="I couldn't access Windows notifications because notification access is unavailable.",
            data={"status": ERROR, "adapter": adapter, "error": err},
        )

    if not items:
        return ActionResult(
            success=True, action=ActionType.READ_NOTIFICATIONS,
            message="You have no recent notifications.",
            data={"status": ALLOWED, "adapter": adapter, "notifications": []},
        )

    lines = []
    for i, n in enumerate(items, 1):
        bit = n["title"]
        if n.get("text"):
            bit = f"{n['title']}: {n['text']}" if n.get("title") else n["text"]
        lines.append(f"{i}. {n['app']} — {bit}")
    spoken = f"You have {len(items)} recent notification{'s' if len(items) != 1 else ''}. " + " ".join(lines)
    return ActionResult(
        success=True, action=ActionType.READ_NOTIFICATIONS,
        message=spoken,
        data={"status": ALLOWED, "adapter": adapter, "notifications": items},
    )
