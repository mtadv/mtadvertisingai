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

import pytest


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