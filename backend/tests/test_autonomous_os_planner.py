"""
tests/test_autonomous_os_planner.py -- Tests for ReActPlannerAgent and Autonomous OS Tool.
"""
from __future__ import annotations

from unittest.mock import MagicMock, patch
import pytest

from brain.planner_agent import (
    GoalDecompositionPlan,
    PlannedStep,
    ReActPlannerAgent,
    SelfHealingAction,
    planner_agent,
)
from tools.autonomous_os_tool import (
    autonomous_os_handler,
    AUTONOMOUS_OS_KEYWORDS,
    get_last_goal,
    set_last_goal,
)
from tools.registry import tool_router


class TestToolRouterAutonomousOS:
    def test_routing_matches_autonomous_commands(self):
        sample_queries = [
            "run the tests in backend",
            "run pytest",
            "organize my downloads folder",
            "clean up my desktop files",
            "check the disk space",
            "search for all pdf documents",
            "read the log file",
            "what files are in this folder",
            "try again",
            "retry",
            "do it again",
        ]
        for query in sample_queries:
            matched_tool = tool_router.get_matching_tool(query)
            assert matched_tool is not None, f"Query '{query}' failed to match any tool"
            assert matched_tool.name == "autonomous_os", f"Query '{query}' matched {matched_tool.name} instead of autonomous_os"


class TestReActPlannerExecution:
    @pytest.fixture
    def mock_planner(self):
        planner = ReActPlannerAgent()
        planner._client = MagicMock()
        return planner

    def test_successful_multi_step_execution(self, mock_planner, tmp_path):
        sample_plan = GoalDecompositionPlan(
            goal="create a note and check directory",
            thought="Write the file, then verify it exists",
            steps=[
                PlannedStep(
                    step_number=1,
                    action="file.write",
                    parameters={"path": str(tmp_path / "hello.txt"), "content": "Bujji is active"},
                    description="Write hello.txt",
                    expected_outcome="File created",
                ),
                PlannedStep(
                    step_number=2,
                    action="file.summary",
                    parameters={"folder": str(tmp_path)},
                    description="Get folder summary",
                    expected_outcome="Directory summary returned",
                ),
            ],
        )

        with patch.object(mock_planner, "plan_goal", return_value=sample_plan):
            res = mock_planner.execute_goal("create a note and check directory")
            assert res.success
            assert res.steps_total == 2
            assert res.steps_executed == 2
            assert (tmp_path / "hello.txt").exists()
            assert "Bujji is active" in (tmp_path / "hello.txt").read_text()

    def test_ring_2_confirmation_interception(self, mock_planner, tmp_path):
        target_file = tmp_path / "to_delete.txt"
        target_file.write_text("critical data")

        sample_plan = GoalDecompositionPlan(
            goal="delete old files",
            thought="Remove the file",
            steps=[
                PlannedStep(
                    step_number=1,
                    action="terminal.execute",
                    parameters={"command": f"Remove-Item '{target_file}'"},
                    description="Remove target file",
                    expected_outcome="File deleted",
                ),
            ],
        )

        with patch.object(mock_planner, "plan_goal", return_value=sample_plan):
            # Without confirmation
            res = mock_planner.execute_goal("delete old files", confirmed=False)
            assert not res.success
            assert res.requires_confirmation
            assert target_file.exists()
            assert "confirmation" in res.spoken_summary.lower()

            # With confirmation
            res_confirmed = mock_planner.execute_goal("delete old files", confirmed=True)
            assert res_confirmed.success
            assert not target_file.exists()

    def test_self_healing_recovery_on_step_failure(self, mock_planner, tmp_path):
        # Step 1 fails, self-healing adapts and executes alternative step which succeeds
        failing_step = PlannedStep(
            step_number=1,
            action="file.read",
            parameters={"path": str(tmp_path / "non_existent.txt")},
            description="Read missing file",
            expected_outcome="Read content",
        )
        sample_plan = GoalDecompositionPlan(
            goal="read config",
            thought="Try reading config",
            steps=[failing_step],
        )

        real_file = tmp_path / "actual_config.txt"
        real_file.write_text("system_ready = true")

        heal_action = SelfHealingAction(
            analysis="File was named actual_config.txt instead of non_existent.txt",
            can_recover=True,
            alternative_step=PlannedStep(
                step_number=1,
                action="file.read",
                parameters={"path": str(real_file)},
                description="Read actual config",
                expected_outcome="Config read",
            ),
            user_explanation="Found actual_config.txt and read it.",
        )

        with patch.object(mock_planner, "plan_goal", return_value=sample_plan), \
             patch.object(mock_planner, "_attempt_self_heal", return_value=heal_action):
            res = mock_planner.execute_goal("read config")
            assert res.success
            assert res.steps_executed == 2  # 1 initial + 1 healed

    def test_fast_path_test_planning(self):
        plan = planner_agent.plan_goal("Run the test in the back end")
        assert plan is not None
        assert len(plan.steps) == 1
        assert "pytest" in plan.steps[0].command
        assert plan.steps[0].timeout >= 30.0

    def test_assistant_organize_report_persona(self):
        planner = ReActPlannerAgent()
        report = planner._generate_final_report(
            goal="organize my downloads folder",
            history=[{"action": "file.organize", "result": {"total_files_organized": 112}}],
            success=True,
        )
        assert "112 files" in report
        assert "Sir" in report
        assert "kanna" not in report.lower()
        assert "bangaru" not in report.lower()

        # Zero files organized case
        report_zero = planner._generate_final_report(
            goal="organize downloads",
            history=[{"action": "file.organize", "result": {"total_files_organized": 0}}],
            success=True,
        )
        assert "already clean" in report_zero

    def test_retry_functionality(self):
        set_last_goal("check running processes")
        with patch.object(planner_agent, "execute_goal") as mock_exec:
            mock_res = MagicMock()
            mock_res.spoken_summary = "CPU processes checked."
            mock_res.requires_confirmation = False
            mock_exec.return_value = mock_res

            out = autonomous_os_handler("try again")
            assert "Retrying for you now" in out
            assert "CPU processes checked" in out
            mock_exec.assert_called_once_with("check running processes", confirmed=False)
