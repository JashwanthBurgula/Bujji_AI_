"""
tools/registry.py -- ToolRouter: lightweight function-calling layer.

Architecture position:
    Whisper STT  ->  ToolRouter.route()  ->  LLM (with real data)  ->  TTSManager

This is NOT MCP. MCP arrives at Phase 10 for complex agentic tools
(app launching, messaging, email). These are deterministic local tools
that run in microseconds and need no protocol overhead.

When Phase 10 arrives, these tools are re-registered as MCP tools with
zero logic change -- the handler functions stay identical.

Design rules:
  - Every tool returns a plain string (the "tool result").
  - The LLM receives that string as injected context, not as a raw API
    response it has to parse.
  - Tools NEVER call the LLM themselves -- no circular dependency.
  - A tool that fails returns an error string, never raises to the caller.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

logger = logging.getLogger(__name__)


@dataclass
class Tool:
    """
    A registered tool.

    name:        Unique identifier ("datetime", "battery", ...)
    description: Human-readable description (used in LLM system prompt injection)
    keywords:    Regex patterns or plain strings. If ANY match the user's text
                 (case-insensitive), this tool is a candidate.
    handler:     Callable(user_text: str) -> str.  Receives the raw user
                 utterance so it can extract parameters if needed.
    priority:    Higher = checked first. Use to prefer specific tools over
                 general ones when keywords overlap.
    """
    name: str
    description: str
    keywords: list[str]
    handler: Callable[[str], str]
    priority: int = 0


class ToolRouter:
    """
    Routes user utterances to the appropriate tool, executes it, and
    returns a result string for injection into the LLM prompt.

    Routing strategy (two-pass):
      Pass 1 -- Keyword matching (fast, zero latency):
        Each tool declares keyword patterns. The router checks them in
        priority order. First match wins.
      Pass 2 -- (Future / Phase 10): LLM-based intent classification for
        ambiguous or complex tool selection. Not implemented yet -- the
        keyword layer handles everything needed for Phase 1.5.

    If no tool matches, returns None and the LLM answers from its own
    knowledge (acceptable for pure-knowledge questions like "explain
    photosynthesis").
    """

    def __init__(self):
        self._tools: list[Tool] = []

    def register(self, tool: Tool) -> None:
        """Register a tool. Can be called at any time."""
        self._tools.append(tool)
        self._tools.sort(key=lambda t: -t.priority)  # highest priority first
        logger.debug("Tool registered: %s (priority=%d)", tool.name, tool.priority)

    @staticmethod
    def _is_skip_result(tool_name: str, result: Any) -> bool:
        if result is None:
            return True
        if isinstance(result, str):
            res_str = result.strip()
            if res_str.startswith(f"[{tool_name}]:"):
                return True
            if res_str.startswith(("[action_tool]:", "[schedule_tool]:", "[brain_tool]:")):
                return True
        return False

    def _route_phase1_core(self, user_text: str) -> Optional[tuple[str, str]]:
        """
        Phase 1 Core Fast-Path Routing.
        Only active when bujji_core_enabled is True.
        Dispatches to StructuredToolRegistry with Pydantic validation and permission check.
        Keeps structured intent parser out of live path.
        NO_MATCH and any errors fall through safely to baseline.
        """
        try:
            from config.settings import settings
            if not getattr(settings, "bujji_core_enabled", False):
                return None
        except Exception:
            return None

        try:
            from intent.parser import parse_fast_path
            fast_res = parse_fast_path(user_text)
            if not fast_res.is_fast_path or fast_res.confidence != 1.0 or fast_res.intent == "NO_MATCH":
                return None

            intent_map = {
                "system.time": ("datetime", {"format": "time"}),
                "system.date": ("datetime", {"format": "date"}),
                "system.battery": ("battery", {}),
                "device.volume": ("volume", fast_res.parameters or {}),
                "desktop.open": ("app_launcher", {"app_name": fast_res.target or fast_res.parameters.get("app", "")}),
            }

            if fast_res.intent == "system.stop":
                return "system.stop", "Stopped."

            if fast_res.intent not in intent_map:
                return None

            tool_name, tool_args = intent_map[fast_res.intent]
            reg = get_default_structured_registry()
            if not reg.has_tool(tool_name):
                return None

            output = reg.execute(
                name=tool_name,
                args=tool_args,
                context={"source": "fast_path", "raw_utterance": user_text},
            )
            if output is not None:
                return tool_name, str(output)
        except Exception as e:
            logger.warning("[CORE] Fast-path core execution error: %s. Falling through to baseline.", e)

        return None

    @staticmethod
    def _strip_leading_vocative(user_text: str) -> str:
        """
        Normalize conversational wake-word prefix so tools see the core command:
          'Bujji, open Chrome' -> 'open Chrome'
          'Buzzy send hello to buzzy' -> 'send hello to Bujji'
        Preserves utterances where 'Bujji' is the target (e.g. 'call Bujji').
        """
        from brain.wake_normalizer import strip_wake_vocative
        return strip_wake_vocative(user_text)

    def route(self, user_text: str) -> Optional[tuple[str, str]]:
        """
        Match user_text against registered tools.

        If bujji_core_enabled is True:
          Attempts deterministic fast path through StructuredToolRegistry.
          On NO_MATCH or error, falls through to baseline keyword matching.

        Returns
        -------
        (tool_name, result_string)  if a tool matched and ran successfully
        None                        if no tool matched
        """
        # 1. Phase 1 Core Fast-Path (active only when bujji_core_enabled=True)
        clean_text = self._strip_leading_vocative(user_text)
        core_route = self._route_phase1_core(clean_text)
        if core_route is not None:
            return core_route

        # 2. Baseline keyword matching (default pipeline when flag is False or on fallthrough)
        text_lower = self._strip_leading_vocative(user_text).lower()

        for tool in self._tools:
            matched_pattern = None
            for pattern in tool.keywords:
                try:
                    if re.search(pattern, text_lower, re.IGNORECASE):
                        matched_pattern = pattern
                        break
                except re.error as e:
                    logger.warning("Bad regex in tool '%s': %s", tool.name, e)
                    # Fall back to plain string match
                    if pattern.lower() in text_lower:
                        matched_pattern = pattern
                        break

            if matched_pattern:
                logger.info(
                    "Tool matched: '%s' via pattern '%s'", tool.name, matched_pattern
                )
                result = self._safe_call(tool, clean_text)
                if self._is_skip_result(tool.name, result):
                    logger.debug("Tool '%s' skipped handling %r", tool.name, user_text[:60])
                    continue
                return tool.name, result

        # 3. Optional Agent Kernel hand-off (active only when BUJJI_KERNEL=true).
        try:
            from kernel_bridge.client import KernelClient, is_kernel_enabled

            if is_kernel_enabled():
                resp = KernelClient().submit_task(clean_text, origin="voice")
                if resp.get("ok"):
                    tid = resp.get("data", {}).get("task_id", "")
                    role = resp.get("data", {}).get("owner_role", "main")
                    return "agent_task", f"Queued task {tid} for {role}."
        except Exception as exc:
            logger.debug("[KERNEL] agent_task hand-off skipped: %s", exc)

        return None  # No tool matched -- LLM answers from knowledge

    def get_matching_tool(self, user_text: str) -> Optional[Tool]:
        """Returns the highest-priority Tool matching user_text keywords without executing it."""
        text_lower = self._strip_leading_vocative(user_text).lower()
        for tool in self._tools:
            for pattern in tool.keywords:
                try:
                    if re.search(pattern, text_lower, re.IGNORECASE):
                        return tool
                except re.error:
                    if pattern.lower() in text_lower:
                        return tool
        return None

    def _safe_call(self, tool: Tool, user_text: str) -> str:
        """Call tool.handler, enforcing optional pre-dispatch guard and catching exceptions."""
        # Seam 2: Standalone fail-closed guard (no-op when BUJJI_KERNEL_GUARD=false).
        try:
            from kernel_bridge.guard import check_tool_guard

            guard_res = check_tool_guard(
                tool.name,
                {"text": user_text},
                target=user_text[:120],
                raw_text=user_text,
            )
            if guard_res is not None and not guard_res.allowed:
                return guard_res.spoken_message or "Blocked by safety policy."
        except Exception as exc:
            import os

            if os.environ.get("BUJJI_KERNEL_GUARD", "false").strip().lower() in {"1", "true", "yes", "on"}:
                logger.error("[KernelGuard] Hook failure on tool '%s' (%s); failing closed.", tool.name, exc)
                return "Blocked by safety policy due to a guard error."

        try:
            return tool.handler(user_text)
        except Exception as e:
            logger.exception("Tool '%s' raised an exception: %s", tool.name, e)
            err_l = str(e).lower()
            if any(k in err_l for k in ("503", "unavailable", "429", "quota", "resource_exhausted")):
                return "Sorry, that service is temporarily busy right now. Please try again in a moment."
            if any(k in err_l for k in ("timeout", "timed out", "connection")):
                return "That request timed out due to a connection hiccup. Please try again."
            return "Sorry, I hit a snag running that action. Please try again."

    def list_tools(self) -> list[dict]:
        """Return a summary of all registered tools (for LLM system prompt)."""
        return [
            {"name": t.name, "description": t.description}
            for t in self._tools
        ]


# ── Module-level singleton ─────────────────────────────────────────────────
tool_router = ToolRouter()


# ============================================================================
# Phase 1: Structured Tool Registry with Schema & Permission Validation
# ============================================================================
from pydantic import BaseModel, Field
from core.errors import ToolNotFoundError, InvalidArgumentsError, SecurityViolationError
from security.permissions import PermissionResult, PermissionPolicy


@dataclass
class ToolMetadata:
    """Metadata and execution contract for a typed tool."""
    name: str
    description: str
    args_schema: type[BaseModel]
    handler: Callable[..., Any]
    required_permission: Optional[str] = None
    risk_level: str = "safe"


class StructuredToolRegistry:
    """
    Structured tool registry enforcing:
    1. Unknown tool rejection (ToolNotFoundError)
    2. Pydantic argument validation (InvalidArgumentsError)
    3. Permission policy checks before handler execution (SecurityViolationError)
    4. Safe execution and dispatch to handler
    """

    def __init__(self, policy: Optional[PermissionPolicy] = None) -> None:
        self._tools: dict[str, ToolMetadata] = {}
        self.policy = policy

    def register(self, tool: ToolMetadata) -> None:
        """Register a tool in the structured registry."""
        self._tools[tool.name] = tool
        logger.info("StructuredToolRegistry registered: %s", tool.name)

    def get(self, name: str) -> ToolMetadata:
        """Retrieve tool metadata or raise ToolNotFoundError."""
        if name not in self._tools:
            raise ToolNotFoundError(f"Tool '{name}' is not registered in the system.")
        return self._tools[name]

    def has_tool(self, name: str) -> bool:
        return name in self._tools

    def list_tools(self) -> list[dict[str, Any]]:
        """List registered tools with JSON schema for LLM tool-calling."""
        tools_list = []
        for name, t in self._tools.items():
            schema = {}
            if hasattr(t.args_schema, "model_json_schema"):
                schema = t.args_schema.model_json_schema()
            elif hasattr(t.args_schema, "schema"):
                schema = t.args_schema.schema()
            tools_list.append({
                "name": t.name,
                "description": t.description,
                "parameters": schema,
                "required_permission": t.required_permission or f"tools.{t.name}",
                "risk_level": t.risk_level,
            })
        return tools_list

    def execute(
        self,
        name: str,
        args: dict[str, Any] | BaseModel,
        context: Optional[dict[str, Any]] = None,
        policy: Optional[PermissionPolicy] = None,
    ) -> Any:
        """
        Executes a registered tool following the strict pipeline:
        (1) Validate tool exists, else ToolNotFoundError.
        (2) Validate arguments against args_schema, else InvalidArgumentsError.
        (3) Check permission policy against action, else SecurityViolationError.
        (4) Dispatch to tool handler.
        """
        # Step 1: Tool existence check
        if name not in self._tools:
            logger.warning("Tool execution rejected: Unknown tool '%s'", name)
            raise ToolNotFoundError(f"Unknown tool '{name}'")

        tool = self._tools[name]
        active_policy = policy or self.policy
        perm_action = tool.required_permission or f"tools.{name}"

        # Step 1.5: Early UntrustedText check on raw arguments (ADR-004)
        from security.untrusted_text import is_untrusted_text
        from security.permissions import PermissionTier
        tier = active_policy.get_tier(perm_action, context) if active_policy else None
        is_protected = (
            tier in (PermissionTier.MODERATE, PermissionTier.HIGH_IMPACT)
            or str(tool.risk_level).lower() in ("moderate", "high", "high_impact")
        )
        if is_protected and is_untrusted_text(args):
            logger.warning("UntrustedText rejected for %s tool '%s'", tier or tool.risk_level, name)
            raise SecurityViolationError(
                f"UntrustedText cannot be used as an argument to protected ({tier or tool.risk_level}) tool '{name}'."
            )

        # Step 2: Validate arguments against schema
        if isinstance(args, BaseModel):
            validated_args = args
        else:
            try:
                validated_args = tool.args_schema(**args)
            except Exception as e:
                logger.warning("Tool '%s' invalid arguments %r: %s", name, args, e)
                raise InvalidArgumentsError(f"Invalid arguments for tool '{name}': {e}") from e

        # Step 3: Permission check
        if active_policy is not None:
            perm_res = active_policy.check(perm_action, context)
            if perm_res == PermissionResult.DENY:
                logger.warning("Tool '%s' permission denied for action '%s'", name, perm_action)
                raise SecurityViolationError(f"Permission denied for tool '{name}' (action: {perm_action})")

        # Step 3.5: UntrustedText protection (ADR-004)
        from security.untrusted_text import is_untrusted_text
        from security.permissions import PermissionTier
        tier = active_policy.get_tier(perm_action, context) if active_policy else None
        is_protected = (
            tier in (PermissionTier.MODERATE, PermissionTier.HIGH_IMPACT)
            or str(tool.risk_level).lower() in ("moderate", "high", "high_impact")
        )
        if is_protected:
            if is_untrusted_text(args) or is_untrusted_text(validated_args):
                logger.warning("UntrustedText rejected for %s tool '%s'", tier or tool.risk_level, name)
                raise SecurityViolationError(
                    f"UntrustedText cannot be used as an argument to protected ({tier or tool.risk_level}) tool '{name}'."
                )

        # Step 4: Dispatch to handler
        if hasattr(validated_args, "model_dump"):
            kwargs = validated_args.model_dump()
        elif hasattr(validated_args, "dict"):
            kwargs = validated_args.dict()
        else:
            kwargs = dict(validated_args)

        try:
            return tool.handler(**kwargs)
        except Exception as e:
            if isinstance(e, (ToolNotFoundError, InvalidArgumentsError, SecurityViolationError)):
                raise
            logger.exception("Error executing tool '%s': %s", name, e)
            raise


# ── Schemas for Standard System Tool Adapters ──────────────────────────────
class DateTimeArgs(BaseModel):
    format: Optional[str] = None

class BatteryArgs(BaseModel):
    pass

class CalculatorArgs(BaseModel):
    expression: str

class VolumeArgs(BaseModel):
    action: Optional[str] = "get"
    level: Optional[int] = None

class ClipboardArgs(BaseModel):
    text: Optional[str] = None

class AppLaunchArgs(BaseModel):
    app_name: str




# ── Schemas for Browser & Desktop Primitives (Phase 3B) ─────────────────────
class EmptyArgs(BaseModel):
    pass

class OpenUrlArgs(BaseModel):
    url: str
    wait_until: str = "domcontentloaded"
    timeout_ms: int = 15000

class FindArgs(BaseModel):
    target: str
    timeout_ms: int = 5000

class ClickArgs(BaseModel):
    target: str
    timeout_ms: int = 5000

class TypeTextArgs(BaseModel):
    target: str
    text: str
    press_enter: bool = False
    timeout_ms: int = 5000

class PressKeyArgs(BaseModel):
    key: str
    timeout_ms: int = 3000

class ScrollArgs(BaseModel):
    direction: str = "down"
    amount: int = 300
    timeout_ms: int = 3000

class WaitForArgs(BaseModel):
    target: str
    state: str = "visible"
    timeout_ms: int = 10000

class ReadPageArgs(BaseModel):
    selector: Optional[str] = None
    timeout_ms: int = 5000

class ScreenshotArgs(BaseModel):
    save_path: Optional[str] = None
    timeout_ms: int = 5000

class DesktopOpenArgs(BaseModel):
    app_name: str

class DesktopFocusArgs(BaseModel):
    target: str

class DesktopCloseArgs(BaseModel):
    target: str
    confirmed: bool = False


def build_default_tool_registry(policy: Optional[PermissionPolicy] = None) -> StructuredToolRegistry:
    """Builds and returns the structured tool registry wired with standard adapters."""
    from tools.system_tools import datetime_tool, battery_tool, clipboard_tool, volume_tool
    from tools.math_tools import calculator_tool
    from actions.app_launcher import launch_app

    reg = StructuredToolRegistry(policy=policy)

    reg.register(ToolMetadata(
        name="datetime",
        description="Returns the current date and time from the system clock.",
        args_schema=DateTimeArgs,
        handler=lambda **kw: datetime_tool(kw.get("format") or ""),
        required_permission="tools.datetime",
        risk_level="safe",
    ))

    reg.register(ToolMetadata(
        name="battery",
        description="Returns battery level and charging status.",
        args_schema=BatteryArgs,
        handler=lambda **kw: battery_tool(""),
        required_permission="tools.battery",
        risk_level="safe",
    ))

    reg.register(ToolMetadata(
        name="calculator",
        description="Evaluates mathematical expressions safely.",
        args_schema=CalculatorArgs,
        handler=lambda **kw: calculator_tool(kw.get("expression", "")),
        required_permission="tools.calculator",
        risk_level="safe",
    ))

    reg.register(ToolMetadata(
        name="clipboard",
        description="Reads or writes the system clipboard.",
        args_schema=ClipboardArgs,
        handler=lambda **kw: clipboard_tool(kw.get("text") or ""),
        required_permission="tools.clipboard",
        risk_level="safe",
    ))

    reg.register(ToolMetadata(
        name="volume",
        description="Controls or inspects system audio volume.",
        args_schema=VolumeArgs,
        handler=lambda **kw: volume_tool(f"{kw.get('action', '')} {kw.get('level', '')}".strip()),
        required_permission="device.volume",
        risk_level="safe",
    ))

    reg.register(ToolMetadata(
        name="app_launcher",
        description="Launches an installed desktop application.",
        args_schema=AppLaunchArgs,
        handler=lambda **kw: str(launch_app(kw.get("app_name", ""))),
        required_permission="desktop.open",
        risk_level="safe",
    ))

    # ── Browser Primitives (Phase 3B) ──────────────────────────────────────────
    try:
        from computer.browser_primitives import browser_primitives
        reg.register(ToolMetadata(
            name="browser_open_url",
            description="Navigates the browser to the specified URL.",
            args_schema=OpenUrlArgs,
            handler=lambda **kw: browser_primitives.open_url(**kw),
            required_permission="browser.open_url",
            risk_level="safe",
        ))
        reg.register(ToolMetadata(
            name="browser_find",
            description="Locates an element on the current page.",
            args_schema=FindArgs,
            handler=lambda **kw: browser_primitives.find(**kw),
            required_permission="browser.find",
            risk_level="safe",
        ))
        reg.register(ToolMetadata(
            name="browser_click",
            description="Clicks an element on the current page.",
            args_schema=ClickArgs,
            handler=lambda **kw: browser_primitives.click(**kw),
            required_permission="browser.click",
            risk_level="moderate",
        ))
        reg.register(ToolMetadata(
            name="browser_type_text",
            description="Types text into an input or contenteditable element on the page.",
            args_schema=TypeTextArgs,
            handler=lambda **kw: browser_primitives.type_text(**kw),
            required_permission="browser.type_text",
            risk_level="moderate",
        ))
        reg.register(ToolMetadata(
            name="browser_press_key",
            description="Presses a keyboard key on the browser page.",
            args_schema=PressKeyArgs,
            handler=lambda **kw: browser_primitives.press_key(**kw),
            required_permission="browser.press_key",
            risk_level="moderate",
        ))
        reg.register(ToolMetadata(
            name="browser_scroll",
            description="Scrolls the browser page up or down.",
            args_schema=ScrollArgs,
            handler=lambda **kw: browser_primitives.scroll(**kw),
            required_permission="browser.scroll",
            risk_level="moderate",
        ))
        reg.register(ToolMetadata(
            name="browser_wait_for",
            description="Waits for an element selector to reach a specified state.",
            args_schema=WaitForArgs,
            handler=lambda **kw: browser_primitives.wait_for(**kw),
            required_permission="browser.wait_for",
            risk_level="safe",
        ))
        reg.register(ToolMetadata(
            name="browser_read_page",
            description="Reads visible text from the page (returns UntrustedText).",
            args_schema=ReadPageArgs,
            handler=lambda **kw: browser_primitives.read_page(**kw),
            required_permission="browser.read_page",
            risk_level="safe",
        ))
        reg.register(ToolMetadata(
            name="browser_screenshot",
            description="Captures a screenshot of the current browser page.",
            args_schema=ScreenshotArgs,
            handler=lambda **kw: browser_primitives.screenshot(**kw),
            required_permission="browser.screenshot",
            risk_level="safe",
        ))
        reg.register(ToolMetadata(
            name="browser_current_url",
            description="Returns current browser page URL.",
            args_schema=EmptyArgs,
            handler=lambda **kw: browser_primitives.current_url(),
            required_permission="browser.current_url",
            risk_level="safe",
        ))
        reg.register(ToolMetadata(
            name="browser_title",
            description="Returns current browser page title.",
            args_schema=EmptyArgs,
            handler=lambda **kw: browser_primitives.title(),
            required_permission="browser.title",
            risk_level="safe",
        ))
    except Exception as e:
        logger.warning("Could not register browser primitives: %s", e)

    # ── Desktop Primitives (Phase 3B) ──────────────────────────────────────────
    try:
        from computer.desktop_agent import desktop_agent
        reg.register(ToolMetadata(
            name="desktop_open_app",
            description="Opens an allowlisted desktop application.",
            args_schema=DesktopOpenArgs,
            handler=lambda **kw: desktop_agent.open_app(kw.get("app_name", "")),
            required_permission="desktop.open_app",
            risk_level="safe",
        ))
        reg.register(ToolMetadata(
            name="desktop_focus_window",
            description="Brings an allowlisted desktop application window to foreground.",
            args_schema=DesktopFocusArgs,
            handler=lambda **kw: desktop_agent.focus_window(kw.get("target", "")),
            required_permission="desktop.focus_window",
            risk_level="safe",
        ))
        reg.register(ToolMetadata(
            name="desktop_list_windows",
            description="Lists open visible windows of allowlisted applications.",
            args_schema=EmptyArgs,
            handler=lambda **kw: desktop_agent.list_windows(),
            required_permission="desktop.list_windows",
            risk_level="safe",
        ))
        reg.register(ToolMetadata(
            name="desktop_close_window",
            description="Closes an allowlisted desktop application window.",
            args_schema=DesktopCloseArgs,
            handler=lambda **kw: desktop_agent.close_window(kw.get("target", ""), confirmed=kw.get("confirmed", False)),
            required_permission="desktop.close_window",
            risk_level="moderate",
        ))
    except Exception as e:
        logger.warning("Could not register desktop primitives: %s", e)

    return reg


_default_structured_registry: Optional[StructuredToolRegistry] = None


def get_default_structured_registry() -> StructuredToolRegistry:
    """Return the cached default StructuredToolRegistry instance."""
    global _default_structured_registry
    if _default_structured_registry is None:
        try:
            from security.permissions import PermissionPolicy
            policy = PermissionPolicy()
        except Exception:
            policy = None
        _default_structured_registry = build_default_tool_registry(policy=policy)
    return _default_structured_registry


def set_default_structured_registry(reg: Optional[StructuredToolRegistry]) -> None:
    """Inject or override the default StructuredToolRegistry for testing."""
    global _default_structured_registry
    _default_structured_registry = reg
