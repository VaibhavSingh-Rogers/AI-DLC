"""Standalone regression tests that run without external service credentials."""
import asyncio
import subprocess
from unittest.mock import AsyncMock, patch

from app.integrations.github_client import GitHubClient, GitHubError
from app.security import workspace_digest
from app.store import RunStore
from app.stacks import stacks


def test_access_scoped_repo_discovery_paginates_and_filters_org():
    github = GitHubClient('test-token', 'https://api.github.com', organization='RogersCommunications')
    first = [dict(full_name=f'RogersCommunications/service-{i}',
                  default_branch='trunk', owner={'login':'RogersCommunications'}, archived=False,
                  disabled=False, permissions={'push': True}) for i in range(99)]
    first += [dict(full_name='other/private', default_branch='main',
                   owner={'login':'other'}, archived=False, disabled=False)]
    last = [dict(full_name='RogersCommunications/more', default_branch='main',
                 owner={'login':'RogersCommunications'}, archived=False, disabled=False)]
    github._request = AsyncMock(side_effect=[first, last])
    results = asyncio.run(github.list_repositories())
    assert len(results) == 100
    assert all(repo['full_name'].startswith('RogersCommunications/') for repo in results)
    assert github._request.await_args_list[0].args[1] == '/user/repos'
    assert github._request.await_args_list[1].kwargs['params']['page'] == 2


def test_remote_branch_is_never_created_on_workspace_preparation(tmp_path):
    github = GitHubClient('token', 'https://api.github.com')
    github.available_branch_name = AsyncMock(return_value={'branch_name': 'feature/JIRA-123', 'collision_count': 0})
    github.create_branch = AsyncMock(side_effect=AssertionError('unexpected remote mutation'))
    github._git = AsyncMock(return_value='')
    directory, branch, _ = asyncio.run(github.prepare_workspace(
        'RogersCommunications/repo', str(tmp_path), 'run123', 'feature/JIRA-123', 'main'))
    assert branch == 'feature/JIRA-123'
    assert str(tmp_path) in directory
    github.create_branch.assert_not_awaited()
    commands = [call.args[0] for call in github._git.await_args_list]
    assert ['switch', '-c', 'feature/JIRA-123'] in commands
    assert any(cmd[:3] == ['clone', '--branch', 'main'] for cmd in commands)


def test_store_survives_recreation_and_only_one_claim(tmp_path):
    db = tmp_path / 'runs.sqlite3'
    async def scenario():
        first = RunStore(db)
        await first.put('run-1', {'phase': 'awaiting_approval', 'pending_approval': {'type': 'code_approval'}, 'events': []})
        other = RunStore(db)
        assert (await other.get('run-1'))['phase'] == 'awaiting_approval'
        assert not await other.claim_approval('run-1', 'architecture_approval')
        assert await other.claim_approval('run-1', 'code_approval')
        assert not await first.claim_approval('run-1', 'code_approval')
        await other.add_event('run-1', {'event': 'completed'})
        assert (await first.get('run-1'))['events'][0]['id'] == 1
    asyncio.run(scenario())


def test_worktree_review_fingerprint_changes_with_untracked_files(tmp_path):
    def git(*args):
        return subprocess.run(['git', *args], cwd=tmp_path, check=True, capture_output=True, text=True).stdout
    git('init')
    git('config', 'user.name', 'Test')
    git('config', 'user.email', 'test@example.com')
    (tmp_path / 'README.md').write_text('base')
    git('add', '.')
    git('commit', '-m', 'base')
    digest1 = asyncio.run(workspace_digest(str(tmp_path)))
    (tmp_path / 'README.md').write_text('edited')
    digest2 = asyncio.run(workspace_digest(str(tmp_path)))
    (tmp_path / 'new.txt').write_text('new')
    digest3 = asyncio.run(workspace_digest(str(tmp_path)))
    assert len(digest1) == 64
    assert len({digest1, digest2, digest3}) == 3


def test_detect_angular_before_generic_node(tmp_path):
    (tmp_path / 'angular.json').write_text('{}')
    (tmp_path / 'package.json').write_text('{"dependencies": {"@angular/core": "^20.0.0"}}')
    assert stacks.detect(tmp_path).name == 'angular'
