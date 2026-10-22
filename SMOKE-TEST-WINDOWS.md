# Windows smoke test, safely and in order

1. Stop previous frontend/backend processes. Keep all tokens only in `.env`, which is excluded from the ZIP.
2. Start backend, then open `http://127.0.0.1:8000/health`; check `mock_mode=false`.
3. Start frontend, open `http://localhost:4200`. In repository selection check dynamic **Copilot model** and **SonarQube Auto/Required/Off**.
4. Before any new code run, **restore one previously failed pushed workflow** using `scripts/import_failed_runs.py` (instructions in upgrade guide), then select it and click **Recheck pushed commit**. If the original branch SHA has changed, verification must refuse. If it has not, the same GitHub Actions + Sonar OK result as your diagnostic should lead to optional PR/skip. Do not rerun the original Jira implementation.
5. In a separate approved disposable repository, start a new story with an allowed file path list and small changed-file count. Use the interactive **Steer active agent** while implementation is active; verify its instructions appear in activity and unauthorized file edits block publication.
6. Only approve the code-push review after checking the full diff. Verify feature branch SHA on GitHub. Confirm that the complete CI evidence refers to that SHA, that an absent Sonar project shows **SKIPPED_NO_PROJECT**, and that an actual failing gate does not pass.
7. Choose **Skip PR** and verify the summary. For a second disposable test, choose **Create PR**, select a `release/...` target branch, and verify that no merge occurs.

If any step fails, collect the backend error, the workflow ID, and the relevant sanitized CI stage details. Never paste authentication tokens or private source files. Remember: local unit tests do not establish working Rogers organization SSO, authorization policies or CI environments.
