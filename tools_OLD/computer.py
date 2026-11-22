"""
Computer management tool for controlling Windows OS functions.
"""
import subprocess
import os
import ctypes
import pyautogui
import psutil
from loguru import logger
from typing import Optional, Dict, Any

class ComputerTool:
    """Tool for controlling Windows computer functions."""
    
    APP_ALIASES = {
        "chrome": "chrome.exe",
        "firefox": "firefox.exe",
        "edge": "msedge.exe",
        "code": "code.cmd",
        "vscode": "code.cmd",
        "notepad": "notepad.exe",
        "calculator": "calc.exe",
        "paint": "mspaint.exe",
        "spotify": "spotify.exe",
        "discord": "update.exe --processStart Discord.exe", # often in appdata
        "whatsapp": "whatsapp.exe",
        "word": "winword.exe",
        "excel": "excel.exe",
        "powerpoint": "powerpnt.exe",
        "vlc": "vlc.exe",
        "explorer": "explorer.exe",
        "file explorer": "explorer.exe",
    }
    
    def open_app(self, app_name: str) -> Dict[str, Any]:
        """Open an application by name."""
        try:
            exe_name = self.APP_ALIASES.get(app_name.lower(), app_name)
            
            if exe_name == "code.cmd":
                subprocess.Popen(["cmd", "/c", "code"])
            else:
                subprocess.Popen(exe_name)
                
            return {"success": True, "result": f"Opened {app_name}", "message": f"Successfully opened {app_name}"}
        except Exception as e:
            logger.error(f"Failed to open app {app_name}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def close_app(self, app_name: str) -> Dict[str, Any]:
        """Close an application by process name."""
        closed = False
        target = self.APP_ALIASES.get(app_name.lower(), app_name).lower()
        
        try:
            for proc in psutil.process_iter(['name']):
                if target in proc.info['name'].lower() or app_name.lower() in proc.info['name'].lower():
                    proc.kill()
                    closed = True
                    
            if closed:
                return {"success": True, "result": f"Closed {app_name}", "message": f"Successfully closed {app_name}"}
            else:
                return {"success": False, "result": None, "message": f"App {app_name} not found running"}
        except Exception as e:
            logger.error(f"Failed to close app {app_name}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def take_screenshot(self, save_path: Optional[str] = None) -> Dict[str, Any]:
        """Take a screenshot and optionally save it."""
        try:
            if not save_path:
                save_path = os.path.join(os.path.expanduser("~"), "Pictures", "screenshot.png")
            
            img = pyautogui.screenshot()
            img.save(save_path)
            
            return {"success": True, "result": save_path, "message": f"Screenshot saved to {save_path}"}
        except Exception as e:
            logger.error(f"Failed to take screenshot: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def get_running_apps(self) -> Dict[str, Any]:
        """List running application processes."""
        try:
            apps = set()
            for proc in psutil.process_iter(['name']):
                if proc.info['name'] and proc.info['name'].endswith('.exe'):
                    apps.add(proc.info['name'])
            
            return {"success": True, "result": list(apps)[:50], "message": f"Found {len(apps)} running apps"}
        except Exception as e:
            logger.error(f"Failed to get running apps: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def lock_screen(self) -> Dict[str, Any]:
        """Lock the Windows screen."""
        try:
            ctypes.windll.user32.LockWorkStation()
            return {"success": True, "result": "Locked screen", "message": "Successfully locked the screen"}
        except Exception as e:
            logger.error(f"Failed to lock screen: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def shutdown(self, delay: int = 0) -> Dict[str, Any]:
        """Shutdown the computer."""
        try:
            os.system(f"shutdown /s /t {delay}")
            return {"success": True, "result": "Shutdown initiated", "message": f"Shutting down in {delay} seconds"}
        except Exception as e:
            logger.error(f"Failed to shutdown: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def set_volume(self, level: int) -> Dict[str, Any]:
        """Set system volume (0-100)."""
        try:
            level = max(0, min(100, level))
            
            # Using pycaw for volume control if available
            try:
                from ctypes import cast, POINTER
                from comtypes import CLSCTX_ALL
                from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
                
                devices = AudioUtilities.GetSpeakers()
                interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                volume = cast(interface, POINTER(IAudioEndpointVolume))
                
                # Volume is scalar from 0.0 to 1.0
                volume.SetMasterVolumeLevelScalar(level / 100.0, None)
            except ImportError:
                # Fallback to nircmd if pycaw is not installed
                logger.warning("pycaw not found, falling back to nircmd if available")
                volume_val = int(65535 * (level / 100))
                subprocess.run(["nircmd.exe", "setsysvolume", str(volume_val)], check=False)
                
            return {"success": True, "result": level, "message": f"Volume set to {level}%"}
        except Exception as e:
            logger.error(f"Failed to set volume: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def get_battery_status(self) -> Dict[str, Any]:
        """Get battery percentage and charging status."""
        try:
            battery = psutil.sensors_battery()
            if battery is None:
                return {"success": False, "result": None, "message": "No battery found (desktop PC?)"}
            
            status = {
                "percent": battery.percent,
                "plugged_in": battery.power_plugged,
                "time_left_secs": battery.secsleft
            }
            return {"success": True, "result": status, "message": f"Battery at {battery.percent}% ({'Plugged in' if battery.power_plugged else 'On battery'})"}
        except Exception as e:
            logger.error(f"Failed to get battery status: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def get_system_info(self) -> Dict[str, Any]:
        """Get system CPU, RAM, and disk usage."""
        try:
            cpu = psutil.cpu_percent(interval=1)
            mem = psutil.virtual_memory()
            disk = psutil.disk_usage('/')
            
            info = {
                "cpu_percent": cpu,
                "memory_percent": mem.percent,
                "memory_total_gb": round(mem.total / (1024**3), 2),
                "disk_percent": disk.percent,
                "disk_free_gb": round(disk.free / (1024**3), 2)
            }
            return {"success": True, "result": info, "message": "Retrieved system info"}
        except Exception as e:
            logger.error(f"Failed to get system info: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def execute(self, action: str, **kwargs) -> Dict[str, Any]:
        """Execute a computer action."""
        actions = {
            "open_app": self.open_app,
            "close_app": self.close_app,
            "take_screenshot": self.take_screenshot,
            "get_running_apps": self.get_running_apps,
            "lock_screen": self.lock_screen,
            "shutdown": self.shutdown,
            "set_volume": self.set_volume,
            "get_battery_status": self.get_battery_status,
            "get_system_info": self.get_system_info
        }
        
        if action in actions:
            try:
                return actions[action](**kwargs)
            except TypeError as e:
                return {"success": False, "result": None, "message": f"Invalid arguments for {action}: {e}"}
        
        return {"success": False, "result": None, "message": f"Unknown action: {action}"}
