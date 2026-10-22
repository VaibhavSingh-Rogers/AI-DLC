# Validation record

Confirmed from the user's read-only diagnostic: the target GitHub Actions workflow returned HTTP 200/completed/success for the pushed commit; the SonarQube project lookup and branch analysis returned HTTP 200 with matching revision and quality gate OK; the GitHub Checks endpoint returned 403. This is the positive test fixture for this release.

Portable regression tests cover:
- Checks 403 with successful exact-SHA Actions and matching SonarQube OK -> PASS.
- No observed checks -> UNVERIFIED/TIMED_OUT; never falsely pass.
- Pending CI stays pending until settled, even if other evidence exists.
- Sonar quality gate failure -> genuine failure, not unverified.
- Auto-detect Sonar project absent -> explicit skip; Required -> error; Off -> no API call.
- Changes outside approved folders and above max file count -> error before push.
- Previous regressions for branch guards, diff capture, Check API fallback, and session reuse.

The portable Python test suite and compileall can run without the LangGraph/Copilot SDK dependencies. TypeScript source was checked with the global TypeScript compiler's transpileModule. In this environment npm package installation was unavailable, so the **full Angular production build was not completed**. The latest Copilot SDK features were checked against GitHub's SDK documentation but could not be authenticated or exercised against Rogers endpoints here. No corporate source, secrets or branch were modified by these local tests.
