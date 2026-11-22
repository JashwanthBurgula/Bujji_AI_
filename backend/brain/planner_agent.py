"""
brain/planner_agent.py -- ReAct Multi-Step Goal Planner for Autonomous OS & Terminal Control.

Deconstructs complex natural language goals into sequential tool steps:
- Powershell/terminal commands
- File searching, reading, writing, moving, recycling, organizing
- Desktop window & app automation

Includes a Self-Healing ReAct loop:
- Executes each step
- Observes real execution output
- If an error occurs, reflects and adapts alternative approaches (up to 2 healing retries)
- Halts safely on Ring 2 destructive actions requesting user confirmation
- Generates warm, concise spoken reports in Mother Voice for TTSManager.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from dotenv import load_dotenv
from google import genai
from google.genai import types
from pydantic import BaseModel, Field

from computer.computer_agent import computer_agent

load_dotenv()
logger = logging.getLogger("bujji.brain.planner_agent")

DEFAULT_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.1-flash-lite")


# ── Pydantic Schemas for Structured Output ────────────────────────────────────

class PlannedStep(BaseModel):
    step_number: int = Field(description="Step sequence number starting from 1")
    action: str = Field(
        description=(
            "Exact action name: 'terminal.execute', 'file.search', 'file.read', "
            "'file.write', 'file.move', 'file.copy', 'file.recycle', 'file.organize', "
            "'file.summary', 'os.launch_app', 'os.focus_window', 'os.screenshot'"
        )
    )
    command: str = Field(default="", description="PowerShell command for terminal.execute")
    path: str = Field(default="", description="File path for file.read, file.write, file.recycle, or window title")
    folder: str = Field(default="", description="Folder path for file.organize, file.summary, or base_dir")
    pattern: str = Field(default="", description="Wildcard search pattern, e.g. *.pdf")
    content: str = Field(default="", description="Content to write for file.write")
    source: str = Field(default="", description="Source file path for file.move, file.copy")
    destination: str = Field(default="", description="Destination file path for file.move, file.copy")
    app: str = Field(default="", description="App name for os.launch_app")
    timeout: float = Field(default=30.0, description="Execution timeout in seconds")
    description: str = Field(description="Brief human explanation of what this step accomplishes")
    expected_outcome: str = Field(default="", description="What output or effect indicates success")

    def __init__(self, **data: Any):
        raw_params = data.pop("parameters", None)
        super().__init__(**data)
        if isinstance(raw_params, dict):
            if "command" in raw_params and not self.command:
                self.command = str(raw_params["command"])
            if "path" in raw_params and not self.path:
                self.path = str(raw_params["path"])
            if "folder" in raw_params and not self.folder:
                self.folder = str(raw_params["folder"])
            if "base_dir" in raw_params and not self.folder:
                self.folder = str(raw_params["base_dir"])
            if "pattern" in raw_params and not self.pattern:
                self.pattern = str(raw_params["pattern"])
            if "content" in raw_params and not self.content:
                self.content = str(raw_params["content"])
            if "source" in raw_params and not self.source:
                self.source = str(raw_params["source"])
            if "destination" in raw_params and not self.destination:
                self.destination = str(raw_params["destination"])
            if "app" in raw_params and not self.app:
                self.app = str(raw_params["app"])
            if "timeout" in raw_params:
                self.timeout = float(raw_params["timeout"])

    @property
    def parameters(self) -> Dict[str, Any]:
        p: Dict[str, Any] = {}
        if self.command:
            p["command"] = self.command
            p["cmd"] = self.command
        if self.path:
            p["path"] = self.path
            p["target"] = self.path
        if self.folder:
            p["folder"] = self.folder
            p["base_dir"] = self.folder
            p["dir"] = self.folder
        if self.pattern:
            p["pattern"] = self.pattern
            p["query"] = self.pattern
        if self.content:
            p["content"] = self.content
        if self.source:
            p["source"] = self.source
            p["src"] = self.source
        if self.destination:
            p["destination"] = self.destination
            p["dst"] = self.destination
        if self.app:
            p["app"] = self.app
            p["target"] = self.app
        if self.timeout:
            p["timeout"] = self.timeout
        return p


class GoalDecompositionPlan(BaseModel):
    goal: str = Field(description="The original user goal")
    thought: str = Field(description="Strategic reasoning about how to achieve the goal safely")
    steps: List[PlannedStep] = Field(description="Ordered list of steps to execute")


class SelfHealingAction(BaseModel):
    analysis: str = Field(description="Analysis of why the previous step failed")
    can_recover: bool = Field(description="True if an alternative command/action can succeed")
    alternative_step: Optional[PlannedStep] = Field(
        default=None,
        description="The alternative step to execute instead, or null if cannot recover",
    )
    user_explanation: str = Field(description="Short spoken explanation of what happened")


@dataclass
class GoalExecutionResult:
    goal: str
    success: bool
    spoken_summary: str
    steps_total: int
    steps_executed: int
    step_history: List[Dict[str, Any]] = field(default_factory=list)
    requires_confirmation: bool = False
    confirmation_prompt: Optional[str] = None
    error: Optional[str] = None


class ReActPlannerAgent:
    """Autonomous ReAct planner that executes multi-step OS and terminal tasks."""

    def __init__(self, model_name: str = DEFAULT_MODEL):
        self.model_name = model_name
        self._client: Optional[genai.Client] = None
        self._init_client()

    def _init_client(self) -> None:
        api_key = os.getenv("GEMINI_API_KEY")
        if api_key:
            try:
                self._client = genai.Client(api_key=api_key)
            except Exception as e:
                logger.warning("[PlannerAgent] Failed to init Google GenAI client: %s", e)

    def plan_goal(self, goal: str) -> Optional[GoalDecompositionPlan]:
        """Uses Gemini structured output (or fast-path) to decompose the goal into atomic steps."""
        import re, time
        from pathlib import Path

        # 1. Deterministic fast-path for common developer commands (zero latency, zero 503 risk)
        lower_goal = goal.lower()
        if re.search(r"\b(?:all\s+tests?|all\s+suites?|full\s+test)\b", lower_goal):
            logger.info("[PlannerAgent] Fast-path triggered for running all test suites")
            return GoalDecompositionPlan(
                goal=goal,
                thought="Run all backend test suites via test_all_suites.py",
                steps=[
                    PlannedStep(
                        step_number=1,
                        action="terminal.execute",
                        command="pytest tests/test_all_suites.py -q",
                        timeout=90.0,
                        description="Run full backend test suite",
                        expected_outcome="All test suites pass",
                    )
                ],
            )
        elif re.search(r"\b(?:run|ran|randhi|execute|start)\b.*\b(?:tests?|pytest|backend\s+tests?)\b", lower_goal) or \
             re.search(r"\b(?:test|tests|pytest)\s+(?:in\s+)?(?:the\s+)?backend\b", lower_goal):
            logger.info("[PlannerAgent] Fast-path triggered for running backend tests")
            return GoalDecompositionPlan(
                goal=goal,
                thought="Run the core backend test suites to verify functionality",
                steps=[
                    PlannedStep(
                        step_number=1,
                        action="terminal.execute",
                        command="pytest tests/test_terminal_and_files.py tests/test_autonomous_os_planner.py tests/test_remote_companion.py tests/test_copilot.py -q",
                        timeout=60.0,
                        description="Run core backend tests using pytest",
                        expected_outcome="All test results displayed",
                    )
                ],
            )

        if not self._client:
            logger.error("[PlannerAgent] Google GenAI client is not initialized")
            return None

        user_home = Path.home().resolve()
        downloads_dir = user_home / "Downloads"
        docs_dir = user_home / "Documents"
        desktop_dir = user_home / "Desktop"

        prompt = f"""You are Bujji's Autonomous OS Task Planner.
The user wants to achieve this goal on their Windows computer:
"{goal}"

Exact System Paths on this PC:
- Active User Home: {user_home}
- Downloads Folder: {downloads_dir}
- Documents Folder: {docs_dir}
- Desktop Folder: {desktop_dir}
- Active Project Folder: {Path.cwd()}
(IMPORTANT: Always use these exact paths. Do not use placeholders like 'C:\\Users\\Default'.)

Available Actions and their parameters:
1. "terminal.execute": use command="<powershell command>", timeout=30.0
   - Use for running tests (pytest), listing processes, system diagnostics, git, pip, python scripts.
   - For CPU/RAM checks: command="Get-Process | Sort-Object CPU -Descending | Select-Object -First 5 Name, Id, CPU, WorkingSet | Format-Table -AutoSize"
2. "file.search": use folder="{docs_dir}", pattern="*.pdf"
3. "file.read": use path="<file path>", timeout=30.0
4. "file.write": use path="<file path>", content="<text>"
5. "file.move": use source="<source path>", destination="<dest path>"
6. "file.copy": use source="<source path>", destination="<dest path>"
7. "file.recycle": use path="<file path>" (Safely sends to Windows Recycle Bin)
8. "file.organize": use folder="{downloads_dir}" (Automatically categorizes into Documents, Images, Code, etc.)
9. "file.summary": use folder="<folder path>" (Item counts, sizes, top file types)
10. "os.launch_app": use app="<notepad|chrome|vscode|whatsapp|etc>"
11. "os.focus_window": use path="<window title>"
12. "os.screenshot": empty

Safety Rules:
- Never generate destructive format or system delete commands.
- Keep steps minimal, efficient, and precise.
- Provide clear reasoning in 'thought'.
"""

        # Model candidates with exponential backoff retry to handle 503/429 spikes smoothly
        models_to_try = [self.model_name, "gemini-1.5-flash", "gemini-2.0-flash"]
        seen = set()
        unique_models = [m for m in models_to_try if not (m in seen or seen.add(m))]

        for model_candidate in unique_models:
            for attempt in range(1, 4):
                try:
                    response = self._client.models.generate_content(
                        model=model_candidate,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            response_mime_type="application/json",
                            response_schema=GoalDecompositionPlan,
                            temperature=0.1,
                        ),
                    )
                    return GoalDecompositionPlan.model_validate_json(response.text)
                except Exception as e:
                    err_str = str(e)
                    is_transient = any(code in err_str for code in ("503", "429", "UNAVAILABLE", "RESOURCE_EXHAUSTED"))
                    if is_transient and attempt < 3:
                        sleep_time = 1.0 * (2 ** (attempt - 1))
                        logger.warning(
                            "[PlannerAgent] Attempt %d failed with transient error (%s); retrying in %.1fs...",
                            attempt, err_str[:80], sleep_time,
                        )
                        time.sleep(sleep_time)
                        continue
                    else:
                        logger.warning("[PlannerAgent] Model candidate %s failed: %s", model_candidate, err_str[:120])
                        break

        logger.error("[PlannerAgent] All model attempts failed for goal: %r", goal)
        return None

    def execute_goal(
        self,
        goal: str,
        confirmed: bool = False,
        max_self_heals: int = 2,
    ) -> GoalExecutionResult:
        """
        Executes a high-level goal using the ReAct loop with self-healing and safety guardrails.
        """
        logger.info("[PlannerAgent] Beginning execution for goal: %r", goal)
        plan = self.plan_goal(goal)
        if not plan or not plan.steps:
            return GoalExecutionResult(
                goal=goal,
                success=False,
                spoken_summary="I couldn't devise a safe plan for that request.",
                steps_total=0,
                steps_executed=0,
                error="PLANNING_FAILED",
            )

        history: List[Dict[str, Any]] = []
        executed_count = 0
        heals_used = 0

        for step in plan.steps:
            current_step = step
            step_success = False

            while not step_success:
                logger.info(
                    "[PlannerAgent] Executing step %d: %s (%s)",
                    current_step.step_number,
                    current_step.description,
                    current_step.action,
                )

                # Ensure confirmed flag is passed for terminal execution
                params = dict(current_step.parameters)
                if confirmed:
                    params["confirmed"] = True

                res = computer_agent.execute_step(current_step.action, params)
                step_record = {
                    "step_number": current_step.step_number,
                    "action": current_step.action,
                    "parameters": params,
                    "result": res,
                }
                history.append(step_record)
                executed_count += 1

                # Check for Ring 2 confirmation requirement
                if res.get("requires_confirmation"):
                    prompt = res.get("confirmation_prompt") or f"Should I proceed with {current_step.action}?"
                    logger.info("[PlannerAgent] Step requires confirmation: %s", prompt)
                    return GoalExecutionResult(
                        goal=goal,
                        success=False,
                        spoken_summary=prompt,
                        steps_total=len(plan.steps),
                        steps_executed=executed_count,
                        step_history=history,
                        requires_confirmation=True,
                        confirmation_prompt=prompt,
                    )

                if res.get("success", False):
                    step_success = True
                    break

                # Step failed: Attempt Self-Healing Reflection
                logger.warning("[PlannerAgent] Step %d failed: %s", current_step.step_number, res.get("message") or res.get("error"))
                if heals_used >= max_self_heals:
                    logger.error("[PlannerAgent] Max self-healing retries (%d) reached", max_self_heals)
                    summary = self._generate_final_report(goal, history, success=False)
                    return GoalExecutionResult(
                        goal=goal,
                        success=False,
                        spoken_summary=summary,
                        steps_total=len(plan.steps),
                        steps_executed=executed_count,
                        step_history=history,
                        error=res.get("message") or res.get("error"),
                    )

                # Attempt self-healing
                heal = self._attempt_self_heal(goal, current_step, res)
                heals_used += 1

                if heal and heal.can_recover and heal.alternative_step:
                    logger.info("[PlannerAgent] Self-healing generated alternative step: %s", heal.alternative_step.description)
                    current_step = heal.alternative_step
                else:
                    logger.warning("[PlannerAgent] Cannot recover from failure: %s", heal.user_explanation if heal else "No recovery path")
                    summary = self._generate_final_report(goal, history, success=False)
                    return GoalExecutionResult(
                        goal=goal,
                        success=False,
                        spoken_summary=heal.user_explanation if heal else "I ran into an issue and couldn't complete the task.",
                        steps_total=len(plan.steps),
                        steps_executed=executed_count,
                        step_history=history,
                        error=res.get("message") or res.get("error"),
                    )

        # All steps succeeded
        spoken_summary = self._generate_final_report(goal, history, success=True)
        return GoalExecutionResult(
            goal=goal,
            success=True,
            spoken_summary=spoken_summary,
            steps_total=len(plan.steps),
            steps_executed=executed_count,
            step_history=history,
        )

    def _attempt_self_heal(
        self,
        goal: str,
        failed_step: PlannedStep,
        result: Dict[str, Any],
    ) -> Optional[SelfHealingAction]:
        """Consults Gemini to analyze the failure and provide an alternative action."""
        if not self._client:
            return None

        prompt = f"""You are Bujji's Self-Healing Agent.
A step in the plan failed:
Goal: "{goal}"
Failed Action: {failed_step.action}
Parameters: {json.dumps(failed_step.parameters)}
Error / Output: {result.get('message') or result.get('output') or result.get('error')}

Determine if this error can be solved by modifying the command, fixing a path, or trying an alternative action.
Rules:
- Note: pytest on this machine does NOT support '--timeout' or '--timeout=N'. Do NOT use '--timeout'.
- If a test timed out or hung, run specific test files (e.g. 'pytest tests/test_terminal_and_files.py tests/test_autonomous_os_planner.py -q') or use '-k <pattern>' or '-m "not slow"'.
- If a path was not found, resolve against active user directories (Downloads, Documents, Desktop).
If yes, provide the alternative step.
If no, explain the error simply in spoken English for the user.
"""

        try:
            response = self._client.models.generate_content(
                model=self.model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=SelfHealingAction,
                    temperature=0.1,
                ),
            )
            return SelfHealingAction.model_validate_json(response.text)
        except Exception as e:
            logger.error("[PlannerAgent] Self-healing evaluation error: %s", e)
            return None

    def _generate_final_report(
        self,
        goal: str,
        history: List[Dict[str, Any]],
        success: bool,
    ) -> str:
        """Synthesizes the execution observations into a warm, clear spoken statement in Mother Voice."""
        if not history:
            return "Task completed." if success else "I was unable to complete the task."

        last_result = history[-1].get("result", {})
        last_action = history[-1].get("action", "")

        # Quick templates for common tasks to minimize latency
        if "terminal.execute" in last_action and success and ("test" in goal.lower() or "pytest" in goal.lower()):
            stdout = str(last_result.get("stdout") or "")
            m = re.search(r"(\d+\s+passed[^\n\r]*)", stdout, re.IGNORECASE)
            summary_info = m.group(1).strip() if m else "all tests completed successfully"
            return f"All done, Sir. I ran the backend tests for you, and {summary_info}."

        if "file.organize" in last_action and success:
            count = last_result.get("total_files_organized", 0)
            if count == 0:
                return "Your Downloads folder is already clean and organized, Sir. No loose files needed sorting."
            return f"I've organized all {count} files in your folder into categorized subfolders, Sir."

        if "file.summary" in last_action and success:
            files = last_result.get("files", 0)
            dirs = last_result.get("directories", 0)
            size = last_result.get("total_size_mb", 0)
            return f"The folder contains {files} files and {dirs} folders, taking up about {size} megabytes, Sir."

        # Use LLM summarizer for richer multi-step outputs
        if self._client:
            try:
                obs_summary = []
                for h in history[-3:]:
                    act = h.get("action", "")
                    r = h.get("result", {})
                    msg = r.get("output") or r.get("message") or r.get("stdout") or str(r)
                    obs_summary.append(f"- Action {act}: {msg[:200]}")

                prompt = f"""You are Bujji, an exceptionally intelligent, polite, and capable personal AI assistant.
The user is Jashwanth. Always address him respectfully as "Sir" or "Jashwanth". Never use maternal or pet terms like "kanna", "bangaru", or "sweetie".
The user requested: "{goal}"
Execution success: {success}
Execution logs:
{chr(10).join(obs_summary)}

Give a sharp, polite, and concise spoken summary of what was done and the final result (1 to 2 sentences max).
Do not use markdown, emojis, or bullet points. Speak directly to the user as their personal executive assistant.
"""
                resp = self._client.models.generate_content(
                    model=self.model_name,
                    contents=prompt,
                )
                if resp.text:
                    return resp.text.strip()
            except Exception as e:
                logger.debug("[PlannerAgent] Report generation error: %s", e)

        if success:
            return f"Done! I've completed: {goal}."
        return f"I ran into an issue while trying to: {goal}."


# Global singleton instance
planner_agent = ReActPlannerAgent()
