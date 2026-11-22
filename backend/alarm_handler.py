"""
alarm_handler.py — OS-triggered alarm action.

Windows Task Scheduler starts this process even if Bujji's voice loop is not running.
Only accepts --alarm-id (int) and --db (path). No free-form shell.
"""
from __future__ import annotations

import argparse
import ctypes
import logging
import sqlite3
import sys
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("bujji.alarm_handler")


def _toast(title: str, msg: str) -> None:
    ps = (
        "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null; "
        "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] | Out-Null; "
        "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
        "$xml.LoadXml('<toast><visual><binding template=\"ToastGeneric\">"
        "<text>' + [Security.SecurityElement]::Escape('%s') + '</text>"
        "<text>' + [Security.SecurityElement]::Escape('%s') + '</text>"
        "</binding></visual></toast>'); "
        "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
        "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier('Bujji AI').Show($toast)"
        % (title.replace("%", ""), msg.replace("%", "")[:120])
    )
    import subprocess
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps], timeout=10)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--alarm-id", type=int, required=True)
    p.add_argument("--db", type=str, required=True)
    args = p.parse_args()
    db = Path(args.db)
    if not db.is_file():
        logger.error("alarm db missing: %s", db)
        return 1
    conn = sqlite3.connect(str(db))
    row = conn.execute(
        "SELECT id, message, active, COALESCE(event_type, 'alarm') FROM reminders WHERE id=?",
        (args.alarm_id,),
    ).fetchone()
    if not row or not row[2]:
        logger.info("event #%s inactive or missing — skip", args.alarm_id)
        return 0
    msg = row[1] or "Alarm"
    etype = str(row[3]).lower()

    # 1. Loud audible alert on device speakers
    try:
        import winsound
        for _ in range(3):
            winsound.Beep(1200, 250)
            winsound.Beep(1600, 350)
    except Exception:
        try:
            import ctypes
            for _ in range(3):
                ctypes.windll.user32.MessageBeep(0x30)
        except Exception:
            pass

    # 2. Native Windows Toast notification on device desktop
    title = "Bujji Timer" if etype == "timer" else "Bujji Alarm"
    body = f"Time's up! {msg}" if etype == "timer" else f"Alarm ringing! {msg}"
    shown = False
    try:
        from winotify import Notification
        toast = Notification(app_id="Bujji AI", title=title, msg=body, duration="long")
        toast.show()
        shown = True
    except Exception:
        pass
    if not shown:
        try:
            _toast(title, body)
        except Exception as e:
            logger.warning("toast failed: %s", e)

    # 3. Open Windows device Clock / Alarm / Timer app on screen
    try:
        import os
        clock_tab = "timer" if etype == "timer" else "alarm"
        os.startfile(f"ms-clock:{clock_tab}")
    except Exception:
        pass

    conn.execute(
        "UPDATE reminders SET active=0, fired_at=datetime('now') WHERE id=?",
        (args.alarm_id,),
    )
    conn.commit()
    conn.close()
    print(f"Bujji {etype} #{args.alarm_id} fired on device: {msg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
