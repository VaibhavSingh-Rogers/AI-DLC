# Enterprise deployment hardening still required

This ZIP implements a **single-tenant local worker**, not a ready-to-host shared enterprise automation service. Before internal rollout:

1. Replace shared `API_TOKEN` with user OIDC/SSO; tie GitHub/Jira scopes and approval identities to authenticated users and maintain separation of duties.
2. Execute clone/Copilot/build/scanner in hardened, short-lived isolated workers with resource/time quotas and egress policy; protect host credentials from arbitrary repository scripts and shell tools.
3. Use a secure secrets manager and short-lived GitHub App tokens; enforce organization SSO and least privilege.
4. Use PostgreSQL/a distributed durable queue and transactional leases for multi-instance scaling; SQLite and `asyncio.create_task` currently support one worker process only.
5. Add repeatable real-system integration tests, signed release artifacts, dependency locking, backup/restore, rate limits, idempotency, and webhook-driven PR/quality updates.
6. Ensure branch protection, Code Owners, code-scanning policy, existing CI checks and manual PR merge approval are enforced by GitHub independently of the orchestrator.
7. Ensure SonarQube branch scanning is supported by the deployed edition and matching analysis project exists. Require CodeQL via existing organization-managed CI when mandated.
8. Add immutable audit logs, correlated OpenTelemetry and centralized alerts/structured logging with secret redaction and retention controls.
9. Review any LLM tool permissions against organization security requirements, including prompt injection from cloned repositories, external network calls and MCP servers.
10. Offer a read-only dry run per new repository and preflight executable/test framework checks to block unsupported projects before any publish.
