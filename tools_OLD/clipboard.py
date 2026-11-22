"""
Clipboard management tool.
"""
from typing import Dict, Any
from loguru import logger

try:
    import pyperclip
except ImportError:
    pyperclip = None

class ClipboardTool:
    """Tool for reading and writing to the system clipboard."""
    
    def __init__(self):
        if pyperclip is None:
            logger.warning("pyperclip is not installed. Clipboard functions will fail. Run 'pip install pyperclip'")

    def read(self) -> Dict[str, Any]:
        """Read content from clipboard."""
        try:
            if not pyperclip:
                return {"success": False, "result": None, "message": "pyperclip module missing"}
                
            content = pyperclip.paste()
            return {"success": True, "result": content, "message": "Read from clipboard"}
        except Exception as e:
            logger.error(f"Failed to read clipboard: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def write(self, text: str) -> Dict[str, Any]:
        """Write content to clipboard."""
        try:
            if not pyperclip:
                return {"success": False, "result": None, "message": "pyperclip module missing"}
                
            pyperclip.copy(str(text))
            return {"success": True, "result": text, "message": "Wrote to clipboard"}
        except Exception as e:
            logger.error(f"Failed to write to clipboard: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def clear(self) -> Dict[str, Any]:
        """Clear the clipboard."""
        try:
            if not pyperclip:
                return {"success": False, "result": None, "message": "pyperclip module missing"}
                
            pyperclip.copy("")
            return {"success": True, "result": "", "message": "Cleared clipboard"}
        except Exception as e:
            logger.error(f"Failed to clear clipboard: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def execute(self, action: str, **kwargs) -> Dict[str, Any]:
        """Execute a clipboard action."""
        actions = {
            "read": self.read,
            "write": self.write,
            "clear": self.clear
        }
        
        if action in actions:
            try:
                return actions[action](**kwargs)
            except TypeError as e:
                return {"success": False, "result": None, "message": f"Invalid arguments for {action}: {e}"}
        
        return {"success": False, "result": None, "message": f"Unknown action: {action}"}
