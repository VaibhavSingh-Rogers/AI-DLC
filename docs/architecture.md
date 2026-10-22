# AI-DLC Hybrid CI architecture (v0.3)

The backend is a trusted single-tenant FastAPI/LangGraph worker. It never installs code into target repositories. It clones an accessible GitHub repository locally and uses Copilot to propose architecture, generate changes and execute local tests. All Git writes require a content-hash bound human approval. GitHub receives a feature-branch push only; neither the PR base branch nor the default branch is touched.

```text
Angular UI (Jira + GitHub repo search, branch/target selection)
       |
       v
FastAPI + SQLite run journal + persistent LangGraph checkpoints
       |
       +-- GitHub clone + local feature branch
       +-- Copilot architecture --> human approval #1
       +-- Copilot edits / build / tests --> live diff --> approval #2
       +-- git commit + push selected FEATURE branch only
       +-- GitHub Checks, Actions & commit statuses (pushed SHA only)
       +-- SonarQube read-only API project analyses & quality gate (same SHA)
       |      \-- fail: remediation --> tests --> new approval #2 --> push
       +-- factual summary --> human completion choice #3
                     |                          |
                  skip PR                    create PR
                     |                    destination dropdown
                     v                          v
               final summary          PR to e.g. release/12345
                                            (never auto merge)
```

The CI watcher polls existing workflows; it does **not** install SonarScanner, dispatch a new workflow, modify GitHub Actions files or treat missing results as success. Successful CI signals settle for a configurable grace period so later-arriving checks are less likely to be omitted. Use `CI_REQUIRED_CHECKS` for stable, explicit organization-required check names. SonarQube analysis requires the project's *existing CI* to publish feature-branch analysis for the pushed commit revision.

Approved feature branches are checked against the exact remote SHA before optional PR creation. A changed branch fails instead of authorizing stale code. A rejected final decision retains published work (cannot roll it back); use the **Skip PR** action to mark it completed without PR. GitHub branch policies and PR review still apply. No deployment or merge is attempted.

Security limitations: one trusted local worker identity, manual reviewer names only, arbitrary repo scripts execute in that worker, no per-user SSO, incomplete secrets scanning, remote check availability depends on organization integration. Use sandbox runners/SSO/secret vault/audit logs for production enterprise rollout.
