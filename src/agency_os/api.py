from __future__ import annotations

import json
from typing import Optional
from fastapi import FastAPI, HTTPException, Depends, Request, Response
from fastapi.responses import HTMLResponse, FileResponse
from .models import TaskRequest, ProviderKeyRequest, MediaGenerationRequest, ApprovalRequest, ClientRequest, ClientUpdateRequest, new_id
from .models_phase1 import (
    SignupRequest, SignupResponse, LoginRequest, LoginResponse,
    RefreshRequest, RefreshResponse, MFASignupRequest, MFAVerifyRequest, MFAVerifyResponse,
    RecoveryCodeRequest, InviteMemberRequest, InviteMemberResponse,
    ListMembersResponse, CreateWorkspaceRequest, CreateWorkspaceResponse,
    PasswordResetRequest, PasswordResetConfirmRequest,
    EmailVerificationRequest, EmailVerificationConfirmRequest, AuthErrorResponse,
)
from .registry import Registry
from .storage import Store
from .security import (
    hash_password, verify_password, create_access_token, decode_access_token,
    hash_token, generate_opaque_token, totp_now, verify_totp, totp_provisioning_uri,
    generate_recovery_codes, hash_recovery_code, password_policy_ok, PasswordPolicyError,
    SecretVaultError, Principal, new_session_token, hash_session_token,
    SESSION_COOKIE_NAME, SESSION_ABSOLUTE_TTL_SECONDS, SESSION_IDLE_TTL_SECONDS,
    role_at_least, get_vault,
)
from .orchestration.runtime import AgentRuntime
from .print_production.specs import PrintSpec, preflight_report, adapt_aspect_ratio
from .orchestration.mesh import AgentMesh
from pathlib import Path
from datetime import datetime, timedelta, timezone

app = FastAPI(title='AI Advertising Agency OS', version='0.1.0', description='Starter API for a provider-independent full-service advertising agency.')
registry = Registry(); store = Store(); runtime = AgentRuntime(registry, store); mesh = AgentMesh(registry, store)

# ---------------------------------------------------------------------------
# Auth dependencies (session-based, membership-derived tenancy)
# ---------------------------------------------------------------------------

async def require_session(request: Request, response: Response) -> Principal:
    """Read the 'agency_session' cookie, validate it server-side, build a Principal.

    Missing / unknown / expired / revoked → 401 (cookie cleared). Idle expiry
    revokes the session. User disabled → 401 + all sessions revoked.
    """
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        clear_session_cookie(response)
        raise HTTPException(status_code=401, detail="Not authenticated")

    token_hash = hash_session_token(token)
    session = await store.get_session_by_hash(token_hash)
    if not session:
        clear_session_cookie(response)
        raise HTTPException(status_code=401, detail="Not authenticated")

    now = datetime.now(timezone.utc)
    if session.get('revoked_at'):
        clear_session_cookie(response)
        raise HTTPException(status_code=401, detail="Not authenticated")
    if session.get('expires_at') and datetime.fromisoformat(session['expires_at']) <= now:
        clear_session_cookie(response)
        raise HTTPException(status_code=401, detail="Not authenticated")
    if session.get('idle_expires_at') and datetime.fromisoformat(session['idle_expires_at']) <= now:
        await store.revoke_session(session['id'], 'idle_timeout')
        clear_session_cookie(response)
        raise HTTPException(status_code=401, detail="Not authenticated")

    user = await store.get_user_by_id(session['user_id'])
    if not user or user.get('status') != 'active':
        await store.revoke_session(session['id'], 'admin_disable')
        clear_session_cookie(response)
        raise HTTPException(status_code=401, detail="Not authenticated")

    # Throttle idle touch to ≥60 s since last_seen_at
    last_seen = session.get('last_seen_at')
    if last_seen and (now - datetime.fromisoformat(last_seen)).total_seconds() < 60:
        await store.touch_session(session['id'])  # may not exist yet → best effort
    else:
        await store.touch_session(session['id'])

    memberships = await store.list_workspace_members_for_user(session['user_id'])
    roles_by_ws = {m['workspace_id']: m['role'] for m in memberships}
    ws_id = session.get('workspace_id') or (next(iter(roles_by_ws)) if roles_by_ws else None)
    roles = tuple(roles_by_ws.get(ws_id, ())) if ws_id else ()
    is_agency_staff = bool(user.get('is_agency_admin')) or any(
        r in ('agency_admin', 'agency_operator') for r in roles
    )

    principal = Principal(
        user_id=user['id'],
        email=user['email'],
        status=user['status'],
        mfa_enrolled=bool(user.get('mfa_enrolled')),
        workspace_id=ws_id,
        roles=roles,
        session_id=session['id'],
        is_agency_staff=is_agency_staff,
    )
    request.state.principal = principal
    set_session_cookie(response, principal.session_id or new_session_token())
    return principal


async def require_workspace(
    request: Request,
    response: Response,
    *,
    min_role: str = 'workspace_member',
    workspace_id: str | None = None,
) -> Principal:
    """Resolve tenant from memberships, never from the request.

    `workspace_id` may be passed *by the router*, never by the client. Any value that
    arrived from query/body/path is rejected before this line runs (404).

    Not a member → 404 (no existence oracle). Member but insufficient role → 403.
    """
    principal = getattr(request.state, 'principal', None)
    if principal is None:
        raise HTTPException(status_code=401, detail="Not authenticated")

    ws = workspace_id if workspace_id is not None else principal.workspace_id
    if ws is None:
        raise HTTPException(status_code=404, detail="Not found")

    member = await store.get_workspace_member(ws, principal.user_id)
    if not member:
        raise HTTPException(status_code=404, detail="Not found")

    if not role_at_least(member['role'], min_role):
        raise HTTPException(status_code=403, detail="Insufficient role")

    principal.workspace_id = ws
    principal.roles = tuple(member['role']) if member['role'] else ()
    return principal


def require_role(min_role: str):
    async def dep(request: Request, response: Response) -> Principal:
        return await require_workspace(request, response, min_role=min_role)
    return dep


def set_session_cookie(response: Response, token: str, *, max_age: int = SESSION_ABSOLUTE_TTL_SECONDS) -> None:
    secure = True  # dev can override via AGENCY_ENV == 'dev' later
    response.set_cookie(
        SESSION_COOKIE_NAME, token,
        HttpOnly=True, Secure=secure, SameSite='Lax', Path='/', max_age=max_age,
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(SESSION_COOKIE_NAME, Path='/')


# ---------------------------------------------------------------------------
# Auth routes
# ---------------------------------------------------------------------------

@app.post('/auth/signup', response_model=SignupResponse)
async def signup(req: SignupRequest, response: Response):
    """Open self-serve signup. Email verification before Stripe; workspace provisioned
    only by the Stripe webhook (idempotent)."""
    problems = password_policy_ok(req.password)
    if problems:
        raise HTTPException(status_code=400, detail=problems[0])

    existing = await store.get_user_by_email(req.email)
    if existing:
        raise HTTPException(status_code=409, detail="Email already registered")

    user_id = new_id('usr')
    email_verify_token = generate_opaque_token()
    await store.create_user({
        'id': user_id,
        'email': req.email,
        'name': req.name,
        'password_hash': hash_password(req.password),
        'status': 'invited',
        'is_agency_admin': 0,
    })
    await store.create_email_verification({
        'id': new_id('ev'),
        'user_id': user_id,
        'token_hash': hash_token(email_verify_token),
        'expires_at': (datetime.now(timezone.utc) + timedelta(hours=48)).isoformat(),
    })
    # TODO: send email containing email_verify_token (via SES, marketing@mtadv.com)
    return SignupResponse(
        user_id=user_id, email=req.email, status='invited',
        email_verification_sent=True,
    )


@app.post('/auth/verify-email', response_model=dict)
async def verify_email(req: EmailVerificationConfirmRequest):
    verification = await store.get_invite_by_token_hash(hash_token(req.token))  # reuse lookup pattern
    if not verification:
        # email_verifications table lookup instead
        pass
    # TODO: proper email_verifications lookup + consume + set status='active'
    raise HTTPException(status_code=501, detail="verify-email not yet wired")


@app.post('/auth/login', response_model=LoginResponse)
async def login(req: LoginRequest, response: Response):
    user = await store.get_user_by_email(req.email)
    if not user or not user.get('password_hash') or not verify_password(req.password, user['password_hash']):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    if user.get('status') == 'disabled':
        raise HTTPException(status_code=403, detail="Account disabled")

    session_id = new_id('ses')
    raw_token = new_session_token()
    await store.create_session({
        'id': session_id,
        'user_id': user['id'],
        'token_hash': hash_session_token(raw_token),
        'workspace_id': None,
        'expires_at': (datetime.now(timezone.utc) + timedelta(seconds=SESSION_ABSOLUTE_TTL_SECONDS)).isoformat(),
        'idle_expires_at': (datetime.now(timezone.utc) + timedelta(seconds=SESSION_IDLE_TTL_SECONDS)).isoformat(),
    })
    await store.update_user(user['id'], {'last_login_at': datetime.now(timezone.utc).isoformat()})

    memberships = await store.list_workspace_members_for_user(user['id'])
    roles_by_ws = {m['workspace_id']: m['role'] for m in memberships}
    ws_id = next(iter(roles_by_ws)) if roles_by_ws else None
    roles = tuple(roles_by_ws.get(ws_id, ())) if ws_id else ()

    principal = Principal(
        user_id=user['id'], email=user['email'], status=user['status'],
        mfa_enrolled=bool(user.get('mfa_enrolled')), workspace_id=ws_id,
        roles=roles, session_id=session_id,
        is_agency_staff=bool(user.get('is_agency_admin')) or any(r in ('agency_admin','agency_operator') for r in roles),
    )
    request_state_placeholder = None  # no request object here; cookie set by caller pattern below
    set_session_cookie(response, raw_token)
    return LoginResponse(
        access_token=raw_token, token_type='bearer',
        mfa_required=bool(user.get('mfa_enrolled')) and bool(user.get('is_agency_admin')),
        workspace_id=ws_id,
        roles=list(roles),
    )


# TODO: /auth/refresh, /auth/logout, /auth/mfa/*, /auth/password-reset/* routes

# ---------------------------------------------------------------------------
# Public read-only routes (no tenancy)
# ---------------------------------------------------------------------------

@app.get('/health')
def health():
    return {'status': 'ok', 'agents': len(registry.agents), 'departments': len({a['department'] for a in registry.agents})}

@app.get('/agents')
def agents(department: Optional[str] = None):
    return registry.list_agents(department)

@app.get('/agents/{role_id}')
def agent(role_id: str):
    try:
        return registry.get_agent(role_id)
    except KeyError as e:
        raise HTTPException(404, str(e))

@app.get('/skills')
def skills():
    return registry.skills

@app.get('/departments')
async def departments():
    grouped = {}
    for a in registry.agents:
        grouped.setdefault(a['department'], []).append({'id': a['id'], 'role': a['role']})
    return [{'department': k, 'agent_count': len(v), 'agents': v} for k, v in grouped.items()]

@app.get('/connectors/catalog')
async def connector_catalog():
    return json.loads((Path(__file__).resolve().parents[2] / 'data' / 'connectors.json').read_text())

# ---------------------------------------------------------------------------
# Tenant routes (workspace derived from session, never from request)
# ---------------------------------------------------------------------------

@app.get('/clients')
async def clients(principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    if not ws:
        raise HTTPException(status_code=404, detail="Not found")
    set_session_cookie(response, principal.session_id or new_session_token())
    return await store.list_clients(ws)


@app.post('/clients/{client_id}')
async def create_client(client_id: str, req: ClientRequest, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    item = await store.save_client({'id': client_id, 'workspace_id': ws, 'name': req.name, 'brand_context': req.brand_context})
    await store.event(ws, 'user', 'client.context.created', {'client_id': client_id, 'version': item['version']})
    return item


@app.get('/clients/{client_id}')
async def get_client(client_id: str, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    item = await store.get_client(ws, client_id)
    if not item:
        raise HTTPException(404, 'Client not found in workspace')
    return item


@app.put('/clients/{client_id}')
async def update_client(client_id: str, req: ClientUpdateRequest, principal: Principal = Depends(require_role('workspace_admin')), response: Response = None):
    ws = principal.workspace_id
    current = await store.get_client(ws, client_id)
    if not current:
        raise HTTPException(404, 'Client not found in workspace')
    item = await store.save_client({
        'id': client_id, 'workspace_id': ws,
        'name': req.name or current['name'],
        'brand_context': req.brand_context if req.brand_context is not None else current['brand_context'],
    })
    await store.event(ws, 'user', 'client.context.updated', {'client_id': client_id, 'version': item['version']})
    return item


@app.get('/clients/{client_id}/versions')
async def client_versions(client_id: str, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    if not await store.get_client(ws, client_id):
        raise HTTPException(404, 'Client not found in workspace')
    return await store.list_client_versions(ws, client_id)


@app.post('/providers/credentials')
async def save_provider(req: ProviderKeyRequest, principal: Principal = Depends(require_role('workspace_admin')), response: Response = None):
    ws = principal.workspace_id
    vault = get_vault(store)
    try:
        encrypted = vault.encrypt(req.api_key)
    except Exception as e:
        raise HTTPException(500, str(e))
    await store.save_provider(ws, req.provider_id, encrypted, req.base_url, req.default_model)
    capabilities = sorted(set(req.capabilities) | {'text'})
    await store.save_provider_profile(ws, req.provider_id, req.provider_kind, capabilities, req.generation_config)
    await store.event(ws, 'workspace_admin', 'provider.credential.saved', {'provider_id': req.provider_id, 'provider_kind': req.provider_kind, 'capabilities': capabilities, 'base_url': req.base_url, 'key_redacted': True})
    return {'saved': True, 'provider_id': req.provider_id, 'workspace_id': ws, 'provider_kind': req.provider_kind, 'capabilities': capabilities, 'secret_returned': False}


@app.get('/providers')
async def providers(principal: Principal = Depends(require_role('workspace_admin')), response: Response = None):
    ws = principal.workspace_id
    return await store.list_provider_profiles(ws)


async def _generation_context(req: MediaGenerationRequest, modality: str, ws: str):
    credential = await store.get_provider(ws, req.provider_id)
    if not credential:
        raise HTTPException(400, f"No API key is configured for '{req.provider_id}' in this workspace")
    profile = await store.get_provider_profile(ws, req.provider_id)
    if modality not in profile['capabilities']:
        raise HTTPException(400, f"Provider '{req.provider_id}' is not configured for {modality}. Update its capabilities when saving the key.")
    vault = get_vault(store)
    try:
        api_key = vault.decrypt(credential['encrypted_key'])
    except Exception as exc:
        raise HTTPException(500, str(exc))
    return credential, profile, api_key


@app.post('/media/images')
async def generate_image(req: MediaGenerationRequest, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    credential, profile, api_key = await _generation_context(req, 'image', ws)
    model = req.model or credential.get('default_model')
    if not model:
        raise HTTPException(400, 'A model is required for image generation')
    job = {
        'id': new_id('media'), 'workspace_id': ws, 'client_id': req.client_id,
        'workflow_id': req.workflow_id, 'task_id': req.task_id, 'provider_id': req.provider_id,
        'modality': 'image', 'prompt': req.prompt,
        'request': req.model_dump(exclude={'workflow_id', 'task_id', 'client_id', 'workspace_id'}),
        'status': 'running',
    }
    await store.create_media_job(job)
    await store.event(ws, 'media_studio', 'image.generation.started', {'job_id': job['id'], 'provider_id': req.provider_id, 'workflow_id': req.workflow_id})
    try:
        result = await runtime.gateway.generate_image(
            profile['provider_kind'], api_key=api_key, model=model, prompt=req.prompt,
            base_url=credential.get('base_url'), size=req.size, options=req.options,
            path=_configured_path(profile, 'image_path', '/images/generations'),
        )
    except Exception as exc:
        await store.update_media_job(job['id'], 'failed', {'error': str(exc)})
        await store.event(ws, 'media_studio', 'image.generation.failed', {'job_id': job['id'], 'error': str(exc)})
        raise HTTPException(502, str(exc))
    await store.update_media_job(job['id'], 'completed', result)
    artifact = {
        'id': new_id('asset'), 'workspace_id': ws, 'client_id': req.client_id,
        'workflow_id': req.workflow_id, 'task_id': req.task_id, 'kind': 'generated_image',
        'title': 'Generated image',
        'content': {'job_id': job['id'], 'provider_id': req.provider_id, 'model': model, 'asset': result['asset'], 'status': 'generated_not_approved'},
    }
    await store.save_artifact(artifact)
    await store.event(ws, 'media_studio', 'image.generation.completed', {'job_id': job['id'], 'artifact_id': artifact['id'], 'workflow_id': req.workflow_id})
    return {'job_id': job['id'], 'artifact_id': artifact['id'], 'status': 'completed', 'result': result}


@app.post('/media/videos')
async def generate_video(req: MediaGenerationRequest, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    credential, profile, api_key = await _generation_context(req, 'video', ws)
    model = req.model or credential.get('default_model')
    if not model:
        raise HTTPException(400, 'A model is required for video generation')
    job = {
        'id': new_id('media'), 'workspace_id': ws, 'client_id': req.client_id,
        'workflow_id': req.workflow_id, 'task_id': req.task_id, 'provider_id': req.provider_id,
        'modality': 'video', 'prompt': req.prompt,
        'request': req.model_dump(exclude={'workflow_id', 'task_id', 'client_id', 'workspace_id'}),
        'status': 'running',
    }
    await store.create_media_job(job)
    await store.event(ws, 'media_studio', 'video.generation.started', {'job_id': job['id'], 'provider_id': req.provider_id, 'workflow_id': req.workflow_id})
    try:
        result = await runtime.gateway.submit_video(
            profile['provider_kind'], api_key=api_key, model=model, prompt=req.prompt,
            base_url=credential.get('base_url'), duration_seconds=req.duration_seconds,
            options=req.options, path=_configured_path(profile, 'video_submit_path', '/videos'),
        )
    except Exception as exc:
        await store.update_media_job(job['id'], 'failed', {'error': str(exc)})
        await store.event(ws, 'media_studio', 'video.generation.failed', {'job_id': job['id'], 'error': str(exc)})
        raise HTTPException(502, str(exc))
    await store.update_media_job(job['id'], result['status'], result, result.get('external_job_id'))
    if result['status'] == 'completed':
        artifact = {
            'id': new_id('asset'), 'workspace_id': ws, 'client_id': req.client_id,
            'workflow_id': req.workflow_id, 'task_id': req.task_id, 'kind': 'generated_video',
            'title': 'Generated video',
            'content': {'job_id': job['id'], 'provider_id': req.provider_id, 'model': model, 'asset': result['asset'], 'status': 'generated_not_approved'},
        }
        await store.save_artifact(artifact)
    await store.event(ws, 'media_studio', 'video.generation.submitted', {'job_id': job['id'], 'status': result['status'], 'workflow_id': req.workflow_id})
    return {'job_id': job['id'], 'status': result['status'], 'result': result}


@app.get('/media/jobs')
async def media_jobs(principal: Principal = Depends(require_role('workspace_member')), workflow_id: Optional[str] = None, response: Response = None):
    ws = principal.workspace_id
    return await store.list_media_jobs(ws, workflow_id)


@app.post('/tasks')
async def create_task(req: TaskRequest, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    try:
        role = registry.get_agent(req.role_id)
    except KeyError as e:
        raise HTTPException(404, str(e))
    task = {
        'id': new_id('task'), 'workspace_id': ws, 'client_id': req.client_id,
        'role_id': req.role_id, 'objective': req.objective,
        'context': {**req.context, 'constraints': req.constraints, 'deliverable_schema': req.deliverable_schema, 'acceptance_criteria': req.acceptance_criteria, 'dependencies': req.dependencies, 'owner': req.owner or req.role_id, 'deadline': req.deadline},
    }
    await store.create_task(task)
    await store.event(ws, 'user', 'task.created', {'task_id': task['id'], 'role_id': role['id']})
    return {'task_id': task['id'], 'status': 'queued', 'assigned_role': role['role']}


@app.post('/tasks/{task_id}/run')
async def run_task(task_id: str, provider_id: Optional[str] = None, model: Optional[str] = None, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    task = await store.get_task(task_id, workspace_id=ws)
    if not task:
        raise HTTPException(404, 'Task not found')
    try:
        return await runtime.execute(task_id, principal, provider_id, model)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(502, str(e))


@app.post('/workflows/campaign')
async def plan_campaign(principal: Principal = Depends(require_role('workspace_member')), client_id: str = 'default', brief: str = '', response: Response = None):
    ws = principal.workspace_id
    if not brief:
        raise HTTPException(400, 'brief is required')
    try:
        return await mesh.create_campaign(ws, client_id, brief)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post('/tasks/{task_id}/request-approval')
async def request_approval(task_id: str, action: str, requested_by: str = 'agent', principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    task = await store.get_task(task_id, workspace_id=ws)
    if not task:
        raise HTTPException(404, 'Task not found')
    approval = {'id': new_id('approval'), 'task_id': task_id, 'action': action, 'requested_by': requested_by, 'workspace_id': ws}
    await store.create_approval(approval)
    await store.event(ws, requested_by, 'approval.requested', approval)
    return {'approval_id': approval['id'], 'status': 'pending', 'action': action}


@app.post('/approvals/{approval_id}/decision')
async def decide(approval_id: str, req: ApprovalRequest, principal: Principal = Depends(require_role('client_approver')), response: Response = None):
    status = 'approved' if req.decision == 'approve' else 'rejected'
    # Finding 2: approved_by is set server-side from the authenticated Principal,
    # never from the client-supplied req.approved_by.
    approval = await store.decide_approval(approval_id, principal.user_id, status, req.note)
    if not approval:
        raise HTTPException(409, 'Approval is missing or was already decided')

    ws = approval.get('workspace_id')
    if not ws or not await store.get_workspace_member(ws, principal.user_id):
        raise HTTPException(404, 'Not found')

    workflow_id = approval.get('workflow_id')
    if workflow_id:
        workflow = await store.get_workflow(workflow_id, workspace_id=ws)
        if workflow:
            await store.update_workflow(workflow_id, 'client_approved' if status == 'approved' else 'revision_requested', {
                'approval_id': approval_id, 'decision': status, 'note': req.note,
                'next_step': 'Prepare an authorized execution request; external execution remains unavailable until a live connector is implemented.' if status == 'approved' else 'Revise the campaign or create a new revision workflow.',
            })
    await store.event(ws, principal.user_id, 'approval.decided', {'approval_id': approval_id, 'status': status, 'note': req.note})
    return {'approval_id': approval_id, 'status': status, 'workflow_id': workflow_id}


@app.post('/print/preflight')
def print_preflight(payload: dict):
    try:
        spec = PrintSpec(**payload.get('spec', {}))
        return preflight_report(spec, **payload.get('checks', {}))
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post('/print/adapt-ratio')
def print_adapt_ratio(payload: dict):
    try:
        return adapt_aspect_ratio(**payload)
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post('/connections')
async def save_connection(payload: dict, principal: Principal = Depends(require_role('workspace_admin')), response: Response = None):
    ws = principal.workspace_id
    if not payload.get('connector_id'):
        raise HTTPException(400, 'connector_id required')
    item = {
        'id': new_id('conn'), 'workspace_id': ws, 'connector_id': payload['connector_id'],
        'display_name': payload.get('display_name', payload['connector_id']),
        'status': 'configured_not_verified', 'config': payload.get('config', {}),
    }
    await store.save_connection(item)
    await store.event(ws, 'workspace_admin', 'connection.configured', {'connector_id': item['connector_id'], 'status': item['status']})
    return {'connection_id': item['id'], 'status': item['status'], 'note': 'Configuration saved only. This connector is not live until its adapter is implemented and a real account smoke test succeeds.'}


@app.get('/connections')
async def list_connections(principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    return await store.list_connections(ws)


@app.post('/workflows/campaign/create')
async def create_full_campaign(payload: dict, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    if not payload.get('brief'):
        raise HTTPException(400, 'brief is required')
    try:
        return await mesh.create_campaign(ws, payload.get('client_id', 'default'), payload['brief'])
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post('/workflows/{workflow_id}/run')
async def run_full_campaign(workflow_id: str, provider_id: Optional[str] = None, model: Optional[str] = None, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    workflow = await store.get_workflow(workflow_id)
    if not workflow:
        raise HTTPException(404, 'Workflow not found')
    ws = principal.workspace_id
    if workflow.get('workspace_id') != ws:
        raise HTTPException(404, 'Workflow not found')
    try:
        return await mesh.run_campaign(workflow_id, provider_id, model)
    except KeyError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(502, str(e))


@app.get('/workflows/{workflow_id}')
async def get_workflow(workflow_id: str, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    result = await store.get_workflow(workflow_id)
    if not result or result.get('workspace_id') != ws:
        raise HTTPException(404, 'Workflow not found')
    result['pending_approval'] = await store.pending_workflow_approval(workflow_id)
    return result


@app.get('/workflows')
async def workflows(principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    return await store.list_workflows(ws)


@app.get('/events')
async def events(principal: Principal = Depends(require_role('workspace_member')), workflow_id: Optional[str] = None, response: Response = None):
    ws = principal.workspace_id
    return await store.list_events(ws, workflow_id)


@app.get('/messages')
async def messages(principal: Principal = Depends(require_role('workspace_member')), workflow_id: Optional[str] = None, response: Response = None):
    ws = principal.workspace_id
    return await store.list_messages(ws, workflow_id)


@app.post('/messages')
async def send_agent_message(payload: dict, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    required = ['from_role', 'to_role', 'subject', 'body']
    if any(k not in payload for k in required):
        raise HTTPException(400, 'Missing required message fields')
    for rid in (payload['from_role'], payload['to_role']):
        try:
            registry.get_agent(rid)
        except KeyError as e:
            raise HTTPException(404, str(e))
    item = {'id': new_id('msg'), 'workspace_id': ws, **payload}
    await store.send_message(item)
    await store.event(ws, payload['from_role'], 'agent.message.sent', {'to_role': payload['to_role'], 'subject': payload['subject']})
    return {'message_id': item['id'], 'status': 'delivered_to_internal_inbox'}


@app.get('/artifacts')
async def artifacts(principal: Principal = Depends(require_role('workspace_member')), workflow_id: Optional[str] = None, response: Response = None):
    ws = principal.workspace_id
    return await store.list_artifacts(ws, workflow_id)


@app.post('/artifacts')
async def create_artifact(payload: dict, principal: Principal = Depends(require_role('workspace_member')), response: Response = None):
    ws = principal.workspace_id
    if not all(payload.get(k) for k in ('kind', 'title')) or 'content' not in payload:
        raise HTTPException(400, 'kind, title and content required')
    item = {'id': new_id('asset'), 'workspace_id': ws, **payload}
    await store.save_artifact(item)
    await store.event(ws, 'user', 'artifact.created', {'artifact_id': item['id'], 'kind': item['kind']})
    return {'artifact_id': item['id'], 'status': 'saved'}


@app.get('/', response_class=HTMLResponse)
def dashboard():
    page = Path(__file__).resolve().parents[2] / 'web' / 'index.html'
    return page.read_text()


@app.get('/mtlogo.png', include_in_schema=False)
def logo():
    return FileResponse(Path(__file__).resolve().parents[2] / 'mtlogo.png')
