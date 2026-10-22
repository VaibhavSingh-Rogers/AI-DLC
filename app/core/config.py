from typing import Literal
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    app_name: str = "ai-dlc"
    environment: str = "dev"
    mock_mode: bool = True
    workspace_root: str = "./workspaces"
    default_branch: str = "main"
    copilot_model: str = "auto"
    copilot_github_token: str = ""
    codeql_required: bool = False
    run_db_path: str = "./data/runs.sqlite3"
    workflow_db_path: str = "./data/checkpoints.sqlite3"

    github_token: str = ""
    github_api_url: str = "https://api.github.com"
    github_organization: str = "RogersCommunications"
    github_app_id: str = ""
    github_installation_id: str = ""
    github_private_key_path: str = ""
    repository_registry_required: bool = False
    api_token: str = ""
    command_timeout_seconds: int = 1800
    agent_timeout_seconds: int = 1800
    ci_timeout_seconds: int = 1800
    ci_poll_interval_seconds: int = 10
    ci_stabilization_seconds: int = 20
    ci_required_checks: str = ""
    sonar_required: bool = True

    jira_base_url: str = ""
    jira_email: str = ""
    jira_api_token: str = ""
    jira_project_key: str = "DEMO"
    jira_auth_type: Literal["basic", "bearer"] = "basic"
    jira_api_version: Literal["2", "3"] = "3"
    jira_default_page_size: int = 50

    sonar_url: str = ""
    sonar_token: str = ""
    sonar_project_key: str = ""
    sonar_workflow_file: str = "sonar.yml"
    codeql_workflow_file: str = "codeql.yml"
    codeql_ref: str = "main"
    max_remediation_attempts: int = 2

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

settings = Settings()
