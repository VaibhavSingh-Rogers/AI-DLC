# AI-DLC Interactive Review + Hybrid CI: Upgrade guide

## Keep existing credentials

You can **copy your entire existing `ai-dlc/.env` into this new ZIP's `ai-dlc/` directory**. No new mandatory environment variables were introduced. Do not send the `.env` to a colleague or paste it into chat. Copy it locally.

Recommended existing entries (values already present in the old configuration):

```env
MOCK_MODE=false
GITHUB_ORGANIZATION=RogersCommunications
SONAR_PROJECT_KEY=
CI_REQUIRED_CHECKS=
CI_TIMEOUT_SECONDS=1800
CI_POLL_INTERVAL_SECONDS=10
CI_STABILIZATION_SECONDS=20
SONAR_REQUIRED=true
COPILOT_MODEL=auto
COPILOT_GITHUB_TOKEN=
```

Keep the existing Jira, `GITHUB_TOKEN`, `SONAR_TOKEN`, and `API_TOKEN` exactly as configured. For a classic GitHub PAT, `repo` scope can access the Checks API when allowed by organization policy. For a fine-grained PAT that cannot access Checks, the monitor also reads Actions and commit statuses; it cannot invent a passing check when none is available.

## Clean install (Windows)

1. Stop your old backend and frontend with **Ctrl+C**.
2. Extract this ZIP to a **different** directory.
3. Copy only `.env` from the old `ai-dlc` folder into the new `ai-dlc` folder. **Do not copy** `data/` or `workspaces/` from your existing run. Keep the old folder intact for audit and recovery.
4. `cd` to the new `ai-dlc` folder. In a permitted PowerShell session run `./start-backend.ps1`. Open a second terminal and run `./start-frontend.ps1`.
5. Visit `http://127.0.0.1:4200`, connect using the **same** API token.
6. Use a disposable or approved test repository. Check local diffs before any push. **Do not replay a story that has already been pushed to GitHub.**

The application uses Copilot CLI login if `COPILOT_GITHUB_TOKEN` is blank. The GitHub PAT handles repository access; it is not the Copilot model credential. Git and the repository's Java/Maven/Gradle/Node/Python build tooling still need to be installed for the appropriate stack.

## Fixes

* CI: checks, Actions and commit statuses are queried separately for the **pushed commit SHA**. A 403/404 on one optional CI source is displayed as unavailable instead of stopping the entire run. The remaining sources must still provide positive successful evidence, with no observable failures/pending signals and the configured required check names. Empty results never pass. SonarQube must report the **exact same commit** when `SONAR_REQUIRED=true`.
* Diff: `base_sha` survives graph state transitions. Changed tracked (including committed) and untracked files are shown relative to the original base commit. Missing base commit returns `reviewable=false`, so no approval is possible from an empty diff.
* Copilot: a per-run, per-stage **resumable** SDK session (architecture and implementation) allows read-only chat **at human approval checkpoints**. This is not a live chat injected mid-shell-command. While Copilot edits files, chat is locked. Messages appear in the new UI and are stored with run history. **Request revision** asks the same workflow to revise the architecture or implementation and rerun tests and code approval. Revisions are capped at 5 per run.
* PR remains optional, choosing any existing destination branch such as `release/12345` or finishing with a branch-only summary. No automatic merge or changes to the remote default branch.

## Known boundaries

* Inaccessible CI APIs are not equivalent to successful checks. For Jenkins or other external CI, the CI process must publish GitHub commit statuses or Actions results for the current SHA. Otherwise the monitor will time out rather than invent success.
* SonarQube must expose branch analysis for the new SHA. If your CI only scans on PRs, the pre-PR Sonar gate cannot pass under the current sequence.
* The entire interactive SDK flow still requires a live trial with your approved organization's GitHub Copilot subscription and network; the package is **not** certified against Rogers infrastructure.
* Multiple workers and shared deployments need centralized authentication, lease locking and execution isolation. The current build is for a single local developer worker.
* A failed run from the previous ZIP cannot be blindly resumed with this graph. Keep the old workspace/DB for recovery; inspect its pushed commit directly on GitHub before starting any replacement run.
