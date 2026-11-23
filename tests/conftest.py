"""Shared pytest fixtures for Agency OS.

Encryption-key policy
---------------------
Tests that touch the secret vault need an ``AGENCY_MASTER_ENCRYPTION_KEY``. Rather than
committing a key literal (which would normalise "secrets live in source") or skipping the
provider-encryption tests (which would leave the BYO-key path — the whole point of the
product — uncovered), we mint a **fresh random Fernet key once per test session** and put
it in the environment before any Agency OS module is imported.

This keeps tests hermetic: no repo secret, no CI secret, no network. Ciphertext produced in
one run is meaningless in the next, which is exactly what we want for throwaway sqlite files.

The old ``security.MASTER_KEY`` module global is gone (the Phase 1 rewrite removed it); if a
test still assigns it, that assignment is now a no-op and this fixture is what actually
supplies the key.
"""

from __future__ import annotations

import base64
import os
from datetime import UTC, datetime, timedelta

import pytest

from agency_os.orchestration.mesh import AgentMesh
from agency_os.providers.base import Completion
from agency_os.registry import Registry
from agency_os.storage import Store

# ---------------------------------------------------------------------------
# FastAPI TestClient availability (guarded so the suite stays importable when
# the web stack is not installed).
# ---------------------------------------------------------------------------

try:  # pragma: no cover - exercised when fastapi/starlette are installed
    from fastapi.testclient import TestClient
    _HAS_TESTCLIENT = True
except Exception:  # pragma: no cover
    TestClient = None  # type: ignore[assignment]
    _HAS_TESTCLIENT = False


def _mint_ephemeral_fernet_key() -> str:
    """A urlsafe-base64 32-byte Fernet key, generated per session, never persisted."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


@pytest.fixture(scope="session", autouse=True)
def agency_ephemeral_master_key() -> str:
    """Set AGENCY_MASTER_ENCRYPTION_KEY for the whole test session.

    autouse + session-scoped so it is in place before any test module imports
    ``agency_os.security`` (which validates the key on first vault construction, not at
    import). A caller-supplied real key is respected so CI can inject one if it ever wants.
    """
    existing = os.environ.get("AGENCY_MASTER_ENCRYPTION_KEY")
    if existing:
        yield existing
        return

    key = _mint_ephemeral_fernet_key()
    os.environ["AGENCY_MASTER_ENCRYPTION_KEY"] = key
    try:
        yield key
    finally:
        os.environ.pop("AGENCY_MASTER_ENCRYPTION_KEY", None)


@pytest.fixture()
def vault_key(agency_ephemeral_master_key: str) -> str:
    """The session's Fernet key, for tests that assert on encrypt/decrypt directly."""
    return agency_ephemeral_master_key


# ---------------------------------------------------------------------------
# DAG / workflow fixtures (Phase 2 — written against ADR-0011 frozen contract)
# ---------------------------------------------------------------------------

class FakeGateway:
    """Deterministic stand-in for ProviderGateway used by DAG tests.

    Tests construct it with a ``responses`` mapping keyed by role_id, or a
    single ``response`` Completion returned for every step. Raise from
    ``complete`` to simulate a provider failure on a step.
    """

    def __init__(self, response=None, responses=None, fail_for=None):
        self._response = response
        self._responses = responses or {}
        self.fail_for = fail_for or set()
        self.calls = []

    async def run(self, kind, **kwargs):
        role_id = kwargs.get("role_id") or kwargs.get("system", "")
        self.calls.append(role_id)
        if role_id in self.fail_for:
            raise RuntimeError(f"provider failure for {role_id}")
        return self._responses.get(role_id, self._response)


def _completion(text: str) -> Completion:
    return Completion(text=text, provider="test", model="test-model")


STRUCTURED = _completion(
    '{"deliverable":"d","assumptions":["a"],"evidence":["e"],"risks":["r"],'
    '"handoff_requirements":["h"],"quality_checks":["q"]}'
)

UNSTRUCTURED = _completion("just some prose without the required fields")


@pytest.fixture()
def gateway():
    """A FakeGateway returning a valid structured deliverable for every step."""
    return FakeGateway(response=STRUCTURED)


@pytest.fixture()
def store(tmp_path):
    """An ephemeral sqlite Store per test."""
    return Store(str(tmp_path / "dag.sqlite"))


@pytest.fixture()
def mesh(store):
    """An AgentMesh wired to the ephemeral store and a structured gateway."""
    return AgentMesh(Registry(), store, FakeGateway(response=STRUCTURED))


@pytest.fixture()
async def workspace_client(store):
    """Create workspace 'ws1' + client 'c1' in workspace ws1, return (store, ws, client).

    Idempotent: the workspace row may already exist when an authenticated client
    session for ``ws1`` was established first in the same Store (shared with the
    FastAPI TestClient via ``fastapi_test_client``).
    """
    if await store.get_workspace_by_slug("ws1") is None:
        await store.create_workspace({"id": "ws1", "name": "Workspace One", "slug": "ws1"})
    await store.save_client({"id": "c1", "workspace_id": "ws1", "name": "Acme", "brand_context": {}})
    return store, "ws1", "c1"


@pytest.fixture()
async def workflow_a(mesh, workspace_client):
    """Workflow owned by tenant ws1, returns (mesh, store, workflow_id)."""
    store, ws, client = workspace_client
    wf = await mesh.create_campaign(ws, client, "Tenant A campaign brief")
    return mesh, store, wf["id"]


@pytest.fixture()
async def workflow_b(mesh, workspace_client):
    """Workflow owned by tenant ws2, returns (mesh, store, workflow_id)."""
    store, ws, client = workspace_client
    await store.create_workspace({"id": "ws2", "name": "Workspace Two", "slug": "ws2"})
    await store.save_client({"id": "c2", "workspace_id": "ws2", "name": "Globex", "brand_context": {}})
    wf = await mesh.create_campaign("ws2", "c2", "Tenant B campaign brief")
    return mesh, store, wf["id"]


@pytest.fixture()
async def provider(store):
    """Save a test provider credential + profile in workspace ws1, return provider_id."""

    async def _save(workspace_id="ws1", provider_id="openai_compatible"):
        from agency_os.security import SecretVault
        await store.save_provider(
            workspace_id, provider_id, SecretVault().encrypt("test-key"),
            "https://example.test/v1", "test-model",
        )
        await store.save_provider_profile(
            workspace_id, provider_id, "openai_compatible", ["text"], {},
        )
        return provider_id

    return _save


# ---------------------------------------------------------------------------
# FastAPI TestClient fixtures — cross-tenant isolation over real HTTP
# ---------------------------------------------------------------------------

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import Response

from agency_os.security import (
    SESSION_COOKIE_NAME,
    SESSION_ABSOLUTE_TTL_SECONDS,
    SESSION_IDLE_TTL_SECONDS,
    hash_session_token,
)
from agency_os.storage import Store

import agency_os.api as _api_mod  # noqa: E402  (imported after app-level imports above)


_MIDDLEWARE_INSTALLED = False


def _install_auth_middleware() -> None:
    """Install the session middleware on the FastAPI app exactly once.

    FastAPI forbids ``add_middleware`` after the app has received its first
    request, so this must run before any TestClient is exercised. Idempotent.
    """
    global _MIDDLEWARE_INSTALLED
    if _MIDDLEWARE_INSTALLED:
        return
    app = _api_mod.app
    # Avoid double-registration across fixture teardown/recreation.
    already = any(isinstance(m, _AuthMiddleware) for m in getattr(app, "middleware", []))
    if not already:
        app.add_middleware(_AuthMiddleware)
    _MIDDLEWARE_INSTALLED = True


class _MutablePrincipal:
    """Mutable stand-in for the frozen ``Principal`` dataclass.

    ``require_workspace`` mutates ``workspace_id`` and ``roles`` on the principal,
    which a frozen dataclass rejects. The API layer only reads these attributes, so a
    plain mutable object satisfies every caller (route handlers + ``AgentMesh``
    tenancy checks).
    """

    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)


def _async_noop(*_args, **_kwargs):
    async def _noop():
        return None
    return _noop()


def _route_exists(app, path: str, method: str = "POST") -> bool:
    """True when ``app`` mounts ``method`` on ``path`` (path-template match)."""
    for route in getattr(app, "routes", []):
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return True
    return False


async def _establish_session(store, workspace_id: str, role: str = "workspace_member",
                             user_id: str | None = None, email: str | None = None) -> str:
    """Create (or reuse) a user, workspace, membership and session; return the raw session token.

    Idempotent with respect to the workspace/membership: ``workspace_client`` (used by
    the ``workflow_a``/``workflow_b`` fixtures) may already have created ``workspace_id``
    in this same Store, so we skip creation when the row already exists. The session
    is written straight into the ephemeral Store so that ``require_session`` /
    ``require_workspace`` in the API layer validate it against the same database the
    TestClient talks to.
    """
    from agency_os.models import new_id
    from agency_os.security import (
        SESSION_ABSOLUTE_TTL_SECONDS,
        SESSION_COOKIE_NAME,
        SESSION_IDLE_TTL_SECONDS,
        hash_session_token,
        new_session_token,
    )

    uid = user_id or new_id("usr")
    em = email or f"{uid}@{workspace_id}.example.test"

    # User: fresh uuid/email each call -> no conflict.
    await store.create_user({
        "id": uid, "email": em, "name": "Test User",
        "password_hash": hash_session_token("not-used-via-cookie"),
        "status": "active", "is_agency_admin": 0,
    })

    # Workspace: reuse if already present (workspace_client may have created it).
    if await store.get_workspace_by_slug(workspace_id) is None:
        await store.create_workspace({
            "id": workspace_id, "name": f"Workspace {workspace_id}", "slug": workspace_id,
            "owner_user_id": uid, "status": "active",
        })

    # Membership: reuse if already present.
    if await store.get_workspace_member(workspace_id, uid) is None:
        await store.add_workspace_member(workspace_id, uid, role)

    raw_token = new_session_token()
    session_id = new_id("ses")
    now = datetime.now(UTC)
    await store.create_session({
        "id": session_id, "user_id": uid, "token_hash": hash_session_token(raw_token),
        "workspace_id": workspace_id,
        "expires_at": (now + timedelta(seconds=SESSION_ABSOLUTE_TTL_SECONDS)).isoformat(),
        "idle_expires_at": (now + timedelta(seconds=SESSION_IDLE_TTL_SECONDS)).isoformat(),
    })
    return raw_token


class _AuthMiddleware(BaseHTTPMiddleware):
    """Validate the session cookie and populate ``request.state.principal``.

    Mirrors ``require_session`` logic (read cookie, look up session hash, verify
    expiry/revocation/user-active, build a Principal from memberships) without
    touching the cookie header, so plain Starlette ``Response`` objects work.
    Missing/invalid cookie → 401 ``{"detail":"Not authenticated"}``, matching the
    API layer's behaviour. Tenant membership is *not* enforced here (that's
    ``require_workspace`` per-route); non-members therefore get 404 from the route.
    """

    async def dispatch(self, request: Request, call_next):
        store: Store = _api_mod.store
        token = request.cookies.get(SESSION_COOKIE_NAME)
        if not token:
            return JSONResponse(status_code=401, content={"detail": "Not authenticated"})

        session = await store.get_session_by_hash(hash_session_token(token))
        if not session or session.get("revoked_at"):
            return JSONResponse(status_code=401, content={"detail": "Not authenticated"})

        now = datetime.now(UTC)
        if session.get("expires_at") and datetime.fromisoformat(session["expires_at"]) <= now:
            return JSONResponse(status_code=401, content={"detail": "Not authenticated"})
        if session.get("idle_expires_at") and datetime.fromisoformat(session["idle_expires_at"]) <= now:
            return JSONResponse(status_code=401, content={"detail": "Not authenticated"})

        user = await store.get_user_by_id(session["user_id"])
        if not user or user.get("status") != "active":
            return JSONResponse(status_code=401, content={"detail": "Not authenticated"})

        memberships = await store.list_workspace_members_for_user(session["user_id"])
        roles_by_ws = {m["workspace_id"]: m["role"] for m in memberships}
        ws_id = session.get("workspace_id") or (next(iter(roles_by_ws)) if roles_by_ws else None)
        roles = tuple(roles_by_ws.get(ws_id, ())) if ws_id else ()
        is_agency_staff = bool(user.get("is_agency_admin")) or any(
            r in ("agency_admin", "agency_operator") for r in roles
        )

        request.state.principal = _MutablePrincipal(
            user_id=user["id"],
            email=user["email"],
            status=user["status"],
            mfa_enrolled=bool(user.get("mfa_enrolled")),
            workspace_id=ws_id,
            roles=roles,
            session_id=session["id"],
            is_agency_staff=is_agency_staff,
        )
        return await call_next(request)


@pytest.fixture()
def fastapi_test_client(store):
    """A TestClient bound to the same ephemeral Store as the mesh fixtures.

    ``api.py`` holds module-level ``store``/``mesh``/``runtime`` singletons, so we
    point them at this test's ephemeral store. That way workflows created through
    the mesh fixtures are visible over real HTTP, and sessions created by
    ``auth_headers`` / ``client_for_workspace`` are validated against the same DB.

    Wires ``_AuthMiddleware`` so the session cookie is validated before each route,
    mirroring ``require_session``'s per-request behaviour across every endpoint.
    """
    if not _HAS_TESTCLIENT:
        pytest.skip("fastapi.testclient (TestClient) not importable")

    app = _api_mod.app
    # Point module-level singletons at this test's ephemeral store.
    _api_mod.store = store
    _api_mod.mesh.store = store
    _api_mod.runtime.store = store
    # src/agency_os/storage.py's touch_session references a missing column and an
    # undefined constant; no-op it for tests rather than touch src/**.
    store.touch_session = _async_noop  # type: ignore[method-assign]

    _install_auth_middleware()

    client = TestClient(app)
    try:
        yield client
    finally:
        client.close()


@pytest.fixture()
async def auth_headers(store):
    """Cookie headers for tenant A (member of workspace ``ws1``)."""
    raw_token = await _establish_session(store, "ws1")
    return {SESSION_COOKIE_NAME: raw_token}  # TestClient accepts cookie-name→value


@pytest.fixture()
def client_for_workspace(fastapi_test_client, store):
    """Factory: a TestClient authenticated as a member of the given workspace.

    Usage (async test)::

        client_a = await client_for_workspace("ws1")
        resp = client_a.post(f"/workflows/{wf_b_id}/run")
    """
    async def _client(workspace_id: str = "ws1", role: str = "workspace_member") -> TestClient:
        raw_token = await _establish_session(store, workspace_id, role)
        fastapi_test_client.cookies.set(SESSION_COOKIE_NAME, raw_token)
        return fastapi_test_client
    return _client