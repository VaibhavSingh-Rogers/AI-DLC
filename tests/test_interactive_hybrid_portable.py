"""Portable regression tests that require no live network or Copilot SDK."""
import asyncio
import subprocess
from pathlib import Path
from unittest.mock import AsyncMock

from app.hybrid_ci import summarize_ci
from app.integrations.github_client import GitHubClient, GitHubError
from app.workflow.state import AIDLCState


def test_review_base_sha_is_in_graph_state():
    assert "base_sha" in AIDLCState.__annotations__
    assert "review_feedback" in AIDLCState.__annotations__


def test_ci_monitor_uses_actions_when_checks_api_returns_403():
    client = GitHubClient("token", "https://api.github.com")
    sha = "a" * 40
    client._request = AsyncMock(side_effect=[
        GitHubError("Checks API forbidden", 403),
        {"statuses": []},
        {"workflow_runs": [{"name": "build", "head_sha": sha, "status": "completed", "conclusion": "success"}]},
    ])
    result = asyncio.run(client.ci_snapshot("RogersCommunications/example", sha))
    assert result["passed"] is True
    assert result["source_errors"]["checks"].startswith("GitHub 403")
    assert result["available_sources"] == ["statuses", "actions"]


def test_ci_monitor_never_pretends_pending_actions_are_green():
    client = GitHubClient("token", "https://api.github.com")
    sha = "b" * 40
    client._request = AsyncMock(side_effect=[
        GitHubError("Checks forbidden", 403),
        {"statuses": []},
        {"workflow_runs": [{"name": "build", "head_sha": sha, "status": "in_progress", "conclusion": None}]},
    ])
    result = asyncio.run(client.ci_snapshot("RogersCommunications/example", sha))
    assert result["status"] == "PENDING"
    assert result["passed"] is False


def test_ci_monitor_never_passes_without_any_accessible_signal():
    client = GitHubClient("token", "https://api.github.com")
    sha = "c" * 40
    client._request = AsyncMock(side_effect=[GitHubError("Forbidden", 403)] * 3)
    result = asyncio.run(client.ci_snapshot("RogersCommunications/example", sha))
    assert result["status"] == "PENDING"
    assert result["observed_check_count"] == 0
    assert set(result["source_errors"]) == {"checks", "statuses", "actions"}


def test_existing_failed_check_still_fails_even_when_other_source_succeeds():
    result = summarize_ci([], [{"context": "Jenkins", "state": "failure"}],
                          [{"name": "Actions", "status": "completed", "conclusion": "success"}],
                          source_errors={"checks": "Forbidden"})
    assert result["status"] == "FAILED" and not result["passed"]


def test_git_diff_to_original_sha_remains_visible_after_commit(tmp_path):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()
    git("init", "-q")
    git("config", "user.name", "AI DLC Test")
    git("config", "user.email", "test@example.invalid")
    (tmp_path / "file.txt").write_text("before\n")
    git("add", "file.txt")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (tmp_path / "file.txt").write_text("after\n")
    git("add", "file.txt")
    git("commit", "-qm", "generated change")
    assert "file.txt" in git("diff", "--name-only", base)
    assert "+after" in git("diff", base)


def test_copilot_session_is_reused_across_review_messages(tmp_path, monkeypatch):
    """Pure SDK contract mock: a follow-up must resume, not create a fresh chat."""
    import importlib.util
    import sys
    import types
    from types import SimpleNamespace

    sessions = {}
    stats = {"created": 0, "resumed": 0}

    class FakeReject:
        def __init__(self, feedback=""): self.feedback = feedback

    class FakePermissionHandler:
        @staticmethod
        def approve_all(request, invocation): return "approved"

    class FakeSession:
        def __init__(self): self.messages = []
        async def send_and_wait(self, text, timeout=None):
            self.messages.append(text)
            return SimpleNamespace(data=SimpleNamespace(content="Response from same session"))

    class FakeClient:
        def __init__(self, **kwargs): pass
        async def __aenter__(self): return self
        async def __aexit__(self, *args): pass
        async def create_session(self, **kwargs):
            stats["created"] += 1
            instance = FakeSession()
            sessions[kwargs["session_id"]] = instance
            # deny modifications when in architecture-only mode
            assert isinstance(kwargs["on_permission_request"](SimpleNamespace(kind="write"), {}), FakeReject)
            return instance
        async def resume_session(self, session_id, **kwargs):
            stats["resumed"] += 1
            if session_id not in sessions: raise RuntimeError("session not found")
            assert isinstance(kwargs["on_permission_request"](SimpleNamespace(kind="write"), {}), FakeReject)
            return sessions[session_id]

    fake = types.ModuleType("copilot")
    fake.CopilotClient = FakeClient
    session = types.ModuleType("copilot.session")
    session.PermissionHandler = FakePermissionHandler
    rpc = types.ModuleType("copilot.rpc")
    rpc.PermissionDecisionReject = FakeReject
    with monkeypatch.context() as context:
        context.setitem(sys.modules, "copilot", fake)
        context.setitem(sys.modules, "copilot.session", session)
        context.setitem(sys.modules, "copilot.rpc", rpc)
        source = Path(__file__).resolve().parents[1] / "app" / "agents" / "copilot_service.py"
        spec = importlib.util.spec_from_file_location("copilot_under_test", source)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        service = module.CopilotService()
        async def scenario():
            await service.run_agent("generic-architect", "Draft architecture", tmp_path, read_only=True,
                                    run_id="1234", session_tag="architecture")
            await service.run_agent("interactive-reviewer", "Explain architecture", tmp_path, read_only=True,
                                    run_id="1234", session_tag="architecture")
        asyncio.run(scenario())
    assert stats == {"created": 1, "resumed": 2}  # first lookup fails, second resumes
    assert len(sessions["ai-dlc-1234-architecture"].messages) == 2


def test_failing_check_does_not_end_pipeline_with_other_checks_in_progress():
    result = summarize_ci(
        [{"name": "Sonar", "status": "completed", "conclusion": "failure"}],
        [],
        [{"name": "build", "status": "in_progress", "conclusion": None}],
    )
    assert result["status"] == "PENDING"
    assert result["failed_checks"]  # but continue to wait for build
    assert result["pending_checks"]
