"""

brain/planner.py -- Multi-step Task Planner for Bujji SI Core.

Decomposes complex or compound user requests into an executable plan of atomic TaskSteps:

- Sequential execution

- Dependency handling

- Verification after critical steps

- Automatic retry on recoverable failure

- Partial failure reporting without crashing

"""

from __future__ import annotations

import logging

import uuid

from typing import Any, Callable, Dict, List, Optional

from brain.task_state import TaskState, TaskStatus, TaskStep, TaskType

logger = logging.getLogger("bujji.brain.planner")

class Planner:

    """Decomposes compound user requests into verified multi-step task graphs."""

    def plan(self, task: TaskState) -> List[TaskStep]:

        """Generate an execution plan based on task classification."""

        steps: List[TaskStep] = []

        # 1. Compound multi-step task ("X, then Y")

        if task.task_type == TaskType.COMPOUND_PLAN:

            if task.action == "os.open_and_type":
                app_name = task.parameters.get("app", task.target or "notepad")
                text = task.parameters.get("text", "")
                steps = [
                    TaskStep(
                        step_id="open_type_1",
                        description=f"Open {app_name} and type text",
                        tool_or_action="os.open_and_type",
                        parameters={"app": app_name, "text": text},
                        verification_rule="app_process_or_window_exists",
                    )
                ]
                task.steps = steps
                return steps

            sub_commands = task.parameters.get("sub_commands", [])

            from brain.intent_engine import intent_engine

            for i, cmd in enumerate(sub_commands, 1):

                sub_task = intent_engine.parse(cmd, language=task.language)

                sub_steps = self.plan(sub_task)

                for s in sub_steps:

                    s.step_id = f"{i}_{s.step_id}"

                    steps.append(s)

            task.steps = steps

            task.log(f"Planner built compound plan with {len(steps)} atomic steps")

            return steps

        # 2. ChatGPT Automation Plan

        if task.task_type == TaskType.CHATGPT_AUTOMATION:

            from computer.browser_agent import formulate_strong_chatgpt_prompt

            raw_prompt = task.parameters.get("prompt", task.message or "")

            prompt = formulate_strong_chatgpt_prompt(raw_prompt)

            task.parameters.setdefault("strong_prompt", prompt)

            import urllib.parse

            q_url = f"https://chatgpt.com/?q={urllib.parse.quote(prompt)}" if prompt else "https://chatgpt.com"

            steps = [

                TaskStep(

                    step_id="chatgpt_1",

                    description=f"Open ChatGPT search for: {prompt[:40]}...",

                    tool_or_action="browser.open_chatgpt",

                    parameters={"url": q_url, "prompt": prompt},

                    verification_rule="page_loaded",

                ),

                TaskStep(

                    step_id="chatgpt_2",

                    description=f"Type requested prompt into ChatGPT: {prompt[:40]}...",

                    tool_or_action="browser.type_chatgpt_prompt",

                    parameters={"prompt": prompt, "submit": True},

                    verification_rule="prompt_submitted",

                ),

                TaskStep(

                    step_id="chatgpt_3",

                    description="Verify ChatGPT prompt was sent and response started",

                    tool_or_action="browser.verify_chatgpt_response",

                    parameters={},

                    verification_rule="response_streaming_or_received",

                ),

            ]

            task.steps = steps

            task.log(f"Planner built ChatGPT automation plan with {len(steps)} steps")

            return steps

        # 3. WhatsApp Call Plan

        if task.task_type == TaskType.WHATSAPP_CALL:

            recipient = task.recipient or ""

            call_type = task.parameters.get("call_type", "voice")

            steps = [

                TaskStep(

                    step_id="wa_call_1",

                    description=f"Make WhatsApp {call_type} call to {recipient}",

                    tool_or_action="whatsapp.make_call",

                    parameters={"recipient": recipient, "call_type": call_type},

                    verification_rule="call_initiated",

                ),

            ]

            task.steps = steps

            task.log(f"Planner built WhatsApp call plan for {recipient!r}")

            return steps

        # 3b. WhatsApp Messaging Plan

        if task.task_type == TaskType.WHATSAPP_MESSAGE:

            recipient = task.recipient or ""

            msg = task.message or ""

            steps = [

                TaskStep(

                    step_id="wa_1",

                    description=f"Send WhatsApp message to {recipient}: {msg[:30]}...",

                    tool_or_action="whatsapp.send_message",

                    parameters={"recipient": recipient, "message": msg},

                    verification_rule="delivery_verified",

                ),

            ]

            task.steps = steps

            task.log(f"Planner built WhatsApp messaging plan with {len(steps)} steps")

            return steps

        # 4. Browser Workflow Plan

        if task.task_type == TaskType.BROWSER_WORKFLOW:

            url = task.target or "https://google.com"

            steps = [

                TaskStep(

                    step_id="browser_1",

                    description=f"Navigate to {url}",

                    tool_or_action="browser.navigate",

                    parameters={"url": url},

                    verification_rule="page_loaded",

                )

            ]

            task.steps = steps

            task.log("Planner built Browser Workflow plan")

            return steps

        # 4. Standard App Launch

        if task.task_type == TaskType.APP_LAUNCH:

            app_name = task.target or ""

            steps = [

                TaskStep(

                    step_id="app_1",

                    description=f"Launch application: {app_name}",

                    tool_or_action="os.launch_app",

                    parameters={"app": app_name},

                    verification_rule="app_process_or_window_exists",

                ),

            ]

            task.steps = steps

            task.log("Planner built single-step App Launch plan")

            return steps

        # 5. Media / Music Control

        if task.task_type == TaskType.MEDIA_CONTROL:

            steps = [

                TaskStep(

                    step_id="media_1",

                    description=f"Play music: {task.target}",

                    tool_or_action="music.play",

                    parameters=task.parameters,

                    verification_rule="app_process_or_window_exists",

                )

            ]

            task.steps = steps

            task.log(f"Planner built Media/Music plan for {task.target!r}")

            return steps

        # 6. Harmless Confirmation Test Action (Phase 4A)

        if task.action == "confirm_test":

            steps = [

                TaskStep(

                    step_id="confirm_test_1",

                    description="Execute harmless confirm test",

                    tool_or_action="confirm_test",

                    parameters=task.parameters,

                    verification_rule="confirm_test_verified",

                )

            ]

            task.steps = steps

            task.log("Planner built confirm_test step with verification rule")

            return steps

        # 7. Direct Tool / Scheduler

        if task.task_type == TaskType.DIRECT_TOOL:

            action_name = task.action if "." in task.action else f"tool.{task.action}"

            steps = [

                TaskStep(

                    step_id="tool_1",

                    description=f"Execute tool: {task.action}",

                    tool_or_action=action_name,

                    parameters=task.parameters,

                ),

            ]

            task.steps = steps

            return steps

        # 8. OS System Actions (cursor, click, double click, right click, scroll, etc.)

        if task.action and task.action.startswith("os."):

            steps = [

                TaskStep(

                    step_id="os_1",

                    description=f"Execute OS action: {task.action}",

                    tool_or_action=task.action,

                    parameters=task.parameters,

                )

            ]

            task.steps = steps

            return steps

        # 9. Fallback general task

        steps = [

            TaskStep(

                step_id="gen_1",

                description="Process general request with LLM",

                tool_or_action="llm.generate",

                parameters={"query": task.raw_utterance},

            )

        ]

        task.steps = steps

        return steps

# Global singleton

planner = Planner()

