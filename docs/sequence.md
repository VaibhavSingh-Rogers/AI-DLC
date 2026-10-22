# Hybrid CI sequence

```mermaid
sequenceDiagram
  participant D as Developer
  participant UI as Angular
  participant O as LangGraph/FastAPI
  participant GH as GitHub
  participant CI as Existing CI
  participant SQ as SonarQube
  D->>UI: Pick Jira story, repo, feature and base branch
  UI->>O: Start run
  O->>GH: Clone selected base locally
  O-->>UI: Copilot architecture proposal
  D->>UI: Approve architecture
  O-->>UI: Code diff and local tests
  D->>UI: Approve exact diff
  O->>GH: Commit and push only feature branch
  GH->>CI: Existing push workflows
  CI->>SQ: Existing SonarScanner analysis
  loop until checks settle or timeout
    O->>GH: Read checks, actions, statuses for pushed SHA
    O->>SQ: Read analysis revision and quality gate for SHA
  end
  alt CI or Sonar fails
    O-->>UI: Failure evidence, remediation, tests
    D->>UI: Approve new diff before another push
  else Quality passed
    O-->>UI: Delivery summary and final choice
    alt Skip PR
      D->>UI: Finish without PR
      O-->>UI: Feature branch summary, no PR
    else Create PR
      D->>UI: Select e.g. release/12345 and create PR
      O->>GH: Create PR feature -> selected base
      O-->>UI: Final summary and PR URL
    end
  end
```
