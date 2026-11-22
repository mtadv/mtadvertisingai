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

import asyncio
import base64
import os

import pytest

from agency_os.orchestration.mesh import AgentMesh
from agency_os.providers.base import Completion
from agency_os.registry import Registry
from agency_os.storage import Store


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
    """Create workspace 'ws1' + client 'c1' in workspace ws1, return (store, ws, client)."""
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