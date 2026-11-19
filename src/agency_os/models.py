from __future__ import annotations

from pydantic import BaseModel, Field
from typing import Any, Literal, Optional
from uuid import uuid4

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
    owner: Optional[str] = None
    deadline: Optional[str] = None
    provider: Optional[str] = None
    model: Optional[str] = None
    autonomy_level: int = Field(default=1, ge=0, le=4)

class ProviderKeyRequest(BaseModel):
    provider_id: str
    api_key: str = Field(min_length=8)
    base_url: Optional[str] = None
    default_model: Optional[str] = None
    provider_kind: Literal["openai_compatible", "anthropic", "google"] = "openai_compatible"
    capabilities: list[str] = Field(default_factory=lambda: ["text"])
    generation_config: dict[str, Any] = Field(default_factory=dict)


class MediaGenerationRequest(BaseModel):
    workspace_id: str = "default"
    client_id: str = "default"
    provider_id: str
    prompt: str = Field(min_length=3)
    model: Optional[str] = None
    workflow_id: Optional[str] = None
    task_id: Optional[str] = None
    size: Optional[str] = None
    duration_seconds: Optional[int] = Field(default=None, ge=1, le=60)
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
    name: Optional[str] = Field(default=None, min_length=1, max_length=200)
    brand_context: Optional[dict[str, Any]] = None

def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"
