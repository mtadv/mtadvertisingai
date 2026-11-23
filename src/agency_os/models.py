from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field


class TaskRequest(BaseModel):
    workspace_id: str = "default"
    client_id: str = "default"
    objective: str = Field(min_length=3)
    role_id: str = "agent_01"
    context: dict[str, Any] = Field(default_factory=dict)
    constraints: list[str] = Field(default_factory=list)
    deliverable_schema: dict[str, Any] = Field(default_factory=dict)
    acceptance_criteria: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    owner: str | None = None
    deadline: str | None = None
    provider: str | None = None
    model: str | None = None
    autonomy_level: int = Field(default=1, ge=0, le=4)

class ProviderKeyRequest(BaseModel):
    provider_id: str
    api_key: str = Field(min_length=8)
    base_url: str | None = None
    default_model: str | None = None
    provider_kind: Literal["openai_compatible", "anthropic", "google"] = "openai_compatible"
    capabilities: list[str] = Field(default_factory=lambda: ["text"])
    generation_config: dict[str, Any] = Field(default_factory=dict)


class MediaGenerationRequest(BaseModel):
    workspace_id: str = "default"
    client_id: str = "default"
    provider_id: str
    prompt: str = Field(min_length=3)
    model: str | None = None
    workflow_id: str | None = None
    task_id: str | None = None
    size: str | None = None
    duration_seconds: int | None = Field(default=None, ge=1, le=60)
    options: dict[str, Any] = Field(default_factory=dict)

class ApprovalRequest(BaseModel):
    approved_by: str = Field(min_length=1)
    decision: Literal["approve", "reject"]
    note: str = ""


class ClientRequest(BaseModel):
    """The durable client context shared by every role in a workspace."""
    workspace_id: str = "default"
    name: str = Field(min_length=1, max_length=200)
    brand_context: dict[str, Any] = Field(default_factory=dict)


class ClientUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    brand_context: dict[str, Any] | None = None

def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"
