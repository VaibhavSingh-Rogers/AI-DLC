# Validation of the Interactive Hybrid CI build

Run `python -m pytest -q tests/test_interactive_hybrid_portable.py tests/test_hybrid_ci.py tests/test_rebuild_unit.py` with Python dependencies installed. These tests do not make network calls. Validate UI with `cd frontend && npm ci && npm run build` on your permitted development machine.

Additional integration checks to run on a **disposable repo** before using company services:
1. Verify local `git diff <base sha>` changes display while Copilot edits AND after local commit.
2. At architecture approval, ask Copilot a read-only question. Choose Request revision. Confirm regenerated architecture before approval.
3. At code approval, ask read-only questions and request revisions. Confirm newly generated diff, tests and second approval; no direct pushes.
4. Push an approved test branch and observe Actions pending -> completed. Checks 403 should be displayed as unavailable, not fail the run. Sonar branch analysis for exact pushed commit is mandatory if enabled.
5. Confirm optional PR to release branch versus Skip PR; no merge.

Not verified here: full Angular AOT build, live SDK session resume, LangGraph checkpoint continuation, or organization integrations. This environment lacks the required npm and SDK/LangGraph dependencies; independent Python CI tests and TypeScript syntax checks were run.
