import uuid
import asyncio
import hmac
import httpx
import logging
import os
from contextlib import asynccontextmanager
from fastapi import FastAPI, HTTPException, Depends, Request
from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse
from langgraph.types import Command
from app.config import settings
from app.models import WorkflowRequest, Approval
from app.store import store
from app.clients.jira import JiraClient, JiraError
from app.clients.github import GitHubClient
from app.clients.sonar import SonarClient
from app.copilot_service import CopilotService
from app.graph import build_graph
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from app.integrations.github_client import GitHubError
from app.execution import run_command
from pathlib import Path
import asyncio
from datetime import datetime, timezone
from app.repositories import QualityConfig, RepositoryConfig, Target, select_target, resolve_workspace, repository_registry
from app.stacks import stacks
from app.quality_monitor import resolve_sonar, inspect_quality
from app.jira_tickets import repository_candidates

tasks = set()
run_tasks = {}
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app):
    global graph
    db_path = Path(settings.workflow_db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    async with AsyncSqliteSaver.from_conn_string(str(db_path)) as checkpointer:
        await checkpointer.setup()
        graph = build_graph((jira, github, sonar, copilot, settings), checkpointer=checkpointer)
        # Mark orphaned active runs accurately; only paused human reviews can resume.
        for old_id, old_item in await store.list_runs():
            if old_item.get("phase") == "running":
                old_state = {**old_item.get("state", {}), "status": "failed",
                             "errors": [*old_item.get("state", {}).get("errors", []),
                                        "Worker restarted during an active step; inspect any existing PR"]}
                await store.update(old_id, phase="failed", state=old_state, pending_approval=None)
                await store.add_event(old_id, {"time": datetime.now(timezone.utc).isoformat(),
                                               "event": "failed", "error": "Worker restarted during active operation"})
        yield
        for task in list(tasks):
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)


async def authorize(request: Request):
    if request.url.path == "/health":
        return
    if not settings.mock_mode and not settings.api_token:
        raise HTTPException(503, "Set API_TOKEN before enabling real-mode API access")
    if settings.api_token and not hmac.compare_digest(request.headers.get("Authorization", ""), f"Bearer {settings.api_token}"):
        raise HTTPException(401, "Valid API bearer token required")


app = FastAPI(title="AI-DLC Orchestrator", version="0.3.0", lifespan=lifespan, dependencies=[Depends(authorize)])

jira = JiraClient(
    settings.jira_base_url, settings.jira_email, settings.jira_api_token, settings.mock_mode,
    auth_type=settings.jira_auth_type, api_version=settings.jira_api_version
)
github = GitHubClient(settings.github_token, settings.github_api_url, settings.mock_mode,
                      settings.github_organization, settings.github_app_id,
                      settings.github_installation_id, settings.github_private_key_path)
sonar = SonarClient(settings.sonar_url, settings.sonar_token, settings.mock_mode)
copilot = CopilotService(settings.copilot_model, settings.mock_mode, settings.agent_timeout_seconds,
                         settings.copilot_github_token, usage_recorder=store.add_usage,
                         quota_token=settings.github_token)
graph = None  # Initialized inside lifespan with persistent checkpointing.

@app.exception_handler(JiraError)
async def jira_error_handler(request, exc):
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


@app.exception_handler(GitHubError)
async def github_error_handler(request, exc):
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


@app.exception_handler(ValueError)
async def configuration_error_handler(request, exc):
    return JSONResponse(status_code=422, content={"detail": "Invalid repository configuration, target, or stack: " + str(exc)})


def response_for(run_id, item):
    return {"run_id": run_id, "phase": item["phase"], "state": item["state"],
            "pending_approval": item.get("pending_approval"), "agent_busy": copilot.busy(run_id),
            "usage": item.get("usage")}


async def execute(run_id, payload):
    item = await store.get(run_id)
    config = item["config"]
    state = item["state"]
    try:
        await store.add_event(run_id, {"time": datetime.now(timezone.utc).isoformat(), "event": "workflow_started"})
        async for mode, update in graph.astream(payload, config, stream_mode=["custom", "values"]):
            if mode == "custom":
                await store.add_event(run_id, {"time": datetime.now(timezone.utc).isoformat(), **update})
                continue
            if "__interrupt__" not in update:
                state = dict(update)
                await store.update(run_id, state=state, config=config, phase="running", pending_approval=None)
        snapshot = await graph.aget_state(config)
        state = dict(snapshot.values)
        interrupts = [interrupt for task in snapshot.tasks for interrupt in task.interrupts]
        pending = interrupts[0].value if interrupts else None
        phase = ("awaiting_approval" if pending else
                 "failed" if state.get("status") == "failed" else
                 "rejected" if state.get("status") == "rejected" else "completed")
        await store.update(run_id, state=state, config=config, phase=phase, pending_approval=pending)
        await store.add_event(run_id, {"time": datetime.now(timezone.utc).isoformat(), "event": phase,
                          "approval_type": pending.get("type") if pending else None})
    except Exception as error:
        message = (str(error) if isinstance(error, (GitHubError, JiraError, ValueError)) else
                   f"{type(error).__name__}: execution failed; check runtime authentication, build tools and CI configuration")
        logger.error("Workflow %s failed (%s)", run_id, type(error).__name__)
        state = {**state, "status": "failed", "errors": state.get("errors", []) + [message]}
        await store.update(run_id, state=state, config=config, phase="failed", pending_approval=None)
        await store.add_event(run_id, {"time": datetime.now(timezone.utc).isoformat(), "event": "failed", "error": message})


def launch(run_id, payload):
    task = asyncio.create_task(execute(run_id, payload))
    tasks.add(task)
    run_tasks[run_id] = task
    def finished(done):
        tasks.discard(done)
        if run_tasks.get(run_id) is done:
            run_tasks.pop(run_id, None)
    task.add_done_callback(finished)

@app.get("/health")
async def health():
    return {"status": "ok", "mock_mode": settings.mock_mode}

@app.get("/api/jira/issues/{issue_key}")
async def get_jira_issue(issue_key: str):
    return await jira.get_story(issue_key)


@app.get("/api/jira/my-issues")
async def get_my_jira_issues(page_size: int = 50, start_at: int = 0, cursor: str | None = None):
    return await jira.assigned_issues(settings.github_organization, page_size, start_at, cursor)


@app.get("/api/stacks")
async def list_stacks():
    return {"stacks": [{"name": profile.name, "display_name": profile.display_name,
                        "codeql_language": profile.codeql_language, "commands": profile.commands}
                       for profile in stacks.profiles.values()]}


@app.get("/api/readiness")
async def readiness():
    import shutil
    return {"mode": "MOCK" if settings.mock_mode else "REAL",
            "github_configured": bool(settings.github_token or settings.github_app_id),
            "jira_configured": bool(settings.jira_api_token and settings.jira_base_url),
            "sonar_configured": bool(settings.sonar_url and settings.sonar_token),
            "quality_mode": "existing_ci_and_sonarqube_api",
            "local_sonar_scanner_required": False,
            "sonar_required": settings.sonar_required,
            "sonar_mode_default": "auto",
            "ci_required_checks": [item.strip() for item in settings.ci_required_checks.split(",") if item.strip()],
            "copilot_auth": "explicit token" if settings.copilot_github_token else "Copilot CLI login required",
            "codeql_required": settings.codeql_required}

@app.get("/api/copilot/models")
async def copilot_models():
    try:
        return {"models": await copilot.list_models()}
    except Exception as error:
        logger.warning("Copilot model discovery failed: %s", type(error).__name__)
        return {"models": [{"id": "auto", "name": "Auto (organization default)"}],
                "warning": "Unable to enumerate Copilot models; use auto until CLI access is restored"}


@app.get("/api/copilot/usage")
async def copilot_usage():
    totals = {"runs": 0, "calls": 0, "input_tokens": 0, "output_tokens": 0,
              "premium_requests": 0.0, "ai_credits": 0.0}
    for _, item in await store.list_runs():
        run_totals = (item.get("usage") or {}).get("totals")
        if not run_totals:
            continue
        totals["runs"] += 1
        for key in ("calls", "input_tokens", "output_tokens", "premium_requests", "ai_credits"):
            totals[key] += run_totals.get(key, 0)
    result = {"workflow_totals": totals, "quota": None}
    try:
        result["quota"] = await copilot.get_quota()
    except Exception as error:
        logger.warning("Copilot quota lookup failed: %s", type(error).__name__)
        result["warning"] = "Unable to read Copilot account quota; check Copilot CLI login"
    return result


@app.get("/api/repositories")
async def list_repositories():
    repositories = await github.list_repositories()
    for repository in repositories:
        config = configured_repository(repository["full_name"])
        repository.update({"ai_dlc_approved": config.enabled,
                           "workflow_ready": config.workflow_ready,
                           "setup_blockers": config.setup_blockers})
    return {"organization": settings.github_organization, "repositories": repositories}


def configured_repository(repository):
    config = repository_registry.get(repository)
    if settings.repository_registry_required:
        return config
    quality = config.quality or QualityConfig(
        sonar_project_key=settings.sonar_project_key or repository.rsplit("/", 1)[-1].lower(),
        sonar_workflow=settings.sonar_workflow_file,
        codeql_workflow=settings.codeql_workflow_file,
    )
    return config.model_copy(update={"enabled": True, "quality": quality, "setup_blockers": []})


async def repository_configuration(repo):
    metadata = await github.repository(repo)
    if settings.mock_mode:
        config = repository_registry.get(metadata["full_name"])
        if not repository_registry.is_approved(metadata["full_name"]):
            profile = "angular" if repo.lower().endswith("ui") else "springboot"
            config = RepositoryConfig(enabled=True, targets=[Target(name="default", stack=profile)])
        config = config.model_copy(update={
            "quality": QualityConfig(sonar_project_key="mock", sonar_workflow="sonar.yml", codeql_workflow="codeql.yml"),
            "setup_blockers": [],
        })
    else:
        config = configured_repository(metadata["full_name"])
    return metadata, config


@app.get("/api/repositories/{owner}/{name}/targets")
async def repository_targets(owner: str, name: str):
    metadata, config = await repository_configuration(f"{owner}/{name}")
    return {"repository": metadata["full_name"], "default_branch": metadata["default_branch"],
            "approved": config.enabled, "workflow_ready": config.workflow_ready, **config.model_dump()}


@app.get("/api/repositories/{owner}/{name}/branches")
async def list_repository_branches(owner: str, name: str):
    repo = f"{owner}/{name}"
    metadata = await github.repository(repo)
    branches = await github.list_branches(metadata["full_name"])
    return {"repository": metadata["full_name"], "default_branch": metadata["default_branch"],
            "branches": branches}


@app.get("/api/repositories/{owner}/{name}/branch-check")
async def check_repository_branch(owner: str, name: str, branch: str, base_branch: str):
    return await github.available_branch_name(f"{owner}/{name}", branch, base_branch)


@app.get("/api/workflows")
async def list_workflows(limit: int = 40):
    items = await store.list_runs()
    items = sorted(items, key=lambda pair: (pair[1].get("events") or [{}])[-1].get("time", ""), reverse=True)
    return {"runs": [{"run_id": run_id, "phase": item.get("phase"),
                      "jira_key": item.get("state", {}).get("jira_key"),
                      "repository": item.get("state", {}).get("repository"),
                      "branch": item.get("state", {}).get("branch"),
                      "usage": (item.get("usage") or {}).get("totals")}
                     for run_id, item in items[:max(1, min(limit, 100))]]}

@app.post("/api/workflows", status_code=202)
async def create_workflow(req: WorkflowRequest):
    story = await jira.get_story(req.jira_key)
    metadata, repo = await repository_configuration(req.repository)
    if settings.repository_registry_required and not repo.enabled:
        raise HTTPException(403, "Central repository policy denies this repository")
    # Per-repository Sonar detection. No project means an explicitly visible skip,
    # not an analysis accidentally associated with another repo.
    resolved_project_key = (repo.quality.sonar_project_key if repo.quality else
                            settings.sonar_project_key or metadata['full_name'].rsplit('/', 1)[-1].lower())
    sonar_detection = await resolve_sonar(
        sonar, settings, resolved_project_key, req.sonar_mode)
    if req.model != "auto":
        models = await copilot.list_models()
        if req.model not in {item["id"] for item in models}:
            raise HTTPException(422, "The selected Copilot model is not available to your signed-in account")
    target = select_target(repo, req.target, req.stack)
    repository = metadata["full_name"]
    run_id = str(uuid.uuid4())
    requested_branch = req.branch_name or f"feature/{req.jira_key}"
    github.validate_working_branch(requested_branch)
    base_branch = req.base_branch or metadata["default_branch"]
    github.validate_branch_name(base_branch)
    if settings.mock_mode:
        branch_selection = await github.available_branch_name(repository, requested_branch, base_branch)
        branch = branch_selection["branch_name"]
        workspace = repository_workspace = settings.workspace_root
        base_sha = None
        profile = stacks.get(req.stack or target.stack or "springboot")
    else:
        repository_workspace, branch, branch_selection = await github.prepare_workspace(
            repository, settings.workspace_root, run_id, requested_branch, base_branch,
        )
        base_sha = await github.local_sha(repository_workspace)
        workspace = resolve_workspace(repository_workspace, target)
        profile = stacks.get(req.stack or target.stack) if req.stack or target.stack else stacks.detect(workspace)
        # Build-tool validation occurs at test stage so unfamiliar repositories can still be architected.
    initial = {
        "run_id": run_id,
        "status": "created",
        "jira_key": req.jira_key,
        "repository": repository,
        "story": req.story or "",
        "requirements": story,
        "workspace": workspace,
        "repository_workspace": repository_workspace,
        "stack": profile.name,
        "target": target.name,
        "branch": branch,
        "base_sha": base_sha,
        "copilot_model": req.model,
        "sonar_detection": sonar_detection,
        "allowed_paths": req.allowed_paths,
        "max_changed_files": req.max_changed_files,
        "review_feedback": "",
        "human_revisions": 0,
        "repo_config": {"default_branch": base_branch, "quality": repo.quality.model_dump() if repo.quality else
                        {"sonar_project_key": resolved_project_key}},
        "remediation_attempts": 0,
        "agent_outputs": [],
        "errors": []
    }
    config = {"configurable": {"thread_id": run_id}, "recursion_limit": 100}
    item = {"base_sha": base_sha, "state": initial, "config": config, "phase": "running", "pending_approval": None, "events": []}
    await store.put(run_id, item)
    await store.add_event(run_id, {
        "time": datetime.now(timezone.utc).isoformat(),
        "stage": "branch",
        "event": "completed",
        "status": "local_branch_prepared",
        "requested_branch": requested_branch,
        "branch": branch,
        "base_branch": base_branch,
        "collision_count": branch_selection["collision_count"],
    })
    launch(run_id, initial)
    return response_for(run_id, item)

@app.get("/api/workflows/{run_id}")
async def get_workflow(run_id: str):
    item = await store.get(run_id)
    if not item:
        raise HTTPException(404, "run not found")
    return response_for(run_id, item)


@app.post("/api/workflows/{run_id}/cancel")
async def cancel_workflow(run_id: str):
    item = await store.get(run_id)
    if not item:
        raise HTTPException(404, "run not found")
    if item["phase"] not in {"running", "awaiting_approval"}:
        raise HTTPException(409, "Only an active workflow can be cancelled")
    task = run_tasks.get(run_id)
    if task:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    await store.update(run_id, phase="cancelled", pending_approval=None,
                       state={**item["state"], "status": "cancelled"})
    await store.add_event(run_id, {"time": datetime.now(timezone.utc).isoformat(), "event": "cancelled"})
    return response_for(run_id, await store.get(run_id))

async def recheck_existing_quality(run_id: str):
    """Reverify an already-pushed run. Does not execute Copilot or Git push."""
    item = await store.get(run_id)
    state = item["state"]
    try:
        if not state.get("sonar_detection"):
            state["sonar_detection"] = await resolve_sonar(
                sonar, settings, state["repo_config"]["quality"]["sonar_project_key"], "auto")
        async def notify(event):
            await store.add_event(run_id, {"time": datetime.now(timezone.utc).isoformat(), **event})
        result = await inspect_quality(github, sonar, settings, state, on_progress=notify)
        state.update(ci_result=result["ci"], sonar_result=result["sonar"], quality_result=result)
        if not result["passed"]:
            state["status"] = "failed"
            state["errors"] = [*state.get("errors", []),
                               f"Recheck: CI={result['ci']['status']}, Sonar={result['sonar'].get('status')}; no code changed"]
            await store.update(run_id, state=state, phase="failed")
            return
        # Build a factual changed-file summary from GitHub, not from an unavailable old workspace.
        from urllib.parse import quote
        base_sha = state.get("base_sha")
        if not base_sha:
            raise ValueError("Original base SHA not recorded; recheck passed, but change summary cannot be verified")
        comparison = await github._request("GET", f"/repos/{state['repository']}/compare/{quote(base_sha, safe='')}...{quote(state['commit_sha'], safe='')}",
                                           params={"per_page": 100}) if not settings.mock_mode else {"files": [{"filename": "example.java"}], "commits": []}
        if comparison.get("total_commits", 0) > 100 or len(comparison.get("files", [])) >= 300:
            raise ValueError("GitHub diff too large for verified recovery summary; review manually")
        report = {"jira_key": state["jira_key"], "repository": state["repository"],
                  "feature_branch": state["branch"], "commit_sha": state["commit_sha"],
                  "changed_files": [f["filename"] for f in comparison.get("files", [])],
                  "commit_messages": [c.get("commit", {}).get("message", "").splitlines()[0] for c in comparison.get("commits", [])],
                  "local_tests": state.get("test_result", {}), "ci": result["ci"],
                  "sonarqube": result["sonar"], "remediation_attempts": state.get("remediation_attempts", 0)}
        state.update(status="ready_for_final_decision", change_summary=report, recovery_final=True)
        pending = {"type": "completion_decision", "message":
            "CI and SonarQube reverified for existing pushed commit. Choose optional PR or finish without PR. No code regenerated or pushed.",
            "repository": state["repository"], "feature_branch": state["branch"],
            "commit_sha": state["commit_sha"], "change_summary": report}
        await store.update(run_id, state=state, phase="awaiting_approval", pending_approval=pending)
        await notify({"stage": "quality", "event": "completed", "activity": "Reverified existing pushed SHA, no code changes"})
    except Exception as error:
        message = f"CI-only recheck failed ({type(error).__name__}): {str(error)[:300]}"
        state["errors"] = [*state.get("errors", []), message]
        state["status"] = "failed"
        await store.update(run_id, state=state, phase="failed", pending_approval=None)
        await store.add_event(run_id, {"time": datetime.now(timezone.utc).isoformat(), "stage": "quality", "event": "failed", "activity": message})


@app.post("/api/workflows/{run_id}/recheck-quality", status_code=202)
async def recheck_quality_only(run_id: str):
    item = await store.get(run_id)
    if not item: raise HTTPException(404, "run not found")
    state = item.get("state", {})
    if item["phase"] != "failed" or not state.get("commit_sha") or not state.get("base_sha"):
        raise HTTPException(409, "Only failed runs with recorded base and pushed commit SHA can be rechecked")
    if state.get("test_result", {}).get("status") != "PASSED":
        raise HTTPException(409, "Cannot recheck a run without verified successful local tests")
    if not state.get("repository") or not state.get("branch"):
        raise HTTPException(409, "Missing repository/branch proof")
    if await github.branch_sha(state["repository"], state["branch"]) != state["commit_sha"]:
        raise HTTPException(409, "The remote branch SHA changed; do not recheck as if it were the approved commit")
    await store.update(run_id, phase="running", pending_approval=None,
                       state={**state, "status": "rechecking_existing_commit"})
    launch_task = asyncio.create_task(recheck_existing_quality(run_id))
    tasks.add(launch_task)
    run_tasks[run_id] = launch_task
    launch_task.add_done_callback(lambda task: (tasks.discard(task), run_tasks.pop(run_id, None)))
    return response_for(run_id, await store.get(run_id))


async def finish_recovered_run(run_id, item, approval):
    """Completes an imported/recovered run without resuming the old LangGraph graph."""
    state = item["state"]
    if not approval.approved:
        state["status"] = "rejected"
        await store.update(run_id, state=state, phase="rejected", pending_approval=None)
        return
    if await github.branch_sha(state["repository"], state["branch"]) != state["commit_sha"]:
        raise HTTPException(409, "Branch SHA changed after re-verification")
    if approval.action == 'skip_pr':
        pr = None
    else:
        target = approval.target_branch
        if not target or target == state["branch"]:
            raise HTTPException(422, "Select a distinct PR destination branch")
        github.validate_branch_name(target)
        await github.branch_sha(state["repository"], target)
        pr = await github.create_pr(state["repository"], f"[AI-DLC] {state['jira_key']}: {state.get('story', '')}",
                                   state["branch"], target,
                                   f"AI-DLC recovered quality verification. Pushed commit: {state['commit_sha']}. Human approved; no automatic merge.")
    state.update(status="completed_with_pr" if pr else "completed_without_pr",
                 pr_created=bool(pr), pr_url=pr.get("html_url") if pr else None,
                 completion_summary={**state["change_summary"], "pr_created": bool(pr),
                                     "pr_target_branch": approval.target_branch if pr else None,
                                     "pr_url": pr.get("html_url") if pr else None})
    await store.update(run_id, state=state, phase="completed", pending_approval=None)
    await store.add_event(run_id, {"time": datetime.now(timezone.utc).isoformat(), "event": "completed",
                                   "activity": "Recovered workflow finished without new code changes"})


@app.get("/api/workflows/{run_id}/events")
async def get_workflow_events(run_id: str, after: int = 0):
    item = await store.get(run_id)
    if not item:
        raise HTTPException(404, "run not found")
    return {"events": [event for event in item.get("events", []) if event["id"] > after]}


@app.get("/api/workflows/{run_id}/diff")
async def get_workflow_diff(run_id: str):
    item = await store.get(run_id)
    if not item:
        raise HTTPException(404, "run not found")
    state = item["state"]
    if settings.mock_mode:
        return {"base_sha": None, "files": [], "diff": "", "reviewable": True, "preview_truncated": False,
                "updated_at": datetime.now(timezone.utc).isoformat()}
    workspace = Path(state["repository_workspace"]).resolve()
    root = Path(settings.workspace_root).resolve()
    if not workspace.is_relative_to(root) or not (workspace / ".git").is_dir():
        if state.get("commit_sha"):
            # An imported failed run may refer to a checkout in the old installation.
            # This is not an approvable diff, but the CI recheck can use remote SHA proof.
            return {"base_sha": state.get("base_sha"),
                    "files": state.get("change_summary", {}).get("changed_files", []),
                    "diff": "Local checkout unavailable in this installation; inspect the exact GitHub commit before any PR.",
                    "reviewable": False, "preview_truncated": False,
                    "updated_at": datetime.now(timezone.utc).isoformat()}
        raise HTTPException(409, "Workflow workspace is unavailable")
    base_sha = state.get("base_sha") or item.get("base_sha")
    if not base_sha:
        return {"base_sha": None, "files": [], "diff": "", "reviewable": False, "preview_truncated": False,
                "updated_at": datetime.now(timezone.utc).isoformat()}
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("GITHUB_", "GH_TOKEN", "JIRA_", "SONAR_", "API_TOKEN", "GIT_CONFIG_"))}
    changed = await run_command(["git", "diff", "--name-only", base_sha, "--"], workspace, timeout=30, env=env,
                                output_limit=1000000)
    if not changed["passed"]:
        raise HTTPException(502, "Could not read workflow diff")
    tracked_names = changed["output"].splitlines()
    safe_paths = [name for name in tracked_names
                  if Path(name).name != ".env" and not (Path(name).name.startswith(".env.") and Path(name).name != ".env.example")
                  and Path(name).suffix.lower() not in {".pem", ".key", ".p12", ".pfx"}
                  and Path(name).name.lower() not in {".npmrc", ".pypirc", "credentials.json"}][:150]
    truncated = len(safe_paths) < len(tracked_names) or len(tracked_names) > 150
    result = await run_command(["git", "diff", "--no-ext-diff", "--no-color", "--unified=3", base_sha, "--", *safe_paths],
                               workspace, timeout=30, env=env, output_limit=400000) if safe_paths else {"passed": True, "output": ""}
    if not result["passed"]:
        raise HTTPException(502, "Could not read workflow diff")
    untracked = await run_command(["git", "ls-files", "--others", "--exclude-standard"], workspace, timeout=30, env=env,
                                  output_limit=1000000)
    if not untracked["passed"]:
        raise HTTPException(502, "Could not list untracked files")
    untracked_names = untracked["output"].splitlines()
    truncated = truncated or len(untracked_names) > 150 or len(result["output"]) >= 399900
    additions = []
    if untracked["passed"]:
        for name in untracked_names[:150]:
            path = (workspace / name).resolve()
            if not path.is_relative_to(workspace) or Path(name).name == ".env" or (Path(name).name.startswith(".env.") and Path(name).name != ".env.example") or Path(name).suffix.lower() in {".pem", ".key", ".p12", ".pfx"} or Path(name).name.lower() in {".npmrc", ".pypirc", "credentials.json"}:
                truncated = True
                continue
            if not path.is_file() or path.stat().st_size > 20000:
                truncated = True
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except (UnicodeError, OSError):
                truncated = True
                continue
            if "\x00" in content:
                truncated = True
                continue
            additions.append(f"diff --git a/{name} b/{name}\nnew file mode 100644\n--- /dev/null\n+++ b/{name}\n" +
                             "".join(f"+{line}\n" for line in content.splitlines()))
    diff = result["output"] + "\n".join(additions)
    if len(diff) > 400000:
        truncated = True
        diff = diff[:400000] + "\n[Preview truncated; review requires smaller changes]"
    if "Binary files " in diff and " differ" in diff:
        truncated = True
    files = sorted(set(line[6:] for line in diff.splitlines() if line.startswith("+++ b/")))
    return {"base_sha": base_sha, "files": files, "diff": diff,
            "preview_truncated": truncated, "reviewable": bool(files) and not truncated,
            "updated_at": datetime.now(timezone.utc).isoformat()}

class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


@app.get("/api/workflows/{run_id}/chat")
async def get_workflow_chat(run_id: str):
    item = await store.get(run_id)
    if not item: raise HTTPException(404, "run not found")
    return {"messages": item.get("chat", []), "interactive": item["phase"] in ("awaiting_approval", "failed", "completed", "rejected")}


@app.post("/api/workflows/{run_id}/steer", status_code=202)
async def steer_workflow(run_id: str, payload: ChatRequest):
    item = await store.get(run_id)
    if not item: raise HTTPException(404, "run not found")
    if item["phase"] != "running" or not copilot.busy(run_id):
        raise HTTPException(409, "No live Copilot turn; use checkpoint conversation instead")
    try:
        outcome = await copilot.steer(run_id, payload.message)
    except ValueError as error:
        raise HTTPException(409, str(error)) from None
    await store.add_chat(run_id, "user", "[Live steering] " + payload.message)
    await store.add_event(run_id, {"time": datetime.now(timezone.utc).isoformat(),
                                    "stage": "copilot", "event": "steered", "activity": "Human redirected active agent"})
    return outcome


@app.post("/api/workflows/{run_id}/chat")
async def send_workflow_chat(run_id: str, payload: ChatRequest):
    item = await store.get(run_id)
    if not item: raise HTTPException(404, "run not found")
    if item["phase"] not in ("awaiting_approval", "failed", "completed", "rejected"):
        raise HTTPException(409, "Copilot is working. Chat becomes available at the next review checkpoint.")
    if copilot.busy(run_id):
        raise HTTPException(409, "Copilot is handling another message. Retry after it completes.")
    state = item["state"]
    stage = "architecture" if (item.get("pending_approval") or {}).get("type") == "architecture_approval" else "implementation"
    target_path = Path(state["workspace"]).resolve()
    if not settings.mock_mode and not target_path.is_relative_to(Path(settings.workspace_root).resolve()):
        raise HTTPException(409, "Chat workspace is outside the approved working directory")
    # Conversation is READ-ONLY. To request edits, the user must choose
    # Request revision at an approval boundary, which re-runs tests and review.
    result = await copilot.run_agent(
        "interactive-reviewer",
        "Answer the engineer's question about the current Jira story and selected working repository. "
        "Do not edit files, commit, push, deploy, or run shell commands. "
        "For revisions, recommend a specific correction to submit via Request revision.\n"
        f"Jira: {state['jira_key']}\nQuestion: {payload.message}",
        state["workspace"], read_only=True, run_id=run_id, session_tag=stage,
    )
    # Only persist a turn if Copilot answered successfully.
    await store.add_chat(run_id, "user", payload.message)
    reply = await store.add_chat(run_id, "assistant", result["summary"])
    await store.add_event(run_id, {"time": reply["time"], "event": "copilot_chat", "activity": "Read-only Copilot review response"})
    return reply


@app.post("/api/workflows/{run_id}/approval", status_code=202)
async def approve_workflow(run_id: str, approval: Approval):
    item = await store.get(run_id)
    if not item:
        raise HTTPException(404, "run not found")
    expected = (item.get("pending_approval") or {}).get("type")
    if expected and approval.approval_type != expected:
        raise HTTPException(409, f"Expected approval_type={expected}")
    if approval.action == "revise":
        if expected not in ("architecture_approval", "code_approval"):
            raise HTTPException(409, "Revisions are only available at architecture or code review")
        if not approval.comment.strip():
            raise HTTPException(422, "Explain what Copilot must change before requesting a revision")
        if len(approval.comment) > 3000:
            raise HTTPException(422, "Revision instructions are limited to 3000 characters")
        if item["state"].get("human_revisions", 0) >= 5:
            raise HTTPException(409, "Revision limit reached; start a fresh reviewed run")
    if expected == "completion_decision" and approval.approved:
        if approval.action not in ("create_pr", "skip_pr"):
            raise HTTPException(422, "Choose 'create_pr' or 'skip_pr' to finish")
        if approval.action == "create_pr":
            if not approval.target_branch:
                raise HTTPException(422, "Select an existing target branch for the PR")
            github.validate_branch_name(approval.target_branch)
            if approval.target_branch == item["state"].get("branch"):
                raise HTTPException(422, "Feature branch and target branch must differ")
    if expected == "code_approval" and approval.approved and approval.action != "revise":
        if approval.change_digest != (item.get("pending_approval") or {}).get("change_digest"):
            raise HTTPException(409, "Review digest mismatch; reload the diff before approving")
        preview = await get_workflow_diff(run_id)
        if not preview["reviewable"]:
            raise HTTPException(409, "Diff is empty, binary, secret-bearing or truncated; inspect locally and split the change before approving")
    if not expected:
        raise HTTPException(409, "Workflow is not awaiting an approval")
    if copilot.busy(run_id):
        raise HTTPException(409, "Copilot is answering a question; retry your approval after the reply")
    if item["state"].get("recovery_final") and expected == "completion_decision":
        if not await store.claim_approval(run_id, expected):
            raise HTTPException(409, "Approval no longer pending")
        try:
            await finish_recovered_run(run_id, item, approval)
        except Exception:
            # Preserve retryable final choice if a PR permission/network error occurs.
            await store.update(run_id, phase="awaiting_approval", pending_approval=item["pending_approval"])
            raise
        return response_for(run_id, await store.get(run_id))
    if not await store.claim_approval(run_id, expected):
        raise HTTPException(409, "Workflow is not awaiting approval; poll its phase first")
    launch(run_id, Command(resume=approval.model_dump()))
    return response_for(run_id, await store.get(run_id))
