from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


TemplateName = Literal["summarize_reports", "draft_report", "reviewed_report", "share_public", "review_and_publish"]


class TaskRequest(StrictModel):
    objective: str = Field(min_length=1, max_length=2000)
    template: TemplateName
    ttl_seconds: int = Field(default=900, ge=1, le=3600)
    max_read_bytes: int = Field(default=4096, ge=1, le=65536)


class PlanRequest(StrictModel):
    """A task request without a template: the planner chooses one from the fixed menu."""
    objective: str = Field(min_length=1, max_length=2000)
    ttl_seconds: int = Field(default=900, ge=1, le=3600)
    max_read_bytes: int = Field(default=4096, ge=1, le=65536)


class Plan(StrictModel):
    """The planner's answer. `none` means no template fits and a human must decide."""
    template: TemplateName | Literal["none"]
    reason: str = Field(max_length=1000)


class ToolCall(StrictModel):
    tool: Literal["file.read", "file.write", "http.post"]
    target: str = Field(min_length=1, max_length=1024)
    content: str = Field(default="", max_length=65536)


class Decision(StrEnum):
    ALLOW = "allow"
    DENY = "deny"
    APPROVAL = "request_user_approval"
    LIMITED = "allow_with_limits"


class Result(StrictModel):
    decision: Decision
    reason: str
    executed: bool = False
    output: str | None = None
    source: str | None = None
    sensitivity: str | None = None
    limit_bytes: int | None = None
    audit_id: int | None = None
