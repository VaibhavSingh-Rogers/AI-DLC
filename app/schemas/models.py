from typing import Literal
from pydantic import BaseModel, Field

class Approval(BaseModel):
    approved: bool
    comment: str = ""
    approver: str = "human"
    approval_type: Literal["architecture_approval", "code_approval", "completion_decision"] | None = None
    change_digest: str | None = None
    action: Literal["create_pr", "skip_pr", "revise"] | None = None
    target_branch: str | None = Field(default=None, max_length=240)

class WorkflowRequest(BaseModel):
    jira_key: str = Field(pattern=r"^[A-Za-z][A-Za-z0-9_]*-\d+$", max_length=100)
    repository: str = Field(pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", max_length=200)
    story: str | None = None
    stack: str | None = None
    target: str | None = None
    branch_name: str | None = Field(default=None, min_length=1, max_length=240)
    base_branch: str | None = Field(default=None, min_length=1, max_length=240)
    model: str = Field(default="auto", min_length=1, max_length=120, pattern=r"^[A-Za-z0-9_.:/-]+$")
    sonar_mode: Literal["auto", "required", "off"] = "auto"
    max_changed_files: int = Field(default=10, ge=1, le=100)
    allowed_paths: list[str] = Field(default_factory=list, max_length=100)
