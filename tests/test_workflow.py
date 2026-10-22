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
