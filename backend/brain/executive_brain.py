"""
brain/executive_brain.py -- Central Orchestrator & Executive Brain for Bujji SI Core.

Coordinates the full cognitive architecture:
User
  ↓
Perception (STT / text input)
  ↓
Intent Understanding (IntentEngine)
  ↓
Context & Memory Retrieval (WorkingMemory + KnowledgeGraph + LTM)
  ↓
Executive Brain Decision (Risk & Ambiguity evaluation)
  ↓
Planner (Task decomposition into atomic TaskSteps)
  ↓
Model Router (Optimal execution tier / latency path)
  ↓
Tool / Computer Agent Execution (ComputerAgent / ActionRouter)
  ↓
Observation
  ↓
Critic / Verification (Critic + Verifier)
  ↓
Final Response (Concise user-facing result, e.g. "Done.")
  ↓
Memory & Learning (LearningEngine)
"""
from __future__ import annotations

import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from brain.task_state import ErrorCode, RiskLevel, TaskState, TaskStatus, TaskType
from brain.intent_engine import intent_engine, IntentEngine
from brain.model_router import model_router, ModelRouter, ModelTier
from brain.planner import planner, Planner
from contacts.contact_resolver import contact_resolver, ContactResolver
from computer.computer_agent import computer_agent, ComputerAgent
from verification.critic import critic, Critic
from verification.verifier import verifier, Verifier
from memory.working_memory import working_memory, WorkingMemory
from memory.knowledge_graph import knowledge_graph, KnowledgeGraph
from memory.preferences import preferences
from learning.learning_engine import learning_engine, LearningEngine

logger = logging.getLogger("bujji.brain.executive")


class ExecutiveBrain:
    """The central executive intelligence of Bujji AI."""

    def __init__(
        self,
        intent: Optional[IntentEngine] = None,
        router: Optional[ModelRouter] = None,
        plan_mgr: Optional[Planner] = None,
        agent: Optional[ComputerAgent] = None,
        critic_mgr: Optional[Critic] = None,
        contacts: Optional[ContactResolver] = None,
        learning: Optional[LearningEngine] = None,
    ):
        self.intent_engine = intent or intent_engine
        self.model_router = router or model_router
        self.planner = plan_mgr or planner
        self.computer_agent = agent or computer_agent
        self.critic = critic_mgr or critic
        self.contacts = contacts or contact_resolver
        self.learning_engine = learning or learning_engine

    def process_utterance(
        self,
        text: str,
        language: str = "en",
        confirmed: bool = False,
        task_override: Optional[TaskState] = None,
    ) -> Tuple[str, TaskState]:
        """
        The master entry point for user requests.
        Returns (spoken_reply, task_state).
        """
        t0 = time.time()
        raw = text.strip()
        logger.info("[ExecutiveBrain] Processing utterance: %r (lang=%s, confirmed=%s)", raw, language, confirmed)

        # ── 1. Perception & Intent Understanding ──────────────────────────────
        task: TaskState = task_override or self.intent_engine.parse(raw, language=language)
        task.timings["intent"] = time.time() - t0
        task.log(f"Intent parsed: type={task.task_type.value} action={task.action} recip={task.recipient}")

        # Update working memory
        working_memory.set_active_task(task.task_id, goal=raw)

        # ── 2. Context & Recipient Resolution ─────────────────────────────────
        if task.recipient:
            res = self.contacts.resolve(task.recipient)
            if not res.resolved:
                if res.status == "ambiguous":
                    task.status = TaskStatus.WAITING_DISAMBIGUATION
                    task.error_code = ErrorCode.AMBIGUOUS_CONTACT
                    task.confirmation_question = res.clarification_question
                    task.output_message = res.clarification_question
                    task.completed_at = time.time()
                    working_memory.complete_task(task.task_id)
                    logger.warning("[ExecutiveBrain] Disambiguation needed: %s", res.clarification_question)
                    return res.clarification_question or "Which contact should I message?", task

                if res.status == "not_found":
                    is_wa = task.task_type in (TaskType.WHATSAPP_MESSAGE, TaskType.WHATSAPP_CALL) or task.channel == "whatsapp"
                    has_wa_mention = task.parameters.get("channel_explicit", False) or bool(re.search(r"\bwhatsapp\b", raw, re.I))
                    is_phone = bool(re.search(r"(\+?\d[\d\s\-]{7,}\d)", task.recipient or ""))

                    if is_wa and (has_wa_mention or is_phone or task.task_type == TaskType.WHATSAPP_CALL):
                        task.resolved_contact = {"canonical_name": task.recipient, "phone": task.recipient}
                        task.log(f"Contact {task.recipient!r} not in local cache; forwarding to WhatsApp Desktop to search live address book")
                    else:
                        task.status = TaskStatus.FAILED
                        task.error_code = ErrorCode.CONTACT_NOT_FOUND
                        msg = res.clarification_question or f"I couldn't find a contact named '{task.recipient}'."
                        task.output_message = msg
                        task.completed_at = time.time()
                        working_memory.complete_task(task.task_id)
                        return msg, task

            else:
                # Successfully resolved
                task.resolved_contact = res.contact.to_dict()
                task.log(f"Resolved recipient {task.recipient!r} -> {res.contact.canonical_name} ({res.contact.phone})")

        # ── 2b. Voice Confirmation Gate (Phase 4A) ───────────────────────────
        if task.requires_confirmation and not confirmed:
            from voice.confirmation import voice_confirmation_manager
            if voice_confirmation_manager.is_enabled():
                task.status = TaskStatus.AWAITING_CONFIRMATION
                question = task.confirmation_question or f"Are you sure you want to execute {task.action}?"
                task.confirmation_question = question
                task.output_message = question
                task.completed_at = time.time()
                task.log(f"Action requires voice confirmation: question={question!r}")
                return question, task
            elif getattr(task, "risk_level", None) == RiskLevel.HIGH_IMPACT:
                # Mandatory confirmation for HIGH_IMPACT actions is never bypassed even if voice confirmation is off
                task.status = TaskStatus.FAILED
                task.error_code = ErrorCode.PERMISSION_REQUIRED
                msg = f"Action '{task.action}' is HIGH_IMPACT and requires mandatory confirmation."
                task.output_message = msg
                task.completed_at = time.time()
                working_memory.complete_task(task.task_id)
                task.log(f"Blocked unconfirmed HIGH_IMPACT action {task.action!r}")
                return msg, task

        # ── 3. Planning & Model Routing ───────────────────────────────────────
        t_plan = time.time()
        steps = self.planner.plan(task)
        task.timings["planning"] = time.time() - t_plan

        route = self.model_router.route(task)
        task.log(f"Model routed: tier={route.tier.value} bypass_llm={route.bypass_llm}")

        # ── 4. Execution Pipeline ─────────────────────────────────────────────
        task.status = TaskStatus.EXECUTING
        t_exec = time.time()

        for step in steps:
            step.started_at = time.time()
            step.status = TaskStatus.EXECUTING
            task.current_step_index = steps.index(step)
            task.log(f"Executing step {step.step_id}: {step.tool_or_action}")

            # Merge task parameters into step parameters if missing
            params = dict(step.parameters)
            if task.recipient and "recipient" not in params:
                params["recipient"] = task.recipient
            if task.message and "message" not in params:
                params["message"] = task.message
            if task.target and "target" not in params and "app" not in params:
                params["target"] = task.target

            # Execute step through ComputerAgent
            try:
                step_result = self.computer_agent.execute_step(step.tool_or_action, params)
            except Exception as e:
                logger.error("[ExecutiveBrain] Step %s raised exception: %s", step.step_id, e)
                step_result = {"success": False, "error": "ACTION_FAILED", "message": str(e)}
            step.result = step_result

            # ── 5. Observation & Step-level Verification ──────────────────────
            eval_res = self.critic.evaluate_step(step, step_result)
            if not eval_res.passed:
                if eval_res.should_retry and step.retries_left > 0:
                    step.retries_left -= 1
                    task.log(f"Step {step.step_id} failed; retrying ({step.retries_left} retries left)...")
                    time.sleep(0.5)
                    try:
                        step_result = self.computer_agent.execute_step(step.tool_or_action, params)
                    except Exception as e:
                        step_result = {"success": False, "error": "ACTION_FAILED", "message": str(e)}
                    step.result = step_result
                    eval_res = self.critic.evaluate_step(step, step_result)

                if not eval_res.passed:
                    step.status = TaskStatus.FAILED
                    step.error = eval_res.diagnosis
                    task.status = TaskStatus.FAILED
                    task.error_code = ErrorCode.ACTION_FAILED
                    task.error_detail = eval_res.diagnosis
                    task.output_message = eval_res.diagnosis
                    break

            step.status = TaskStatus.COMPLETED
            step.verified = True
            step.completed_at = time.time()
            task.log(f"Step {step.step_id} completed and verified.")

        task.timings["execution"] = time.time() - t_exec

        # ── 6. Whole-Task Verification & Response Generation ─────────────────
        task_eval = self.critic.evaluate_task(task)
        if task_eval.passed:
            task.status = TaskStatus.COMPLETED
            # Elegant, concise user-facing response as demanded by user prompt
            if task.task_type in (
                TaskType.WHATSAPP_MESSAGE,
                TaskType.CHATGPT_AUTOMATION,
                TaskType.APP_LAUNCH,
                TaskType.COMPOUND_PLAN,
                TaskType.BROWSER_WORKFLOW,
            ):
                reply = "Done."
            elif steps and steps[-1].result and isinstance(steps[-1].result, dict) and "message" in steps[-1].result:
                reply = steps[-1].result["message"]
            else:
                reply = "Done."

            task.output_message = reply

            # ── 7. Learning & Personalization ────────────────────────────────
            self.learning_engine.observe_task_completion(task)
        else:
            task.status = TaskStatus.FAILED
            reply = task.output_message or task_eval.diagnosis or "I was unable to complete that action."

        task.completed_at = time.time()
        task.timings["total"] = time.time() - t0
        working_memory.complete_task(task.task_id)

        logger.info(
            "[ExecutiveBrain] Finished task %s: status=%s total_time=%.3fs reply=%r",
            task.task_id, task.status.value, task.timings["total"], reply,
        )
        return reply, task


# Global singleton
executive_brain = ExecutiveBrain()
