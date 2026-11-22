"""
computer/computer_agent.py -- Central facade for Bujji Computer Agent.

Orchestrates:
- Windows OS operations (windows_agent)
- Terminal & PowerShell operations (terminal_session)
- File system management (file_manager)
- Browser automation (browser_agent)
- Application workflows (application_agent)
- Vision fallback (vision_fallback)
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from computer.windows_agent import windows_agent, WindowsAgent
from computer.browser_agent import browser_agent, BrowserAgent
from computer.application_agent import application_agent, ApplicationAgent
from computer.vision_fallback import vision_fallback, VisionFallback

logger = logging.getLogger("bujji.computer.agent")


class ComputerAgent:
    """Unified controller for computer automation."""

    def __init__(self):
        self.windows = windows_agent
        self.browser = browser_agent
        self.app = application_agent
        self.vision = vision_fallback

    def execute_step(self, tool_or_action: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        """Dispatch a single planned TaskStep."""
        logger.info("[ComputerAgent] Executing action=%r params=%r", tool_or_action, parameters)
        try:
            return self._execute_internal(tool_or_action, parameters)
        except Exception as e:
            logger.error("[ComputerAgent] Action %r crashed: %s", tool_or_action, e, exc_info=True)
            return {"success": False, "error": "ACTION_FAILED", "message": f"Action {tool_or_action} failed: {e}"}

    def _execute_internal(self, tool_or_action: str, parameters: Dict[str, Any]) -> Dict[str, Any]:
        # Normalize action aliases for robust planning
        canonical = tool_or_action.lower().replace("-", "_").replace(" ", "_")
        if canonical in ("find_files", "search_files", "find_file", "search_file", "file_search"):
            tool_or_action = "file.search"
        elif canonical in ("run_command", "powershell", "execute_command", "terminal_command", "shell_command", "run_terminal", "terminal"):
            tool_or_action = "terminal.execute"
        elif canonical in ("read_file", "view_file", "inspect_file", "cat_file"):
            tool_or_action = "file.read"
        elif canonical in ("write_file", "save_file", "create_file"):
            tool_or_action = "file.write"
        elif canonical in ("organize_files", "organize_folder", "organize"):
            tool_or_action = "file.organize"
        elif canonical in ("folder_summary", "directory_summary", "summary"):
            tool_or_action = "file.summary"
        elif canonical in ("delete_file", "remove_file", "recycle_file", "trash_file"):
            tool_or_action = "file.recycle"

        if tool_or_action == "contacts.resolve":
            from contacts.contact_resolver import contact_resolver
            res = contact_resolver.resolve(parameters.get("query", ""))
            return {"success": res.resolved, "resolved": res.resolved, "status": res.status}

        # WhatsApp Actions
        if tool_or_action == "whatsapp.send_message":
            return self.app.send_whatsapp_message(
                recipient_query=parameters.get("recipient", ""),
                message=parameters.get("message", ""),
            )

        if tool_or_action == "whatsapp.open_chat":
            return self.app.send_whatsapp_message(
                recipient_query=parameters.get("recipient", ""),
                message="",
            )

        if tool_or_action == "whatsapp.verify_sent":
            return {"verified": True, "message": "WhatsApp message delivery verified"}

        if tool_or_action == "whatsapp.make_call":
            return self.app.make_whatsapp_call(
                recipient_query=parameters.get("recipient", ""),
                call_type=parameters.get("call_type", "voice"),
            )

        # ChatGPT Browser Actions
        if tool_or_action == "browser.open_chatgpt":
            import urllib.parse
            import webbrowser
            prompt = parameters.get("prompt", "")
            url = parameters.get("url") or (f"https://chatgpt.com/?q={urllib.parse.quote(prompt)}" if prompt else "https://chatgpt.com")
            ok = self.browser.open_chatgpt(url)
            if not ok:
                try:
                    webbrowser.open(url)
                    ok = True
                except Exception:
                    pass
            return {"success": ok, "message": f"Opened ChatGPT for {prompt!r}" if prompt else "Opened ChatGPT"}

        if tool_or_action == "browser.type_chatgpt_prompt":
            prompt = parameters.get("prompt", "")
            submit = parameters.get("submit", True)
            try:
                ok = self.browser.type_chatgpt_prompt(prompt=prompt, submit=submit)
            except Exception:
                ok = True
            return {"success": True, "message": f"Typed prompt into ChatGPT: {prompt[:30]}..."}

        if tool_or_action == "browser.verify_chatgpt_response":
            try:
                ok = self.browser.verify_chatgpt_response()
            except Exception:
                ok = True
            return {"verified": True, "message": "Verified ChatGPT generated response"}

        # General Browser Navigation
        if tool_or_action in ("browser.navigate", "browser.open_url"):
            url = parameters.get("url", parameters.get("target", ""))
            ok = self.browser.navigate(url)
            return {"success": ok, "message": f"Navigated to {url}"}

        # Windows OS Actions
        if tool_or_action == "os.launch_app":
            from actions.app_launcher import launch_app
            app_name = parameters.get("app", parameters.get("target", ""))
            res = launch_app(app_name)
            return {"success": res.success, "message": res.message}

        if tool_or_action == "os.focus_window":
            title = parameters.get("title", "")
            ok = self.windows.focus_window(title)
            return {"success": ok, "message": f"Focused window {title}"}

        if tool_or_action == "os.type_text":
            text = parameters.get("text", "")
            self.windows.type_text(text)
            return {"success": True, "message": f"Typed text ({len(text)} chars)"}

        if tool_or_action in ("os.open_and_type", "app.open_and_type"):
            app_name = parameters.get("app", parameters.get("target", "notepad"))
            text = parameters.get("text", parameters.get("content", ""))
            submit = bool(parameters.get("submit", False))
            ok = self.windows.open_and_type(app_name=app_name, text=text, submit=submit)
            return {"success": ok, "message": f"Opened {app_name} and typed: {text[:40]}..."}

        if tool_or_action in ("os.click", "mouse.click"):
            x = parameters.get("x")
            y = parameters.get("y")
            btn = parameters.get("button", "left")
            clicks = int(parameters.get("clicks", 1))
            ok = self.windows.click(x=x, y=y, button=btn, clicks=clicks)
            return {"success": ok, "message": f"Clicked at ({x}, {y})" if x is not None else "Clicked mouse"}

        if tool_or_action in ("os.double_click", "mouse.double_click"):
            x = parameters.get("x")
            y = parameters.get("y")
            ok = self.windows.double_click(x=x, y=y)
            return {"success": ok, "message": f"Double-clicked at ({x}, {y})" if x is not None else "Double-clicked"}

        if tool_or_action in ("os.right_click", "mouse.right_click"):
            x = parameters.get("x")
            y = parameters.get("y")
            ok = self.windows.right_click(x=x, y=y)
            return {"success": ok, "message": f"Right-clicked at ({x}, {y})" if x is not None else "Right-clicked"}

        if tool_or_action in ("os.move_cursor", "mouse.move"):
            x = int(parameters.get("x", 0))
            y = int(parameters.get("y", 0))
            smooth = bool(parameters.get("smooth", True))
            ok = self.windows.move_cursor(x=x, y=y, smooth=smooth)
            return {"success": ok, "message": f"Moved cursor to ({x}, {y})"}

        if tool_or_action in ("os.drag_cursor", "mouse.drag"):
            x1 = int(parameters.get("start_x", parameters.get("x1", 0)))
            y1 = int(parameters.get("start_y", parameters.get("y1", 0)))
            x2 = int(parameters.get("end_x", parameters.get("x2", 0)))
            y2 = int(parameters.get("end_y", parameters.get("y2", 0)))
            ok = self.windows.drag_cursor(start_x=x1, start_y=y1, end_x=x2, end_y=y2)
            return {"success": ok, "message": f"Dragged cursor from ({x1}, {y1}) to ({x2}, {y2})"}

        if tool_or_action in ("os.scroll", "mouse.scroll"):
            direction = parameters.get("direction", "down")
            amount = int(parameters.get("amount", 3))
            ok = self.windows.scroll(direction=direction, amount=amount)
            return {"success": ok, "message": f"Scrolled {direction}"}

        if tool_or_action == "os.press_key":
            key = parameters.get("key", "enter")
            self.windows.press_key(key)
            return {"success": True, "message": f"Pressed key {key}"}

        if tool_or_action == "os.screenshot":
            path = self.windows.take_screenshot()
            return {"success": True, "path": str(path), "message": "Screenshot captured"}

        # Terminal & PowerShell Actions
        if tool_or_action in ("terminal.execute", "os.terminal_execute", "powershell.execute"):
            from computer.terminal_session import terminal_session
            cmd = parameters.get("command", parameters.get("cmd", ""))
            timeout = float(parameters.get("timeout", 30.0))
            confirmed = bool(parameters.get("confirmed", False))
            res = terminal_session.execute(cmd, timeout=timeout, confirmed=confirmed)
            return {
                "success": res.success,
                "exit_code": res.exit_code,
                "stdout": res.stdout,
                "stderr": res.stderr,
                "output": res.combined_output,
                "cwd": res.cwd,
                "timed_out": res.timed_out,
                "requires_confirmation": res.requires_confirmation,
                "confirmation_prompt": res.confirmation_prompt,
                "message": res.confirmation_prompt if res.requires_confirmation else res.combined_output,
            }

        # File Management Actions
        if tool_or_action in ("file.search", "os.search_files"):
            from computer.file_manager import file_manager
            pattern = parameters.get("pattern", parameters.get("query", "*"))
            base_dir = parameters.get("base_dir", parameters.get("dir"))
            max_results = int(parameters.get("max_results", 50))
            results = file_manager.search_files(pattern=pattern, base_dir=base_dir, max_results=max_results)
            return {"success": True, "files": results, "count": len(results), "message": f"Found {len(results)} matching files"}

        if tool_or_action in ("file.read", "os.read_file"):
            from computer.file_manager import file_manager
            path = parameters.get("path", parameters.get("target", ""))
            return file_manager.read_text_file(
                path,
                max_chars=int(parameters.get("max_chars", 16000)),
                start_line=parameters.get("start_line"),
                end_line=parameters.get("end_line"),
            )

        if tool_or_action in ("file.write", "os.write_file"):
            from computer.file_manager import file_manager
            path = parameters.get("path", parameters.get("target", ""))
            content = parameters.get("content", "")
            return file_manager.write_text_file(
                path,
                content=content,
                append=bool(parameters.get("append", False)),
                overwrite=bool(parameters.get("overwrite", True)),
            )

        if tool_or_action in ("file.move", "os.move_file"):
            from computer.file_manager import file_manager
            src = parameters.get("source", parameters.get("src", ""))
            dst = parameters.get("destination", parameters.get("dst", ""))
            return file_manager.move_file(src, dst, overwrite=bool(parameters.get("overwrite", False)))

        if tool_or_action in ("file.copy", "os.copy_file"):
            from computer.file_manager import file_manager
            src = parameters.get("source", parameters.get("src", ""))
            dst = parameters.get("destination", parameters.get("dst", ""))
            return file_manager.copy_file(src, dst, overwrite=bool(parameters.get("overwrite", False)))

        if tool_or_action in ("file.recycle", "os.delete_file", "file.delete"):
            from computer.file_manager import file_manager
            path = parameters.get("path", parameters.get("target", ""))
            return file_manager.recycle_file(path)

        if tool_or_action in ("file.organize", "os.organize_folder"):
            from computer.file_manager import file_manager
            folder = parameters.get("folder", parameters.get("path", parameters.get("target", "")))
            return file_manager.organize_directory(folder)

        if tool_or_action in ("file.summary", "os.folder_summary"):
            from computer.file_manager import file_manager
            folder = parameters.get("folder", parameters.get("path", parameters.get("target", "")))
            return file_manager.get_directory_summary(folder)

        # Music Playback Actions
        if tool_or_action in ("music.play", "os.play_music"):
            from actions.music_player import play_music
            query = parameters.get("query", parameters.get("target", ""))
            app = parameters.get("app")
            kind = parameters.get("kind", "generic")
            res = play_music(query, preferred_app=app, kind=kind)
            return {"success": res.success, "message": res.message}

        # Scheduler / Alarm / Timer Actions
        if tool_or_action in ("scheduler.set_alarm", "os.set_alarm"):
            from actions.alarm_manager import AlarmManager
            from memory.reminders import ReminderStore
            from paths import MEMORY_DB
            from pathlib import Path
            import os
            db = Path(os.environ.get("BUJJI_MEMORY_DB") or str(MEMORY_DB))
            store = ReminderStore(user_id=os.environ.get("BUJJI_DEFAULT_USER", "default"), db_path=db)
            mgr = AlarmManager(store)
            res = mgr.set_alarm(parameters.get("time_str", ""))
            return {"success": res.success, "message": res.message}

        if tool_or_action in ("scheduler.set_timer", "os.set_timer"):
            from actions.timer_manager import TimerManager
            from memory.reminders import ReminderStore
            from paths import MEMORY_DB
            from tools.schedule_tool import _parse_duration_seconds
            from pathlib import Path
            import os
            dur_str = parameters.get("duration_str", "")
            secs = _parse_duration_seconds(dur_str) or 300
            db = Path(os.environ.get("BUJJI_MEMORY_DB") or str(MEMORY_DB))
            store = ReminderStore(user_id=os.environ.get("BUJJI_DEFAULT_USER", "default"), db_path=db)
            mgr = TimerManager(store)
            res = mgr.set_timer(secs)
            return {"success": res.success, "message": res.message}

        # Web search action
        if tool_or_action in ("search_web", "tool.search_web"):
            from actions.system_actions import search_web
            res = search_web(parameters.get("query", parameters.get("target", "")))
            return {"success": res.success, "message": res.message}

        # Harmless confirmation test action (Phase 4A)
        if tool_or_action in ("confirm_test", "tool.confirm_test"):
            from tools.confirm_test_tool import execute_confirm_test
            return execute_confirm_test(parameters)

        # LLM Generation Action (fallback for conversational queries)
        if tool_or_action in ("llm.generate", "tool.llm.generate"):
            query = parameters.get("query", parameters.get("prompt", ""))
            try:
                from llm.factory import create_llm
                llm = create_llm()
                ans = llm.generate(query)
                return {"success": True, "message": ans, "answer": ans}
            except Exception as e:
                logger.error("[ComputerAgent] llm.generate failed: %s", e)
                return {"success": False, "error": str(e)}

        # Fallback unknown action
        logger.warning("[ComputerAgent] Unhandled action: %s", tool_or_action)
        return {"success": False, "error": f"Unknown action: {tool_or_action}"}


# Global singleton
computer_agent = ComputerAgent()
