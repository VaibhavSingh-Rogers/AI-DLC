"""Regressions for real diagnostic: Checks 403 + Actions success + Sonar exact SHA OK."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock
import pytest

from app.hybrid_ci import summarize_ci
from app.quality_monitor import inspect_quality, resolve_sonar
from app.change_scope import check_scope


def run(coro): return asyncio.run(coro)


def settings(**values):
    defaults = dict(mock_mode=False, ci_required_checks='', codeql_required=False,
                    ci_timeout_seconds=20, ci_poll_interval_seconds=1, ci_stabilization_seconds=0,
                    sonar_url='https://sonar.example', sonar_token='test')
    return SimpleNamespace(**{**defaults, **values})


def state(sonar_required=True):
    return dict(commit_sha='a'*40, repository='RogersCommunications/CITSEL-device-ms',
                branch='feature/DAE-44-testAI', sonar_detection={
                    'project_key':'citsel-device-ms', 'required':sonar_required,
                    'status':'WAITING_FOR_ANALYSIS' if sonar_required else 'SKIPPED_NO_PROJECT'})


def clients(ci, sonar):
    return SimpleNamespace(ci_snapshot=AsyncMock(return_value=ci),
                           branch_sha=AsyncMock(return_value='a'*40)), SimpleNamespace(
                           quality_gate_for_commit=AsyncMock(return_value=sonar))


def test_real_diagnostic_case_succeeds_without_checks_permission():
    ci = summarize_ci([], [], [{"name":"spring-boot", "status":"completed", "conclusion":"success"}],
                      source_errors={"checks":"GitHub 403: API inaccessible with this token"})
    github, sonar = clients(ci, {"status":"OK","passed":True,"revision":"a"*40})
    result = run(inspect_quality(github, sonar, settings(), state()))
    assert result['passed'] and result['ci']['observed_check_count'] == 1
    assert result['sonar']['revision'] == 'a'*40
    assert result['status'] == 'PASSED'
    assert github.ci_snapshot.await_count == 1


def test_checks_403_without_actions_does_not_pass():
    ci = summarize_ci([], [], [], source_errors={'checks': '403'})
    github, sonar = clients(ci, {'status': 'OK', 'passed': True})
    clock = [0]
    async def tick(seconds): clock[0] += seconds
    result = run(inspect_quality(github, sonar, settings(ci_timeout_seconds=2), state(),
                                 clock=lambda: clock[0], sleeper=tick))
    assert not result['passed'] and result['status'] == 'UNVERIFIED'
    assert result['ci']['status'] == 'TIMED_OUT'


def test_ci_pending_waits_until_completed_and_stabilized():
    pending = summarize_ci([], [], [{"name":"spring-boot", "status":"in_progress", "conclusion":None,
                                    "url": "https://github.example/actions/runs/123", "detail": "Build running"}],
                           source_errors={'checks': '403'})
    passed = summarize_ci([], [], [{"name":"spring-boot", "status":"completed", "conclusion":"success"}],
                          source_errors={'checks': '403'})
    gh, so = clients(pending, {'status': 'OK', 'passed': True})
    gh.ci_snapshot.side_effect = [pending, pending, passed, passed]
    clock = [0]
    async def tick(seconds): clock[0] += seconds
    events = []
    result = run(inspect_quality(gh, so, settings(ci_timeout_seconds=30, ci_stabilization_seconds=1), state(),
                                 clock=lambda: clock[0], sleeper=tick, on_progress=events.append))
    assert result['passed'] and gh.ci_snapshot.await_count == 4
    assert events[0]['ci_status'] == 'PENDING'
    assert events[0]['checks'] == pending['checks']
    assert events[0]['checks'][0]['status'] == 'in_progress'
    assert events[0]['checks'][0]['url'] == "https://github.example/actions/runs/123"
    assert events[0]['checks'][0]['detail'] == "Build running"
    assert events[-1]['checks'] == result['ci']['checks'] == passed['checks']


def test_real_failed_quality_gate_remediable():
    ci = summarize_ci([], [], [{"name":"spring-boot","status":"completed","conclusion":"success"}])
    gh, so = clients(ci, {"status":"ERROR","passed":False,"revision":"a"*40})
    result = run(inspect_quality(gh, so, settings(), state()))
    assert not result['passed'] and result['remediable'] and result['status'] == 'FAILED'


@pytest.mark.parametrize("include_failed_checks", [True, False])
def test_quality_progress_reports_failed_check_count_when_available(include_failed_checks):
    ci = summarize_ci([], [], [{"name": "build", "status": "completed", "conclusion": "failure"}])
    if not include_failed_checks:
        ci.pop('failed_checks')
    gh, so = clients(ci, {})
    events = []
    result = run(inspect_quality(gh, so, settings(), state(sonar_required=False), on_progress=events.append))
    assert not result['passed']
    assert events[-1]['ci_status'] == 'FAILED'
    if include_failed_checks:
        assert events[-1]['failed_checks'] == 1
    else:
        assert 'failed_checks' not in events[-1]
    assert 'percent' not in events[-1]


def test_missing_sonar_project_auto_is_visible_skip():
    so = SimpleNamespace(project_exists=AsyncMock(return_value=False))
    result = run(resolve_sonar(so, settings(), 'example-ms', 'auto'))
    assert result['status'] == 'SKIPPED_NO_PROJECT' and not result['required']


def test_missing_sonar_project_required_blocks():
    so = SimpleNamespace(project_exists=AsyncMock(return_value=False))
    with pytest.raises(ValueError, match='does not exist'):
        run(resolve_sonar(so, settings(), 'example-ms', 'required'))


def test_off_does_not_query_sonar():
    so = SimpleNamespace(project_exists=AsyncMock(side_effect=AssertionError("should not call")))
    assert run(resolve_sonar(so, settings(), 'whatever', 'off'))['status'] == 'SKIPPED_BY_USER'
    so.project_exists.assert_not_awaited()


def test_restrict_unnecessary_changes_before_push():
    assert check_scope(['src/main/Foo.java','src/test/FooTest.java'], 3, ['src/main/', 'src/test/'])['file_count'] == 2
    with pytest.raises(ValueError, match='outside'):
        check_scope(['src/main/Foo.java','pom.xml'], 3, ['src/main/'])
    with pytest.raises(ValueError, match='approved limit'):
        check_scope(['a','b','c'], 2)
    with pytest.raises(ValueError, match='no changed files'):
        check_scope([])
