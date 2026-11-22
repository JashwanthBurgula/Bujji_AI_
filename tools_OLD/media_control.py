"""
Media control tool for managing playback and volume.
"""
import subprocess
from typing import Dict, Any, Optional
from loguru import logger

try:
    import pyautogui
except ImportError:
    pyautogui = None

class MediaTool:
    """Tool for controlling media playback and volume on Windows."""
    
    def __init__(self):
        if pyautogui is None:
            logger.warning("pyautogui is not installed. Some media controls may fail.")

    def play_pause(self) -> Dict[str, Any]:
        """Toggle play/pause."""
        try:
            if pyautogui:
                pyautogui.press("playpause")
                return {"success": True, "result": "Toggled play/pause", "message": "Toggled play/pause"}
            return {"success": False, "result": None, "message": "pyautogui is missing"}
        except Exception as e:
            logger.error(f"Failed to toggle play/pause: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def next_track(self) -> Dict[str, Any]:
        """Skip to next track."""
        try:
            if pyautogui:
                pyautogui.press("nexttrack")
                return {"success": True, "result": "Next track", "message": "Skipped to next track"}
            return {"success": False, "result": None, "message": "pyautogui is missing"}
        except Exception as e:
            logger.error(f"Failed to skip track: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def prev_track(self) -> Dict[str, Any]:
        """Go to previous track."""
        try:
            if pyautogui:
                pyautogui.press("prevtrack")
                return {"success": True, "result": "Previous track", "message": "Returned to previous track"}
            return {"success": False, "result": None, "message": "pyautogui is missing"}
        except Exception as e:
            logger.error(f"Failed to go to previous track: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def set_volume(self, level: int) -> Dict[str, Any]:
        """Set system volume (0-100)."""
        try:
            level = max(0, min(100, level))
            
            try:
                from ctypes import cast, POINTER
                from comtypes import CLSCTX_ALL
                from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
                
                devices = AudioUtilities.GetSpeakers()
                interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
                volume = cast(interface, POINTER(IAudioEndpointVolume))
                
                volume.SetMasterVolumeLevelScalar(level / 100.0, None)
            except ImportError:
                volume_val = int(65535 * (level / 100))
                subprocess.run(["nircmd.exe", "setsysvolume", str(volume_val)], check=False)
                
            return {"success": True, "result": level, "message": f"Volume set to {level}%"}
        except Exception as e:
            logger.error(f"Failed to set volume: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def mute(self) -> Dict[str, Any]:
        """Mute system volume."""
        try:
            if pyautogui:
                pyautogui.press("volumemute")
                return {"success": True, "result": "Muted", "message": "Volume muted"}
            return {"success": False, "result": None, "message": "pyautogui is missing"}
        except Exception as e:
            logger.error(f"Failed to mute: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def unmute(self) -> Dict[str, Any]:
        """Unmute system volume."""
        try:
            if pyautogui:
                pyautogui.press("volumemute")
                return {"success": True, "result": "Unmuted", "message": "Volume unmuted"}
            return {"success": False, "result": None, "message": "pyautogui is missing"}
        except Exception as e:
            logger.error(f"Failed to unmute: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def get_volume(self) -> Dict[str, Any]:
        """Get current system volume."""
        try:
            from ctypes import cast, POINTER
            from comtypes import CLSCTX_ALL
            from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
            
            devices = AudioUtilities.GetSpeakers()
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            volume = cast(interface, POINTER(IAudioEndpointVolume))
            
            current_volume = round(volume.GetMasterVolumeLevelScalar() * 100)
            return {"success": True, "result": current_volume, "message": f"Current volume is {current_volume}%"}
        except ImportError:
            return {"success": False, "result": None, "message": "pycaw and comtypes are required to read volume level"}
        except Exception as e:
            logger.error(f"Failed to get volume: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def play_music(self, query: Optional[str] = None) -> Dict[str, Any]:
        """Open default music player or Spotify with a query."""
        try:
            if query:
                # Assuming Spotify is installed, this URI format searches Spotify
                import webbrowser
                search_query = query.replace(" ", "%20")
                webbrowser.open(f"spotify:search:{search_query}")
                return {"success": True, "result": query, "message": f"Searching Spotify for '{query}'"}
            else:
                subprocess.Popen("spotify.exe")
                return {"success": True, "result": "Spotify", "message": "Opened Spotify"}
        except Exception as e:
            logger.error(f"Failed to play music: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def execute(self, action: str, **kwargs) -> Dict[str, Any]:
        """Execute a media control action."""
        actions = {
            "play_pause": self.play_pause,
            "next_track": self.next_track,
            "prev_track": self.prev_track,
            "set_volume": self.set_volume,
            "mute": self.mute,
            "unmute": self.unmute,
            "get_volume": self.get_volume,
            "play_music": self.play_music
        }
        
        if action in actions:
            try:
                return actions[action](**kwargs)
            except TypeError as e:
                return {"success": False, "result": None, "message": f"Invalid arguments for {action}: {e}"}
        
        return {"success": False, "result": None, "message": f"Unknown action: {action}"}
