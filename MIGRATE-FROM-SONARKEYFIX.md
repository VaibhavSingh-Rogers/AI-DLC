# Upgrade from AI-DLC-Rebuilt-Workflow-SonarKeyFix.zip

Use the new **AI-DLC-Hybrid-CI-Optional-PR.zip** folder as a separate copy; do not paste just one Python function over the old project. The workflow graph and Angular approval payload have changed together.

1. Stop both backend and frontend terminal processes (Ctrl+C). Do not interrupt an active approved Git push. Inspect any previously active run in GitHub before restarting.
2. Extract the new ZIP to a **new folder**. Copy only your *existing local `.env` file* into the new `ai-dlc` folder. Avoid sharing, committing or uploading it; it contains secrets. Do **not** copy `data/runs.sqlite3`, `data/checkpoints.sqlite3`, or `workspaces/` from the old version: old LangGraph checkpoint nodes are not compatible with the new graph. Keep your old folder as a record of previous runs.
3. Configure/keep these lines in `.env`:

   ```env
   MOCK_MODE=false
   GITHUB_ORGANIZATION=RogersCommunications
   REPOSITORY_REGISTRY_REQUIRED=false
   SONAR_URL=https://sonarqube.rogers.com
   SONAR_PROJECT_KEY=
   SONAR_REQUIRED=true
   CI_REQUIRED_CHECKS=
   CI_TIMEOUT_SECONDS=1800
   CI_POLL_INTERVAL_SECONDS=10
   CI_STABILIZATION_SECONDS=20
   CODEQL_REQUIRED=false
   COPILOT_MODEL=auto
   COPILOT_GITHUB_TOKEN=
   ```

   Keep all your existing `GITHUB_TOKEN`, `JIRA_*`, `SONAR_TOKEN`, and `API_TOKEN` values unchanged. Do not paste actual tokens in support chats.
4. Your fine-grained GitHub token also needs **Checks: Read, Actions: Read, Commit statuses: Read**, alongside your existing **Contents: Read and write** and **Pull requests: Read and write**. Organization approval/SSO may be required for new permissions. Do not generate a broader classic PAT just to bypass policy.
5. No local `sonar-scanner` or `sonar-scanner.bat` is required. Existing CI jobs must run Sonar analysis on a **feature-branch push**, not *only* on `pull_request` events. If SonarQube lacks analysis for the pushed SHA, the workflow fails visibly instead of claiming success. The current workflow does not create a PR early to trigger PR-only CI.
6. In the new `ai-dlc` folder, run `start-backend.ps1` and `start-frontend.ps1` in separate PowerShell terminals. `http://127.0.0.1:8000/health` should show your configured `mock_mode`; `http://127.0.0.1:8000/api/readiness` (authenticated) reports `quality_mode=existing_ci_and_sonarqube_api` and `local_sonar_scanner_required=false`.
7. Pilot with a disposable org repository and an existing push-based workflow. Approve the architecture, review the exact code diff, push the feature branch, then **finish without PR** first. For the next pilot select **Create PR**, choose an existing `release/...` branch, and verify the PR's *base* is that branch. **No merges or deployments are attempted**.

**What "Skip PR" means:** It completes after approved feature-branch push and green quality verification. It does **not** push or merge into `main` or `release/...`. The final summary records the remote feature branch, commit SHA, files, tests, CI and SonarQube statuses. You can separately open a PR later through GitHub.

**Check names:** Optionally enter exact comma-separated GitHub check/context names in `CI_REQUIRED_CHECKS` (e.g. `unit-tests,SonarQube`) to require those by name. With this setting blank, the watcher waits for all visible checks and requires at least one positive CI result; it cannot guarantee checks that do not publish any GitHub status. The terminal CI stabilization window is a safety buffer, not proof that no late-running jobs will appear.
