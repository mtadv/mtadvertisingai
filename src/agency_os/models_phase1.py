"""Phase 1 identity & tenancy request/response models.

These are the pydantic v2 models the FastAPI auth layer accepts and returns. They are
kept independent of the DB layer so a request can be validated before any store call.

Notes
-----
* Every field that arrives from a client is validated here; nothing is trusted raw.
* ``workspace_id`` is intentionally absent from every *request* model — the server
  derives tenant from the authenticated session's memberships (ADR-0010 Contract 1,
  rule 3). Models that used to take ``workspace_id`` from the body or query string now
  take it from ``Principal`` in ``api.py`` instead.
"""

from __future__ import annotations

from pydantic import BaseModel, EmailStr, Field

__all__ = [
    "AuthErrorResponse",
    "CreateWorkspaceRequest",
    "CreateWorkspaceResponse",
    "EmailVerificationConfirmRequest",
    "EmailVerificationRequest",
    "InviteMemberRequest",
    "InviteMemberResponse",
    "ListMembersResponse",
    "LoginRequest",
    "LoginResponse",
    "MFASignupRequest",
    "MFAVerifyRequest",
    "MFAVerifyResponse",
    "PasswordResetConfirmRequest",
    "PasswordResetRequest",
    "RecoveryCodeRequest",
    "RecoveryCodeVerifyRequest",
    "RefreshRequest",
    "RefreshResponse",
    "SignupRequest",
    "SignupResponse",
    "WorkspaceMemberOut",
]


class SignupRequest(BaseModel):
    email: str = Field(..., description="Must be verified before Stripe Checkout.")
    password: str = Field(..., min_length=12)
    name: str | None = Field(default=None, max_length=200)


class SignupResponse(BaseModel):
    user_id: str
    email: str
    status: str  # 'invited' until email verified
    email_verification_sent: bool


class LoginRequest(BaseModel):
    email: str
    password: str


class LoginResponse(BaseModel):
    access_token: str  # opaque session token, base64url
    token_type: str = "bearer"
    mfa_required: bool
    workspace_id: str | None = None  # first workspace the user is a member of
    roles: list[str] = Field(default_factory=list)


class RefreshRequest(BaseModel):
    refresh_token: str


class RefreshResponse(BaseModel):
    access_token: str


class MFASignupRequest(BaseModel):
    """Enrol TOTP. Returns a provisioning URI + recovery codes (shown once)."""


class MFAVerifyRequest(BaseModel):
    code: str = Field(..., min_length=6, max_length=8)


class MFAVerifyResponse(BaseModel):
    mfa_enrolled: bool
    provisioning_uri: str | None = None
    recovery_codes: list[str] | None = None  # shown once, never again


class RecoveryCodeRequest(BaseModel):
    code: str = Field(..., min_length=8, max_length=16)


class RecoveryCodeVerifyRequest(BaseModel):
    code: str = Field(..., min_length=8, max_length=16)


class InviteMemberRequest(BaseModel):
    email: str
    role: str = Field(..., description="One of the five Phase 1 roles")


class InviteMemberResponse(BaseModel):
    invite_id: str
    email: str
    role: str
    expires_at: str


class ListMembersResponse(BaseModel):
    members: list[WorkspaceMemberOut]


class WorkspaceMemberOut(BaseModel):
    user_id: str
    email: str
    name: str | None
    role: str
    status: str  # 'invited' | 'active' | 'disabled'
    created_at: str


class CreateWorkspaceRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    slug: str | None = Field(default=None, max_length=60)


class CreateWorkspaceResponse(BaseModel):
    workspace_id: str
    name: str
    slug: str
    status: str  # 'pending' until Stripe webhook provisions
    plan: str | None


class PasswordResetRequest(BaseModel):
    email: str


class PasswordResetConfirmRequest(BaseModel):
    token: str = Field(..., min_length=20)
    new_password: str = Field(..., min_length=12)


class EmailVerificationRequest(BaseModel):
    email: EmailStr


class EmailVerificationConfirmRequest(BaseModel):
    token: str = Field(..., min_length=20)


class AuthErrorResponse(BaseModel):
    error: str
    detail: str | None = None


# Forward reference resolution for nested lists.
ListMembersResponse.model_rebuild()
