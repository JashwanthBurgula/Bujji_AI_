"""
Tool registry for Bujji AI OS.
All tools register here for dynamic discovery and execution.
"""
from loguru import logger

# Tool registry - all tools register here
TOOL_REGISTRY = {}

def register_tool(name: str, instance):
    """Register a tool instance by name."""
    logger.debug(f"Registering tool: {name}")
    TOOL_REGISTRY[name] = instance

def get_tool(name: str):
    """Get a tool instance by name."""
    return TOOL_REGISTRY.get(name)

def list_tools() -> list[str]:
    """List all registered tool names."""
    return list(TOOL_REGISTRY.keys())

# Import tools here to avoid circular imports
try:
    from .computer import ComputerTool
    from .files import FileTool
    from .browser import BrowserTool
    from .weather import WeatherTool
    from .calculator import CalculatorTool
    from .clipboard import ClipboardTool
    from .media_control import MediaTool
    from .notes import NotesTool
    from .code_runner import CodeRunnerTool
    from .email_tool import EmailTool
    
    register_tool("computer", ComputerTool())
    register_tool("files", FileTool())
    register_tool("browser", BrowserTool())
    register_tool("weather", WeatherTool())
    register_tool("calculator", CalculatorTool())
    register_tool("clipboard", ClipboardTool())
    register_tool("media", MediaTool())
    register_tool("notes", NotesTool())
    register_tool("code_runner", CodeRunnerTool())
    register_tool("email", EmailTool())
except Exception as e:
    logger.error(f"Error registering tools: {e}")
