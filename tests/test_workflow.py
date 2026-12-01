"""LangGraph integration tests (require langgraph/Copilot SDK runtime)."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from langgraph.types import Command

from app.integrations.github_client import GitHubClient
from app.integrations.jira_client import JiraClient
from app.integrations.sonarqube_client import SonarClient
from app.agents.copilot_service import CopilotService
from app.workflow.graph import build_graph


def make_graph(mock=True, attempts=0):
    github = GitHubClient("", "https://api.github.com", mock=True)
    copilot = CopilotService(mock=True)
    settings = SimpleNamespace(mock_mode=mock, max_remediation_attempts=attempts,
                               command_timeout_seconds=60, ci_timeout_seconds=5,
                               ci_poll_interval_seconds=1, ci_stabilization_seconds=0,
                               ci_required_checks="", sonar_required=True, codeql_required=False)
    graph = build_graph((JiraClient("", "", "", mock=True), github,
                         SonarClient("", "", mock=True), copilot, settings))
    return graph, github, copilot


def initial(stack="springboot"):
    return {"run_id": "test-run", "jira_key": "TEST-123", "repository": "RogersCommunications/service",
            "stack": stack, "workspace": ".", "repository_workspace": ".", "branch": "feature/test",
            "story": "Test story", "base_sha": "base", "requirements": {"summary": "Test story"},
            "repo_config": {"default_branch": "develop", "quality": {"sonar_project_key": "service"}},
            "agent_outputs": [], "errors": [], "remediation_attempts": 0}


@pytest.mark.parametrize("stack", ["springboot", "angular"])
def test_approvals_then_skip_pr_without_remote_pr(stack):
    async def scenario():
        graph, github, copilot = make_graph()
        github.create_pr = AsyncMock(wraps=github.create_pr)
        copilot.run_agent = AsyncMock(wraps=copilot.run_agent)
        cfg = {"configurable": {"thread_id": f"skip-{stack}"}}
        result = await graph.ainvoke(initial(stack), cfg)
        assert result["__interrupt__"][0].value["type"] == "architecture_approval"
        result = await graph.ainvoke(Command(resume={"approved": True}), cfg)
        assert result["__interrupt__"][0].value["type"] == "code_approval"
        result = await graph.ainvoke(Command(resume={"approved": True, "change_digest": "mock-unchanged-digest"}), cfg)
        assert result["__interrupt__"][0].value["type"] == "completion_decision"
        assert result["quality_result"]["passed"]
        github.create_pr.assert_not_awaited()
        result = await graph.ainvoke(Command(resume={"approved": True, "action": "skip_pr"}), cfg)
        assert result["status"] == "completed_without_pr"
        assert not result["pr_created"]
        github.create_pr.assert_not_awaited()
        assert [c.args[0] for c in copilot.run_agent.call_args_list] == [
            f"{stack}-architect", f"{stack}-developer", f"{stack}-test-generator"]
    asyncio.run(scenario())


def test_pr_creation_uses_selected_release_base():
    async def scenario():
        graph, github, _ = make_graph()
        github.create_pr = AsyncMock(wraps=github.create_pr)
        cfg = {"configurable": {"thread_id": "release-pr"}}
        await graph.ainvoke(initial("angular"), cfg)
        await graph.ainvoke(Command(resume={"approved": True}), cfg)
        result = await graph.ainvoke(Command(resume={"approved": True, "change_digest": "mock-unchanged-digest"}), cfg)
        assert result["__interrupt__"][0].value["type"] == "completion_decision"
        github.create_pr.assert_not_awaited()
        result = await graph.ainvoke(Command(resume={"approved": True, "action": "create_pr", "target_branch": "release/12345"}), cfg)
        assert result["status"] == "completed_with_pr"
        assert result["pr_target_branch"] == "release/12345"
        assert github.create_pr.await_args.args[3] == "release/12345"
    asyncio.run(scenario())


def test_architecture_rejection_does_not_code_or_push():
    async def scenario():
        graph, github, copilot = make_graph()
        copilot.run_agent = AsyncMock(wraps=copilot.run_agent)
        github.publish = AsyncMock()
        cfg = {"configurable": {"thread_id": "rejection"}}
        await graph.ainvoke(initial(), cfg)
        result = await graph.ainvoke(Command(resume={"approved": False}), cfg)
        assert result["status"] == "rejected"
        assert copilot.run_agent.await_count == 1
        github.publish.assert_not_awaited()
    asyncio.run(scenario())


def test_local_test_failure_does_not_push():
    async def scenario():
        graph, github, _ = make_graph(mock=False)
        github.publish = AsyncMock()
        cfg = {"configurable": {"thread_id": "failure"}}
        await graph.ainvoke(initial("angular"), cfg)
        with patch("app.workflow.graph.run_command", new=AsyncMock(return_value={"passed": False, "exit_code": 1, "output": "failed"})):
            result = await graph.ainvoke(Command(resume={"approved": True}), cfg)
        assert result["status"] == "failed"
        github.publish.assert_not_awaited()
    asyncio.run(scenario())


@pytest.mark.parametrize("outcomes,attempts", [
    ([True, True], 0), ([False], 0), ([True, False], 0), ([False, True, True], 1),
])
def test_test_progress_order_percent_and_retry_reset(outcomes, attempts, monkeypatch):
    async def scenario():
        graph, github, _ = make_graph(mock=False, attempts=attempts)
        github.publish = AsyncMock()
        events = []
        commands = [["build"], ["test"]]
        pending = iter(outcomes)
        monkeypatch.setenv("GH_TOKEN", "test-only")
        monkeypatch.setenv("JIRA_TOKEN", "test-only")

        async def check(command, workspace, timeout, env, *, on_output):
            assert env["CI"] == "true"
            assert "GH_TOKEN" not in env and "JIRA_TOKEN" not in env
            on_output("live chunk")
            passed = next(pending)
            return {"passed": passed, "exit_code": 0 if passed else 1, "output": "ok" if passed else "failed"}

        cfg = {"configurable": {"thread_id": "progress"}, "recursion_limit": 100}
        with patch("app.workflow.graph.get_stream_writer", return_value=events.append), \
             patch("app.stacks.StackProfile.checks", return_value=commands), \
             patch("app.workflow.graph.run_command", side_effect=check), \
             patch("app.security.changed_paths_since", new=AsyncMock(return_value=[])), \
             patch("app.change_scope.check_scope", return_value={"file_count": 1}), \
             patch("app.workflow.graph.workspace_digest", new=AsyncMock(return_value="digest")):
            await graph.ainvoke(initial("angular"), cfg)
            result = await graph.ainvoke(Command(resume={"approved": True}), cfg)
        progress = [e for e in events if e.get("stage") == "tests" and e["event"] in ("progress", "output")]
        attempts_events = []
        for event in progress:
            if event["phase"] == "preparing" and event["total_commands"] == 0:
                attempts_events.append([])
            attempts_events[-1].append(event)
        assert len(attempts_events) == attempts + 1
        offset = 0
        for invocation in attempts_events:
            assert invocation[0]["percent"] is None
            assert invocation[0]["completed_commands"] == 0
            assert invocation[1]["phase"] == "preparing" and invocation[1]["total_commands"] == 2
            done = 0
            for start in range(2, len(invocation), 3):
                running, output, terminal = invocation[start:start + 3]
                index = done + 1
                assert running["phase"] == output["phase"] == "running"
                assert running["event"] == "progress" and output["event"] == "output"
                assert output["output"] == "live chunk"
                for event in (running, output, terminal):
                    assert event["command_index"] == index
                    assert event["command"] == commands[index - 1]
                    assert event["total_commands"] == 2
                assert running["percent"] == output["percent"] == done * 50
                assert running["completed_commands"] == output["completed_commands"] == done
                done += 1
                assert terminal["completed_commands"] == done and terminal["percent"] == done * 50
                assert terminal["phase"] == ("completed" if outcomes[offset] else "failed")
                assert terminal["passed"] is outcomes[offset]
                offset += 1
        assert offset == len(outcomes)
        assert result["test_result"]["status"] == ("PASSED" if outcomes[-1] else "FAILED")
        github.publish.assert_not_awaited()
    asyncio.run(scenario())


def test_no_check_commands_reports_failure():
    async def scenario():
        graph, github, _ = make_graph(mock=False)
        github.publish = AsyncMock()
        events = []
        cfg = {"configurable": {"thread_id": "no-checks"}}
        with patch("app.workflow.graph.get_stream_writer", return_value=events.append), \
             patch("app.stacks.StackProfile.checks", return_value=[]), \
             patch("app.workflow.graph.run_command", new=AsyncMock()) as command:
            await graph.ainvoke(initial("angular"), cfg)
            result = await graph.ainvoke(Command(resume={"approved": True}), cfg)
        assert result["test_result"]["status"] == "FAILED"
        assert "No check commands" in result["test_result"]["checks"][0]["output"]
        progress = [e for e in events if e.get("stage") == "tests" and e["event"] == "progress"]
        assert progress[-1]["phase"] == "failed"
        assert progress[-1]["passed"] is False
        assert progress[0]["percent"] is None
        assert all(e["percent"] == 0 for e in progress[1:])
        assert all(e["command_index"] is None for e in progress)
        command.assert_not_awaited()
        github.publish.assert_not_awaited()
    asyncio.run(scenario())


def test_missing_check_executable_reports_terminal_failure():
    async def scenario():
        graph, github, _ = make_graph(mock=False)
        github.publish = AsyncMock()
        events = []
        cfg = {"configurable": {"thread_id": "missing-executable"}}
        command = ["ai-dlc-nonexistent-check-executable"]
        with patch("app.workflow.graph.get_stream_writer", return_value=events.append), \
             patch("app.stacks.StackProfile.checks", return_value=[command]), \
             patch("app.execution.shutil.which", return_value=None):
            await graph.ainvoke(initial("angular"), cfg)
            result = await graph.ainvoke(Command(resume={"approved": True}), cfg)
        progress = [e for e in events if e.get("stage") == "tests" and e["event"] == "progress"]
        final = progress[-1]
        assert final["phase"] == "failed" and final["passed"] is False
        assert final["command"] == command and final["command_index"] == 1
        assert final["completed_commands"] == final["total_commands"] == 1
        assert final["percent"] == 100  # Finished work, explicitly not success.
        assert "Executable not found" in final["activity"]
        assert result["test_result"]["status"] == "FAILED"
        github.publish.assert_not_awaited()
    asyncio.run(scenario())


def test_ci_failure_requires_a_second_pre_push_approval():
    async def scenario():
        graph, github, _ = make_graph(attempts=1)
        github.ci_snapshot = AsyncMock(side_effect=[
            {"status": "FAILED", "passed": False, "checks": [{"name": "build", "kind": "check", "status": "completed", "conclusion": "failure"}],
             "observed_check_count": 1, "pending_checks": [], "failed_checks": [{"name": "build"}], "missing_required_checks": []},
            {"status": "PASSED", "passed": True, "checks": [{"name": "build", "kind": "check", "status": "completed", "conclusion": "success"}],
             "observed_check_count": 1, "pending_checks": [], "failed_checks": [], "missing_required_checks": []},
        ])
        cfg = {"configurable": {"thread_id": "remediation"}, "recursion_limit": 100}
        await graph.ainvoke(initial("angular"), cfg)
        await graph.ainvoke(Command(resume={"approved": True}), cfg)
        result = await graph.ainvoke(Command(resume={"approved": True, "change_digest": "mock-unchanged-digest"}), cfg)
        assert result["__interrupt__"][0].value["type"] == "code_approval"
        assert result["remediation_attempts"] == 1
        result = await graph.ainvoke(Command(resume={"approved": True, "change_digest": "mock-unchanged-digest"}), cfg)
        assert result["__interrupt__"][0].value["type"] == "completion_decision"
        assert result["quality_result"]["passed"]
    asyncio.run(scenario())
