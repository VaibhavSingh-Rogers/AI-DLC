# AI-DLC verified-CI + guided-Copilot upgrade

## Existing `.env` — **copy it unchanged**

Stop the previous backend and frontend first. Extract this ZIP to its own folder. Copy the existing `ai-dlc/.env` into the new `ai-dlc` directory. The GitHub, Jira, Copilot and Sonar tokens do not need replacing. DO NOT upload these tokens, `.env`, or the runtime SQLite databases to GitHub or into chat.

Start on Windows from two different PowerShell tabs as before:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\start-backend.ps1
```

and separately:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\start-frontend.ps1
```

Only use the PowerShell execution policy workaround if approved by your company's IT policy. Or run underlying commands per README. Open `http://localhost:4200` (HTTP, not HTTPS).

## Changes that address your actual diagnostic

The diagnostic for `CITSEL-device-ms` reported **HTTP 403 for GitHub Checks**, **one successful `spring-boot` GitHub Actions workflow run for the pushed SHA**, and **a matching SonarQube analysis whose quality gate was OK**. The new `app/quality_monitor.py` treats the restricted Checks endpoint as informational if accessible exact-SHA Actions and commit statuses provide adequate successful evidence. A 403 is *not* interpreted as a failed test. It waits for observed checks and Sonar results, then evaluates them independently. A true failed check remains a failure. A lack of any positive CI evidence remains unverified and cannot pass.

Each new run now has **SonarQube mode**:
- `Auto`: discover lowercase repository-name project key. If an existing project is accessible, require the exact-SHA quality gate; otherwise show an explicit skip because the project is missing.
- `Required`: fail early if no project exists.
- `Off`: skip dedicated Sonar verification; still require GitHub CI evidence.

Inaccessible or broken Sonar API calls are *errors*, not silent skips. `SONAR_REQUIRED` in a copied legacy `.env` is superseded by the **per-run UI dropdown**, which defaults to Auto. No local SonarScanner is needed.

## Recover an already-pushed failed run without running Copilot again

For failed runs in the **same** new run database, select the run in UI and click **Recheck pushed commit (no edits)**. This only checks the exact GitHub SHA and SonarQube; it never clones, edits, commits or pushes. On success it produces a verified summary and offers **Skip PR** or **Create PR** to a chosen branch. No merge/deployment is performed.

To import failed *pushed* runs from the earlier version **without copying incompatible LangGraph checkpoints**:

1. Stop both old and new backend processes.
2. Ensure the new backend has run at least once to initialize `data/runs.sqlite3`.
3. In new `ai-dlc` folder, run (change the old-folder path):

```powershell
.\.venv\Scripts\python.exe scripts\import_failed_runs.py "C:\Users\YOUR_USERNAME\Downloads\AI-DLC-Interactive-Hybrid-CI-Fixed\ai-dlc\data\runs.sqlite3" ".\data\runs.sqlite3"
```

4. Restart the new backend. Choose imported failed run from recent runs, then click **Recheck pushed commit**. The importer only copies runs already marked failed with both base and pushed SHAs plus passed local tests. It never copies `checkpoints.sqlite3` or working clones. Imported runs with missing SHA evidence cannot be recovered and must be reviewed manually.

## Guide Copilot, rather than wait for random edits

Before clicking Start, choose **Copilot model** from models offered by your signed-in corporate CLI (if model discovery fails, Auto remains usable). Set **maximum changed files** (10 by default) and optionally specify **allowed path patterns** (e.g., `src/main/java/*, src/test/*`). The agent receives those rules in its prompt; an independent post-edit Git audit enforces them before human push approval. If the number or scope is violated, the workflow fails closed and does NOT push. Use a new, appropriately scoped run; manual changes to scope settings do not retroactively authorize a prior run.

While an SDK task is active, the UI shows **Steer active agent** and submits the message with SDK `mode="immediate"`. This is *best-effort*: an already-running tool may finish first, and a very late steering message may be queued by the SDK. Review-checkpoint chat remains read-only; **Request revision** is still the correct way to demand changes after a turn completes. Steering cannot directly approve Git operations, and no PR/merge happens without explicit human action.

## Important limitations / safety

- GitHub check-run access may remain HTTP 403. This is fine when real Actions/commit status evidence is visible; not fine when **no** checks are visible. No API result is fabricated.
- Exact SHA matters: if someone advances the feature branch, quality verification and recovery stop.
- CI may have undiscoverable external checks (Jenkins, Azure, etc.) that do not publish GitHub statuses; configure `CI_REQUIRED_CHECKS` for specific mandatory observed checks or integrate the external CI provider. One successful Actions workflow cannot prove hidden organization checks passed.
- SonarQube checks **only existing** projects, never creates one.
- File-change limits are checked **before push**, not an OS sandbox; Copilot can make local edits during the generation turn that subsequently get rejected. Steering is not a guarantee an in-flight tool stops immediately.
- Backend and Copilot SDK run as a single-tenant local process; this is **not** an authenticated multi-user corporate deployment.
- Old `.env` is supported unchanged. Do **not** copy old LangGraph checkpoints into this release.
- The release is not yet verified against live Rogers CI/SSO or the full Angular bundle build; pilot with a disposable branch and review every diff before authorizing a push.

## Copilot SDK runtime requirement

This release requires `github-copilot-sdk>=1.0.22` for model discovery and immediate steering. The startup script installs requirements. If corporate package policy blocks this SDK release, live steering must remain disabled until your IT-approved runtime can support it; the separate CI/Sonar verification logic does not depend on model steering.
