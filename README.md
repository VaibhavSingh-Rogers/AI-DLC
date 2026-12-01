## Interactive review and hybrid CI update

**Start here:** [MIGRATE-TO-INTERACTIVE.md](MIGRATE-TO-INTERACTIVE.md). Existing `.env` credentials can be copied unchanged. The new UI adds read-only Copilot chat at approval checkpoints and Request revision; the backend handles inaccessible Checks APIs without declaring them successful. No local SonarScanner is required.

# AI-DLC • Human-gated engineering workflow

This repository contains an Angular 20 UI and FastAPI/LangGraph worker for drafting and implementing Jira stories in **any GitHub repository visible to the configured identity under `RogersCommunications`**. No new workflow file, config commit, or other change to the destination's default branch is required by this orchestrator.

> **Scope:** This is a working integration implementation with offline unit coverage, **not a validated enterprise deployment**. Live GitHub/Jira/Copilot/Sonar connections, tool versions, repository-specific builds, VPN connectivity, and permissions must be verified in your environment. Do not point it at production repositories until a sandbox pilot succeeds. The mock simulator does not edit code.

## Workflow — Hybrid CI, optional final PR

```
Jira story -> select an accessible Rogers repo and any existing base branch
  -> local clone + local feature branch (NO remote write; working branch must start
     feature/, fix/, bugfix/, task/, ai-dlc/ or hotfix/)
  -> Copilot architecture -> HUMAN APPROVAL #1
  -> Copilot development and actual local tests
  -> show full diff and fingerprint -> HUMAN APPROVAL #2 (before EVERY push)
  -> publish ONLY the selected feature branch commit
  -> watch existing GitHub Checks API + commit statuses + Actions (exact SHA)
  -> poll existing SonarQube project for analysis / gate of SAME SHA
  -> if quality fails, remediate locally; re-test and REQUIRE A NEW APPROVAL before pushing
  -> save factual change summary -> HUMAN DECISION #3:
       A) SKIP PR: finish, leave feature branch pushed, show final summary;
       B) CREATE PR: explicitly select destination branch (e.g. release/12345),
          open PR and show final summary, leave merge/deployment to normal reviewers.
```

**Never automatically merge, deploy or push to `main`, `master`, or a `release/*` target branch.** The target branch is only the PR *base*. The feature branch is pushed after pre-push approval. The app never modifies the target repo's default-branch workflows/config. A PR is **optional**, not part of code publication.

**Important:** CI and Sonar must already run when the feature branch is pushed. For repositories where analysis is triggered **only by a pull-request event**, choose an organization-approved strategy to add a push trigger through its normal repository governance, or use a different runner. This tool does not create a PR to trigger CI before the final decision, and it never marks missing analysis green.

## Prerequisites

- Python 3.11+ (test against your organization's supported version), Git, Node 20.19+ (Angular frontend).
- Node or Java Maven/Gradle/Python runtimes needed by the *target* repo.
- Existing GitHub CI already configured to run on the pushed feature branch. GitHub fine-grained token permissions: **Contents Read/Write**, **Pull requests Read/Write**, **Actions Read**, **Checks Read**, **Commit statuses Read**, Metadata Read. Organization SSO / PAT policies still apply.
- Reachable **SonarQube Data Center Server** with an existing project per repo, branch analysis for pushed feature branches, and permission to browse the project and read its quality gate. **No local SonarScanner installation is needed.** Sonar scans occur on your organization's own CI runners.
- For custom CI context names, set `CI_REQUIRED_CHECKS=build,quality` to make missing checks block completion; names must match an actual GitHub Actions/check/status name. Blank still requires at least one successful CI signal and every observed signal to complete cleanly.
- GitHub Copilot SDK runtime and a Copilot-enabled identity. This is **distinct from ordinary GitHub REST repository access**. Either sign in using the official Copilot CLI (`copilot login`) on the worker or set `COPILOT_GITHUB_TOKEN` to a supported Copilot-authorized token (consult organization Copilot policies). A classic PAT may work for repo APIs but **not** directly as a Copilot SDK OAuth identity. A GitHub App installation token is for repo operations, not automatically a Copilot user identity.
- Network/VPN connectivity to GitHub, Jira and SonarQube. Approvals and repo permissions determined by organization rules.

## Setup (per-developer trusted local worker)

1. Extract the ZIP and `cd` into the `ai-dlc` directory.
2. Copy `.env.example` to `.env`. Set `MOCK_MODE=false`, `GITHUB_TOKEN`, `JIRA_BASE_URL`, `JIRA_API_TOKEN`, `JIRA_EMAIL` (for Jira Cloud Basic auth), `SONAR_URL`, `SONAR_TOKEN`, and **a long random `API_TOKEN`** for the UI to authenticate to the worker. Set `GITHUB_ORGANIZATION=RogersCommunications`. No token is embedded in the frontend source. Sonar project keys default to the lowercase GitHub repository name (e.g. `RogersCommunications/Citsel-account-ms` becomes `citsel-account-ms`). Leave `SONAR_PROJECT_KEY` blank for per-repository mapping. Before any workflow starts, the backend verifies that the exact SonarQube project exists and is accessible; otherwise it fails before preparing a branch. If a particular project uses a different key, add a per-repository override to the orchestrator's own `config/repositories.json` (not the target repo). A global `SONAR_PROJECT_KEY` affects every repository and is not recommended for the multi-repository workflow.
3. Authenticate Copilot CLI (`copilot login`) or set `COPILOT_GITHUB_TOKEN` as described above. `COPILOT_MODEL=auto` uses your approved model selection; if a model is unavailable choose one enabled by your organization.
4. In a terminal, run `./start-backend.sh` on macOS/Linux or `./start-backend.ps1` in PowerShell. The API runs on `http://127.0.0.1:8000`.
5. In a second terminal, run `./start-frontend.sh` or `./start-frontend.ps1`. Open the URL printed by Angular (normally `http://localhost:4200`), enter the backend `API_TOKEN`, and connect.
6. Before working on real code, open `GET /api/readiness` with Bearer `API_TOKEN` to see which credentials/tooling are configured. Run the mock workflow once, then a dedicated disposable test repository. **Do not rely on a green mock run as evidence of real integration.**

On Windows, `start-backend.ps1` uses a venv and installs packages from `requirements.txt`; `start-frontend.ps1` runs `npm ci`. Corporate proxies and allowlists might be needed. For manual setup:

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
# separate shell:
cd frontend && npm ci && npm start
```

## Environment variable reference

| Setting | Purpose |
|---|---|
| `MOCK_MODE=false` | Mandatory for real actions; default is a **mock** |
| `GITHUB_TOKEN` | Repo discovery, feature pushes, optional PR; Contents/PRs write, Checks/Actions/Commit statuses read; authorize via org SSO as required |
| `GITHUB_APP_ID`, `GITHUB_INSTALLATION_ID`, `GITHUB_PRIVATE_KEY_PATH` | Optional alternative GitHub App installation credentials, scoped to installed repos |
| `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN` | Jira Cloud Basic auth; for some Jira Data Center setups use `JIRA_AUTH_TYPE=bearer` and `JIRA_API_VERSION=2` |
| `COPILOT_GITHUB_TOKEN` | Optional user Copilot-auth token; CLI login otherwise |
| `SONAR_URL`, `SONAR_TOKEN`, `SONAR_PROJECT_KEY` | Sonar Server, analysis key (optional global override) |
| `API_TOKEN` | UI -> API single-tenant bearer token; required in real mode |
| `GITHUB_ORGANIZATION` | Fixed organization boundary; defaults to `RogersCommunications` |
| `CI_REQUIRED_CHECKS` | Optional comma-separated exact names required in GitHub Checks/Actions/status contexts; missing checks block completion |
| `CI_TIMEOUT_SECONDS`, `CI_POLL_INTERVAL_SECONDS`, `CI_STABILIZATION_SECONDS` | How long to wait for CI/Sonar analysis, poll cadence, and terminal-status settling period |
| `SONAR_REQUIRED=true` | Require SonarQube analysis and gate for pushed commit. Missing analysis fails, not succeeds. |
| `CODEQL_REQUIRED=false` | Legacy convenience flag requiring a visible GitHub check named `CodeQL` when true; use `CI_REQUIRED_CHECKS` for more precise names. |
| `REPOSITORY_REGISTRY_REQUIRED` | Default false. If true, require explicit approved entries in central `config/repositories.json` |
| `WORKSPACE_ROOT` | Local isolated source checkouts, one per run |
| `RUN_DB_PATH`, `WORKFLOW_DB_PATH` | Persistent SQLite run/events and LangGraph interrupt state |

## Stack auto-detection and quality

The console renders Markdown in architecture proposals, Jira context, and Copilot conversations, including headings, lists, tables, links and fenced code blocks. Raw HTML is displayed as text and generated content retains Angular's HTML sanitization.

During local verification, command output is streamed to the console on its normal refresh cadence rather than withheld until completion. The live panel shows the active command, completed/total commands, and a percentage based on completed commands. While Copilot prepares tests, progress is indeterminate; build tools do not provide a universal percentage within an individual command. The panel keeps the latest 20,000 output characters and resets for each verification attempt; final per-command output remains available after completion. GitHub CI percentage represents finished **observed** checks (including failures), can change as new checks register, and is not a successful quality-gate indicator. Use each check's GitHub details link for remote runner logs.

Root-level stacks are auto-detected as Angular, Spring Boot, Node/TypeScript or Python. For monorepos needing a subdirectory, set a target in the **orchestrator's own** `config/repositories.json` (never the destination repo); optional when registry policy is off. Build commands adapt to package scripts where possible. The worker expects runnable existing test tools; missing scripts/build executables are failures, not fake success. Repositories with unfamiliar build systems can be added under `stacks/` without touching their default branches.

Sonar project lookups are read-only checks against SonarQube (`/api/components/show`). A missing/inaccessible project blocks workflow creation instead of creating a new Sonar project. Sonar checks are **read-only API checks** for existing CI-produced feature-branch analyses, strictly matched to the pushed SHA. The worker does not invoke `sonar-scanner` or dispatch workflows. GitHub CI uses check runs, commit statuses and Actions runs for exactly the pushed commit. Empty checks, missing required names, pending runs and timeouts cannot pass. SonarQube Community Build does not support branch analysis in the same way; a Sonar token alone cannot bypass product/edition or project rights. CodeQL findings can appear among CI check results. `CODEQL_REQUIRED=true` requires a check called `CodeQL` by name; set exact names via `CI_REQUIRED_CHECKS` for your organization. Not seeing a CodeQL check is not evidence of a clean security scan. No default-branch workflow is automatically installed.

## Persistence, review and security limits

- `data/runs.sqlite3`: durable workflow run events and review state; `data/checkpoints.sqlite3`: LangGraph approvals/checkpoints. Server restart retains paused approvals. A run **in progress** when the worker terminates is not automatically relaunched; inspect it and start a new run rather than resuming an uncertain mutation.
- Each code review has a SHA-256 fingerprint of tracked changes and untracked file contents. A stale approval fails if files changed. Agents cannot request orchestrator commits or pushes. The platform rejects known secrets such as `.env`, private keys and `.npmrc` at publication.
- API and UI use a shared bearer token. **This deployment is single-tenant, not safe as a shared multi-user service.** For enterprise hosting, add per-user SSO/OAuth, scoped tokens, role-based reviewer authorization, secure secret storage, immutable audit logs, workspace quotas, process supervision, network policy and *ephemeral sandboxed runners*. Never host arbitrary untrusted repository build scripts next to organization secrets; a build/agent can access host files despite environment redaction.
- Existing CI workflows and SonarQube MUST run on pushes for this approach; PR-only workflows cannot be verified prior to optional PR creation. The selection of a `release/*` PR base is completely separate from cloning a `main` base; GitHub may show additional differences when branches have diverged.
- GitHub branch protection and normal PR codeowner/reviewer rules remain the final authority. This tool does **not** override them and never merges by itself.
- The diff viewer has display limits and hides known secret file types. Inspect the actual PR before merging, especially for large/binary changes. A reviewer name entered in the UI is not cryptographic identity proof.

## Validation

```bash
python -m compileall -q app
pytest -q tests/test_hybrid_ci.py tests/test_rebuild_unit.py tests/test_sonar.py
# API integration tests (with required LangGraph/Copilot deps installed):
pytest -q tests/test_workflow_api.py
# additional mocked orchestration cases may require adaptation to new approval semantics
# Angular tests/build, when dependencies and Chrome are installed:
cd frontend && npm ci && npm run build && npm test
```

The portable unit tests cover empty/pending/failed CI, exact-SHA API checks, access-scoped repository discovery, clone-without-remote-write, durable approval claims, tracked/untracked diff hashes, Angular detection and Sonar exact-revision matching. Full integration tests must be executed with company systems using disposable repositories.

Useful official docs: [GitHub authenticated repository listing](https://docs.github.com/en/rest/repos/repos#list-repositories-for-the-authenticated-user), [Copilot SDK authentication](https://docs.github.com/en/copilot/how-tos/copilot-sdk/auth/authenticate), [Jira Cloud new JQL search](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issue-search/), [Sonar branch support](https://docs.sonarsource.com/sonarqube-server/2025.1/analyzing-source-code/branch-analysis/introduction).

## Guided Copilot + verified CI release

Read **UPGRADE-VERIFIED-CI-AND-GUIDED-COPILOT.md** for the new per-repository SonarQube mode, exact-SHA CI evidence monitoring, no-code recheck of already-pushed failed workflows, optional PR completion, per-run model dropdown, live Copilot steering, scope controls, and compatibility with the existing `.env`.
