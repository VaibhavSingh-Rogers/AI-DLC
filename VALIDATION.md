# AI-DLC Interactive Hybrid CI validation — 22 October 2026

## Verified locally

- `python -m compileall -q app tests` — passed.
- `python -m pytest -q tests/test_interactive_hybrid_portable.py tests/test_hybrid_ci.py tests/test_rebuild_unit.py` — **20 passed**.
- Regression coverage includes: inaccessible Checks API with Actions success; inaccessible all CI sources must not pass; pending Actions never pass; failures wait for other pending checks; a failed check still fails after settlement; commit SHA scoping; committed diff compared with base SHA; and mocked Copilot per-workflow session resume and read-only permissions.
- TypeScript transpile syntax check for Angular component — no diagnostics. This is **not** a full Angular build or template compilation.

## Not verified in this environment

- Full FastAPI + LangGraph runtime and SQLite checkpoint tests; the necessary SDK/LangGraph packages were unavailable in this environment.
- Angular `npm ci` and Angular AOT/template build; npm dependencies were unavailable here.
- Live GitHub Copilot SDK authentication, session resume, model behaviour, Jira, SonarQube, GitHub Actions/Jenkins and CI results in Rogers' network.
- Enterprise security audit, multi-user authentication, multi-worker orchestration and corporate compliance approval.

## Required checks on your Windows machine

1. Copy only the old `.env` to the new `ai-dlc` folder. Keep all secrets out of chat.
2. Run `python -m pytest -q tests/test_interactive_hybrid_portable.py tests/test_hybrid_ci.py tests/test_workflow_api.py tests/test_workflow.py tests/test_copilot.py` in the project's installed virtual environment.
3. Run `cd frontend && npm ci && npm run build` (and investigate reported npm audit vulnerabilities before wider deployment).
4. Start FastAPI and Angular; test a disposable repository, including review chat, architecture revision, implementation revision, tests, pre-push approval and exact SHA diff.
5. After an approved feature-branch push, verify pending checks remain pending; Checks API 403 is displayed, Actions/commit statuses are read when accessible, CI fails only when observed checks settle, and Sonar branch quality gate matches the SHA.
6. Choose `Skip PR` to finish with an audit summary, then test a PR targeting an existing release branch. Confirm nothing merges automatically.

**Status:** development pilot implementation. Do not treat this as production-certified or run on business-critical repositories without the above verification.
