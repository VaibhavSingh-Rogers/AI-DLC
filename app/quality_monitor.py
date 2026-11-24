"""Verified, read-only quality monitor for an exact pushed Git SHA.

The Checks API is optional when inaccessible. Actions and statuses remain independent
sources of evidence. SonarQube is verified separately with exact revision matching.
"""
import asyncio
import time
import httpx


def decide_sonar(mode: str, project_exists: bool) -> str:
    if mode not in {"auto", "required", "off"}:
        raise ValueError("Sonar mode must be auto, required or off")
    if mode == "off":
        return "SKIPPED_BY_USER"
    if not project_exists:
        if mode == "required":
            raise ValueError("SonarQube project does not exist; choose auto/off or correct the project mapping")
        return "SKIPPED_NO_PROJECT"
    return "WAITING_FOR_ANALYSIS"


async def resolve_sonar(sonar, settings, key: str, mode: str) -> dict:
    if mode == "off":
        return {"status": "SKIPPED_BY_USER", "passed": None, "required": False}
    if not settings.sonar_url or not settings.sonar_token:
        if mode == "required":
            raise ValueError("SonarQube is required but SONAR_URL / SONAR_TOKEN is missing")
        return {"status": "SKIPPED_NOT_CONFIGURED", "passed": None, "required": False}
    try:
        exists = await sonar.project_exists(key)
    except (httpx.HTTPError, ValueError) as error:
        # Do not quietly skip an inaccessible real Sonar project.
        code = getattr(getattr(error, 'response', None), 'status_code', 'network')
        raise ValueError(f"SonarQube project lookup unavailable (HTTP {code}); fix connectivity/permissions or explicitly select Off") from error
    status = decide_sonar(mode, exists)
    return {"status": status, "passed": None, "required": status == "WAITING_FOR_ANALYSIS", "project_key": key}


async def inspect_quality(github, sonar, settings, state, *, on_progress=None, clock=time.monotonic,
                          sleeper=asyncio.sleep) -> dict:
    """Wait for confirmed exact-SHA signals. Never regenerate or push code.

    Stabilization accounts for CI providers that register runs after a push.
    Failures only prompt code remediation when a genuine failed check/gate exists.
    """
    sha, repo, branch = state['commit_sha'], state['repository'], state['branch']
    if not settings.mock_mode and await github.branch_sha(repo, branch) != sha:
        raise ValueError("Feature branch moved since the approved push; refusing to verify stale commit")
    names = [n.strip() for n in settings.ci_required_checks.split(',') if n.strip()]
    if settings.codeql_required and 'codeql' not in {n.casefold() for n in names}:
        names.append('CodeQL')
    sonar_state = state.get('sonar_detection') or {}
    if sonar_state.get('required'):
        sonar_result = {"status": "WAITING_FOR_ANALYSIS", "passed": None, "revision": sha}
    else:
        sonar_result = {**sonar_state, "passed": None}
    started = clock()
    last_change = started
    last_signature = None
    ci_result = None
    while True:
        ci_result = await github.ci_snapshot(repo, sha, names)
        signature = tuple(sorted((c['kind'], c['name'], str(c['status']), str(c['conclusion']))
                                 for c in ci_result['checks']))
        if signature != last_signature:
            last_signature, last_change = signature, clock()
        if sonar_state.get('required') and sonar_result.get('passed') is None:
            try:
                probe = await sonar.quality_gate_for_commit(sonar_state['project_key'], branch, sha)
            except (httpx.HTTPError, ValueError) as exc:
                code = getattr(getattr(exc, 'response', None), 'status_code', 'network')
                raise ValueError(f"SonarQube analysis lookup unavailable (HTTP {code}). No code remediation attempted; check token and branch analysis.") from exc
            if probe.get('status') != 'NO_ANALYSIS_FOR_COMMIT':
                sonar_result = probe
        if on_progress:
            progress = {"stage": "quality", "event": "progress", "activity": "Verifying pushed SHA",
                        "ci_status": ci_result['status'], "observed_checks": ci_result['observed_check_count'],
                        "checks": ci_result['checks'],
                        "pending_checks": len(ci_result['pending_checks']),
                        "unavailable_sources": ci_result.get('source_errors', {}),
                        "sonar_status": sonar_result.get('status')}
            if 'failed_checks' in ci_result:
                progress['failed_checks'] = len(ci_result['failed_checks'])
            update = on_progress(progress)
            if asyncio.iscoroutine(update):
                await update
        stable = clock() - last_change >= settings.ci_stabilization_seconds
        ci_finished = ci_result['status'] in ('PASSED', 'FAILED') and stable
        if ci_finished and (ci_result['status'] == 'FAILED' or not sonar_state.get('required') or sonar_result.get('passed') is not None):
            break
        if clock() - started >= settings.ci_timeout_seconds:
            if ci_result['status'] == 'PENDING' or not stable:
                ci_result = {**ci_result, 'passed': False, 'status': 'TIMED_OUT',
                             'message': 'No settled verified GitHub CI results for the pushed SHA within the timeout'}
            if sonar_state.get('required') and sonar_result.get('passed') is None:
                sonar_result = {'status': 'NO_ANALYSIS_FOR_COMMIT', 'passed': False, 'revision': sha,
                                'message': 'No matching SonarQube analysis for the pushed SHA before timeout'}
            break
        await sleeper(max(1, settings.ci_poll_interval_seconds))
    success = bool(ci_result['passed']) and (not sonar_state.get('required') or bool(sonar_result.get('passed')))
    # An inconclusive or inaccessible signal is NOT a code-quality failure.
    genuine_failure = ci_result['status'] == 'FAILED' or (sonar_state.get('required') and
                       sonar_result.get('passed') is False and sonar_result.get('status') not in ('NO_ANALYSIS_FOR_COMMIT',))
    return {"ci": ci_result, "sonar": sonar_result, "passed": success,
            "remediable": genuine_failure, "status": "PASSED" if success else "FAILED" if genuine_failure else "UNVERIFIED",
            "commit_sha": sha}
