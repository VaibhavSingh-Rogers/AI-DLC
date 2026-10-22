import asyncio
from unittest.mock import AsyncMock

from app.hybrid_ci import summarize_ci
from app.integrations.github_client import GitHubClient


def test_missing_ci_cannot_pass():
    result = summarize_ci([], [], [])
    assert result["passed"] is False
    assert result["status"] == "PENDING"


def test_pending_and_failed_ci_never_pass():
    pending = summarize_ci([{"name": "build", "status": "in_progress", "conclusion": None}], [], [])
    failure = summarize_ci([{"name": "build", "status": "completed", "conclusion": "failure"}], [], [])
    assert pending["status"] == "PENDING"
    assert failure["status"] == "FAILED"
    assert failure["failed_checks"][0]["name"] == "build"


def test_required_checks_must_exist_and_have_success():
    checks = [{"name": "build", "status": "completed", "conclusion": "success"}]
    assert summarize_ci(checks, [], [], ["build"])["passed"]
    assert not summarize_ci(checks, [], [], ["build", "SonarQube"])["passed"]
    assert not summarize_ci([{"name": "build", "status": "completed", "conclusion": "skipped"}], [], [])["passed"]


def test_combines_workflows_check_runs_and_statuses():
    checks = [{"name": "lint", "status": "completed", "conclusion": "success"}]
    statuses = [{"context": "jenkins", "state": "success"}]
    workflows = [{"name": "build", "status": "completed", "conclusion": "failure", "url": "https://example.test"}]
    result = summarize_ci(checks, statuses, workflows)
    assert result["status"] == "FAILED"
    assert len(result["checks"]) == 3


def test_github_ci_snapshot_is_sha_scoped_and_deduplicates_commit_status_context():
    client = GitHubClient("token", "https://api.github.com")
    sha = "a" * 40
    client._request = AsyncMock(side_effect=[
        {"check_runs": [{"name": "build", "status": "completed", "conclusion": "success", "output": {"summary": "tests passed"}}]},
        {"statuses": [{"context": "jenkins", "state": "success"}, {"context": "jenkins", "state": "failure"}]},
        {"workflow_runs": [{"name": "CI", "head_sha": sha, "status": "completed", "conclusion": "success"},
                           {"name": "other", "head_sha": "b" * 40, "status": "completed", "conclusion": "failure"}]},
    ])
    result = asyncio.run(client.ci_snapshot("RogersCommunications/project", sha))
    assert result["status"] == "PASSED"
    assert len(result["checks"]) == 3
    assert all(sha in call.args[1] or call.args[1].endswith('/actions/runs') for call in client._request.await_args_list)


def test_mock_ci_uses_successful_committed_evidence():
    client = GitHubClient("", "https://api.github.com", mock=True)
    assert asyncio.run(client.ci_snapshot("RogersCommunications/demo", "mock-sha"))["passed"]


def test_release_and_main_working_branches_are_rejected():
    from app.integrations.github_client import GitHubError
    import pytest
    client = GitHubClient("", "https://api.github.com", mock=True)
    for branch in ("main", "release/12345", "develop", "master", "production"):
        with pytest.raises(GitHubError):
            client.validate_working_branch(branch)
    assert client.validate_working_branch("feature/ONEVA-45476") == "feature/ONEVA-45476"
