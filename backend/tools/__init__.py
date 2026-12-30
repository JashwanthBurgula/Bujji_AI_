"""
tools/__init__.py -- Tool package init.

Imports everything and builds the default tool_router with all tools
registered. Import this module once (e.g. in voice_loop.py) and use
the module-level `tool_router` singleton.

Usage:
    from tools import tool_router
    result = tool_router.route(user_text)
    if result:
        tool_name, tool_result = result
        # inject tool_result into LLM prompt
"""

from tools.registry import Tool, ToolRouter, tool_router
from tools.system_tools import (
    datetime_tool,
    battery_tool,
    system_info_tool,
    clipboard_tool,
    weather_tool,
    volume_tool,
)
from tools.math_tools import calculator_tool
# Phase 6B.1: schedule_tool replaces reminder_tool
from tools.schedule_tool import make_schedule_handler, make_reminder_handler  # noqa: F401
# OS Action Engine V1: action_tool wires parse_intent -> ActionRouter -> real launcher
from tools.action_tool import make_action_handler  # noqa: F401
# Code Copilot Tool (Phase C-1): open projects/files by voice; analyse + fix later
from tools.copilot_tool import copilot_tool_handler, COPILOT_KEYWORDS  # noqa: F401
# CodeForge Tool: autonomous code generation, execution, testing, and repair
from tools.code_forge_tool import code_forge_handler, CODE_FORGE_KEYWORDS  # noqa: F401
# Autonomous OS & Terminal Control Agent: ReAct multi-step goals & file management
from tools.autonomous_os_tool import autonomous_os_handler, AUTONOMOUS_OS_KEYWORDS  # noqa: F401
# Screen Vision Tool: Multimodal screen seeing with Gemini Vision
from tools.screen_vision_tool import screen_vision_handler, SCREEN_VISION_KEYWORDS  # noqa: F401
# Dedicated WhatsApp Call Tool (Phase 2): runs BEFORE generic messaging
from tools.call_tool import call_tool_handler
# Bujji Multi-Agent Swarm (MAS): Companion, WebSearch, LaptopControl, Lifestyle, CodeForge
from tools.agent_swarm_tool import agent_swarm_handler, AGENT_SWARM_KEYWORDS
# Bujji SI Core Executive Brain: WhatsApp, ChatGPT automation, compound planning
from tools.brain_tool import brain_tool_handler, BRAIN_TOOL_KEYWORDS
# Live Google Workspace Tool: Gmail read/draft + Calendar list (never auto-sends)
from tools.google_workspace_tool import google_workspace_handler, GOOGLE_WORKSPACE_KEYWORDS
# Presentation Mode Tool: active-window-guarded PowerPoint / Slides / PDF navigation
from tools.presentation_tool import presentation_tool_handler, PRESENTATION_KEYWORDS
from tools.confirm_test_tool import confirm_test_handler

# ─────────────────────────────────────────────────────────────────────────────
# Register all tools with the global tool_router
# ─────────────────────────────────────────────────────────────────────────────

tool_router.register(Tool(
    name="datetime",
    description="Returns the current date and/or time from the system clock.",
    keywords=[
        # Specific date/time queries (bare \btoday\b, \btime\b, \bdate\b removed to prevent stealing "how are you today", "save time", etc.)
        r"\btoday'?s date\b",
        r"\bwhat (?:is|day is) today\b",
        r"\bdate today\b",
        r"\bwhat'?s today\b",
        r"\bwhat (?:is|'s) (?:the )?(?:current )?time\b",
        r"\bwhat (?:is|'s) (?:the )?(?:current )?date\b",
        r"\bwhat (?:is|'s) (?:the )?time and date\b",
        r"\bwhat (?:is|'s) (?:the )?date and time\b",
        r"\btime and date\b",
        r"\bdate and time\b",
        r"\bwhat time\b",
        r"\bcurrent time\b",
        r"\btime enti\b",
        r"\btime cheppu\b",
        r"\bdate cheppu\b",
        r"సమయం చెప్పు",
        r"తేదీ చెప్పు",
        r"టైమ్ చెప్పు",
        r"\bcurrent date\b",
        r"\btell me the (?:time|date)\b",
        r"\bwhat time is it\b",
        r"\bwhat day\b",
        r"\bwhat year\b",
        r"\bclock\b",
        r"\bday is it\b",
        r"\bwhat's the date\b",
        r"\bwhat is the date\b",
        r"\bright now.*time\b",   # "what's the time right now"
        r"\byesterday\b",
        # Telugu and Tenglish queries
        r"\btime entha\b",
        r"\bdate enti\b",
        r"\beeroju tedi\b",
        r"సమయం",
        r"తేదీ",
        r"ఈ రోజు తేదీ",
        r"సమయం ఎంత",
        r"టైమ్ ఎంత",
        r"డేట్ ఎంత",
        r"డేట్ ఏంటి",
    ],
    handler=datetime_tool,
    priority=10,
))

tool_router.register(Tool(
    name="battery",
    description="Returns battery level and charging status.",
    keywords=[
        r"\bbattery\b",
        r"\bcharging\s*(?:status|level|percent)?\b",
        r"\bhow\s+much\s+(?:charge|battery)\b",
        r"\bpower\s+left\b",
        r"బ్యాటరీ",
        r"ఛార్జింగ్",
        r"\bbattery entha\b",
        r"\bcharging entha\b",
    ],
    handler=battery_tool,
    priority=10,
))

tool_router.register(Tool(
    name="system_info",
    description="Returns CPU, RAM, and disk usage statistics.",
    keywords=[
        r"\bcpu\b",
        r"\bram\b",
        r"\bmemory\b",
        r"\bdisk\b",
        r"\bstorage\b",
        r"\bsystem.*status\b",
        r"\bhow.*performing\b",
        r"\bperformance\b",
        r"\bprocessor\b",
        r"\bhard drive\b",
        r"\bfree space\b",
    ],
    handler=system_info_tool,
    priority=8,
))

tool_router.register(Tool(
    name="calculator",
    description="Evaluates mathematical expressions safely.",
    keywords=[
        r"\bcalculat\b",        # calculate/calculation
        r"\bcompute\b",
        r"\bwhat is \d",        # "what is 25 times 4"
        r"\bwhat'?s \d",
        r"\bhow much is \d",
        r"\d+\s*[\+\-\*\/\^]\s*\d+",   # literal expressions like "25 * 4"
        r"\bsqrt\b",
        r"\bsquare root\b",
        r"\bsquared\b",
        r"\bcubed\b",
        r"\bpercent\b.*\bof\b",
        r"\bof \d+\b",
        r"\bdivide\b",
        r"\bmultiply\b",
        r"\btimes\b.*\d",
    ],
    handler=calculator_tool,
    priority=9,
))

tool_router.register(Tool(
    name="clipboard",
    description="Reads the current clipboard contents.",
    keywords=[
        r"\bclipboard\b",
        r"\bcopied\b",
        r"\bwhat.*copied\b",
        r"\bwhat.*clipboard\b",
        r"\bpaste\b.*content",
    ],
    handler=clipboard_tool,
    priority=7,
))

tool_router.register(Tool(
    name="weather",
    description="Returns current weather for your configured location.",
    keywords=[
        r"\bweather\b",
        r"\btemperature\b",
        r"\b(?:is\s+it|will\s+it|going\s+to|chance\s+of|any)\s+rain(?:ing)?\b",
        r"\brain(?:ing|fall)?\s+(?:today|tomorrow|outside|forecast)\b",
        r"\bsunny\b",
        r"\bcloudy\b",
        r"\bhumidity\b",
        r"\bforecast\b",
        r"\bhot.*outside\b",
        r"\bcold.*outside\b",
        r"\boutside.*like\b",
    ],
    handler=weather_tool,
    priority=8,
))

tool_router.register(Tool(
    name="volume",
    description="Gets or sets system volume.",
    keywords=[
        r"\bvolume\b",
        r"\bloud\b",
        r"\bquiet\b",
        r"\bmute\b",
        r"\bset.*sound\b",
        r"\bsound.*level\b",
        r"\bturn.*up\b",
        r"\bturn.*down\b",
    ],
    handler=volume_tool,
    priority=7,
))

tool_router.register(Tool(
    name="confirm_test",
    description="Harmless test action for Phase 4A confirmation pipeline verification.",
    keywords=[
        r"\bconfirm[\s_-]*test\b",
        r"\brun\s+(?:the\s+)?confirm(?:ation)?[\s_-]*test\b",
        r"\bexecute\s+(?:the\s+)?confirm(?:ation)?[\s_-]*test\b",
    ],
    handler=confirm_test_handler,
    priority=25,
))

# Presentation Mode Tool: priority 36 (active-window-guarded: returns None outside presentations)
tool_router.register(Tool(
    name="presentation_mode",
    description="Active-window-guarded PowerPoint/Google Slides/PDF slideshow controls (next/prev/start/end).",
    keywords=PRESENTATION_KEYWORDS,
    handler=presentation_tool_handler,
    priority=36,
))

# Dedicated WhatsApp Calling Tool (Phase 2): Priority 35 (Higher than super_brain 30)
tool_router.register(Tool(
    name="whatsapp_call",
    description="Dedicated WhatsApp voice and video calling tool with verified call state.",
    keywords=[
        r"\b(?:voice|video|audio)?\s*call\b",
        r"\bcall\s+.*\b(?:with|on|via)\s+whatsapp\b",
        r"\bwhatsapp\s+(?:voice|video|audio)?\s*call\b",
    ],
    handler=call_tool_handler,
    priority=35,
))

# Multi-Agent Swarm (MAS): Priority 34 — Companion, WebSearch, LaptopControl, Lifestyle, CodeForge
tool_router.register(Tool(
    name="agent_swarm",
    description="Bujji Multi-Agent Swarm: Companion, Web Search & Current Affairs, Laptop Keyboard & Cursor Control, Lifestyle Booking.",
    keywords=AGENT_SWARM_KEYWORDS,
    handler=agent_swarm_handler,
    priority=34,
))

# Google Workspace Tool: priority 33 (above autonomous_os 32 & super_brain 30, below call 35)
tool_router.register(Tool(
    name="google_workspace",
    description="Live Gmail read/draft and Google Calendar list (safe read/draft only; never auto-sends).",
    keywords=GOOGLE_WORKSPACE_KEYWORDS,
    handler=google_workspace_handler,
    priority=33,
))

# Autonomous OS & Terminal Control Tool: priority 32 — between code_forge (31) and whatsapp_call (35)
tool_router.register(Tool(
    name="autonomous_os",
    description="Autonomous OS & Terminal Agent: runs PowerShell commands, manages files, executes multi-step system workflows.",
    keywords=AUTONOMOUS_OS_KEYWORDS,
    handler=autonomous_os_handler,
    priority=32,
))

# CodeForge Tool: priority 31 — above copilot (28), screen_vision (29), brain (30)
tool_router.register(Tool(
    name="code_forge",
    description="CodeForge: write professional Python projects, open in VS Code, run, test, and repair them.",
    keywords=CODE_FORGE_KEYWORDS,
    handler=code_forge_handler,
    priority=31,
))

tool_router.register(Tool(
    name="super_brain",
    description="Bujji SI Core: WhatsApp messaging, ChatGPT browser control, compound tasks.",
    keywords=BRAIN_TOOL_KEYWORDS,
    handler=brain_tool_handler,
    priority=30,
))

# Screen Vision Tool: Multimodal desktop perception via Gemini Vision
tool_router.register(Tool(
    name="screen_vision",
    description="Captures the desktop screen and describes it using Gemini Vision.",
    keywords=SCREEN_VISION_KEYWORDS,
    handler=screen_vision_handler,
    priority=29,
))

# Code Copilot Tool (Phase C-1/C-2/C-3): priority 28 — below call (35) & brain (30)
tool_router.register(Tool(
    name="code_copilot",
    description=(
        "Bujji Code Copilot: open projects/files in VS Code by voice, "
        "analyse active code for bugs and quality, fix with git safety checkpoint."
    ),
    keywords=COPILOT_KEYWORDS,
    handler=copilot_tool_handler,
    priority=28,
))

__all__ = ["Tool", "ToolRouter", "tool_router"]
