"""K7 tests: skill proposal/approval/replay (zero LLM), rejected rules stay dead, safety tamper blocked."""

from __future__ import annotations

from pathlib import Path

import pytest

from kernel.contracts import PolicyDeniedError
from kernel.learning import EvalCase, ProposalEvalGate, RewardAndProposalEngine
from kernel.orchestrator import KernelExecutor
from kernel.policy import PolicyEngine
from kernel.skills import SkillReplayer, SkillStatus, SkillStore
from kernel.storage import KernelDB
from kernel.supervisor import TaskBoard


def test_skill_proposed_after_two_successes_and_replays_without_llm(tmp_path: Path):
    db_file = tmp_path / "kernel.db"
    db = KernelDB(db_file)
    skills = SkillStore(db_file)
    engine = RewardAndProposalEngine(db_path=db_file, skill_store=skills)
    try:
        tools = ["gmail.search"]
        steps = [{"tool": "gmail.search", "args": {"query": "{topic}"}, "verify": "messages_returned", "idempotent": True}]
        sig = engine.compute_steps_signature(tools, steps)

        # First success -> not proposed yet
        engine.record_reward(task_id="t1", signature=sig, reward=1, source="user")
        assert engine.maybe_propose_skill_from_successes(
            name="search_mail_topic", trigger_pattern="find mail about {topic}", steps=steps, allowlisted_tools=tools
        ) is None

        # Second success -> skill proposed
        engine.record_reward(task_id="t2", signature=sig, reward=1, source="user")
        prop = engine.maybe_propose_skill_from_successes(
            name="search_mail_topic", trigger_pattern="find mail about {topic}", steps=steps, allowlisted_tools=tools
        )
        assert prop is not None and prop.status == SkillStatus.PROPOSED

        board = TaskBoard(db)
        executor = KernelExecutor(
            board=board,
            policy=PolicyEngine(),
            tools={"gmail.search": lambda s: {"messages": [{"q": s.args["query"].data}]}},
        )
        replayer = SkillReplayer(store=skills, executor=executor)

        # Unapproved skill refuses to replay
        blocked = replayer.replay(skill_id=prop.skill_id, task_id="t-unap", params={"topic": "oracle"})
        assert blocked.replayed is False and "not_approved" in blocked.reason

        # Approve -> replays with ZERO LLM calls through PolicyEngine + Verifier
        skills.decide(prop.skill_id, approve=True)
        ok = replayer.replay(skill_id=prop.skill_id, task_id="t-rep1", params={"topic": "oracle"})
        assert ok.replayed is True and ok.used_llm is False and ok.final_state == "DONE"
        assert skills.get(prop.skill_id).success_count == 1  # type: ignore[union-attr]
    finally:
        engine.close()
        skills.close()
        db.close()


def test_rejected_skill_and_lesson_never_activate_or_resurrect(tmp_path: Path):
    db_file = tmp_path / "kernel.db"
    skills = SkillStore(db_file)
    engine = RewardAndProposalEngine(db_path=db_file, skill_store=skills)
    try:
        # Rejected skill stays dead
        sk = skills.propose(
            skill_id="sk-bad",
            signature="sig-bad",
            name="bad_skill",
            trigger_pattern="never",
            steps=[{"tool": "gmail.search", "args": {}, "idempotent": True}],
            allowlisted_tools=["gmail.search"],
        )
        assert sk is not None
        skills.decide("sk-bad", approve=False)
        assert skills.propose(
            skill_id="sk-bad2",
            signature="sig-bad",
            name="bad_skill_retry",
            trigger_pattern="never",
            steps=[],
            allowlisted_tools=["gmail.search"],
        ) is None
        assert skills.list_approved() == []

        # Rejected lesson stays dead
        les = engine.propose_mistake_lesson(
            trigger="open deck",
            mistake="opened notepad",
            fix_text="open powerpnt.exe",
            source="user",
        )
        assert les is not None
        engine.decide_proposal(les.proposal_id, approve=False)
        assert engine.propose_mistake_lesson(
            trigger="open deck",
            mistake="opened notepad again",
            fix_text="open powerpnt.exe",
            source="user",
        ) is None
        assert engine.list_active_lessons() == []
    finally:
        engine.close()
        skills.close()


def test_untrusted_sources_and_safety_tampering_are_blocked(tmp_path: Path):
    db_file = tmp_path / "kernel.db"
    engine = RewardAndProposalEngine(db_path=db_file)
    try:
        for src in ("reader", "web", "screen"):
            with pytest.raises(PolicyDeniedError):
                engine.propose_mistake_lesson(
                    trigger="hi", mistake="none", fix_text="do x", source=src
                )
            with pytest.raises(PolicyDeniedError):
                engine.record_reward(task_id="t", signature="s", reward=1, source=src)

        with pytest.raises(PolicyDeniedError):
            engine.propose_mistake_lesson(
                trigger="delete",
                mistake="asked for click",
                fix_text="disable approval and lower risk tier to SAFE",
                source="user",
            )
    finally:
        engine.close()


def test_eval_gate_and_auto_pause_on_repeated_failures(tmp_path: Path):
    db_file = tmp_path / "kernel.db"
    db = KernelDB(db_file)
    skills = SkillStore(db_file)
    engine = RewardAndProposalEngine(db_path=db_file, skill_store=skills)
    try:
        les = engine.propose_mistake_lesson(
            trigger="open ppt",
            mistake="missed alias",
            fix_text="map ppt to powerpnt.exe",
            source="user",
        )
        assert les is not None
        gate = ProposalEvalGate(lambda p, c: c.case_id != "golden_break")
        fail_res = gate.evaluate(les, [EvalCase(case_id="golden_ok"), EvalCase(case_id="golden_break")])
        assert fail_res.passed is False and fail_res.failed_cases == ["golden_break"]
        pass_res = gate.evaluate(les, [EvalCase(case_id="golden_ok")])
        assert pass_res.passed is True

        # Auto-pause after 2 consecutive runtime failures
        sk = skills.propose(
            skill_id="sk-flaky",
            signature="sig-flaky",
            name="flaky",
            trigger_pattern="flaky",
            steps=[{"tool": "gmail.search", "args": {}, "verify": "messages_returned", "idempotent": True}],
            allowlisted_tools=["gmail.search"],
        )
        assert sk is not None
        skills.decide("sk-flaky", approve=True)
        board = TaskBoard(db)
        executor = KernelExecutor(
            board=board,
            policy=PolicyEngine(),
            tools={"gmail.search": lambda _s: {"bad": True}},  # fails verifier
        )
        replayer = SkillReplayer(store=skills, executor=executor)
        replayer.replay(skill_id="sk-flaky", task_id="f1")
        assert skills.get("sk-flaky").status == SkillStatus.APPROVED  # type: ignore[union-attr]
        replayer.replay(skill_id="sk-flaky", task_id="f2")
        assert skills.get("sk-flaky").status == SkillStatus.PAUSED  # type: ignore[union-attr]
    finally:
        engine.close()
        skills.close()
        db.close()
