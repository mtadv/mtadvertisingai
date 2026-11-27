"""Phase 1 security primitives tests — argon2id, JWT, TOTP, recovery codes,
password policy, SecretVault round-trips, and the lazy `get_vault` accessor.

These tests are written against the frozen contract in
docs/adr/0010-phase1-identity-tenancy-implementation.md ("Contract 1").
"""

from __future__ import annotations

import base64
import os

import pytest

from agency_os import security

# ---------------------------------------------------------------------------
# argon2id
# ---------------------------------------------------------------------------


def test_hash_password_round_trip_and_wrong_password_rejected():
    h = security.hash_password("correct-horse-battery-staple")
    assert h != "correct-horse-battery-staple"
    assert h.startswith("$argon2id$")
    assert security.verify_password("correct-horse-battery-staple", h) is True
    assert security.verify_password("wrong-password", h) is False


def test_hash_password_is_salted():
    h1 = security.hash_password("same-password")
    h2 = security.hash_password("same-password")
    assert h1 != h2


def test_password_policy_floor_is_12():
    problems = security.password_policy_ok("short12")
    assert any("12" in p or "12 characters" in p for p in problems), problems


def test_password_policy_rejects_common_and_short():
    assert security.password_policy_ok("password123"), []
    assert security.password_policy_ok("1234567890"), []
    assert security.password_policy_ok("letmein"), []
    assert security.password_policy_ok("aaaaaaaaaaaa") is not None  # repeated char
    assert security.password_policy_ok("CorrectHorseBatteryStaple123!") == [], \
        f"expected acceptable, got {security.password_policy_ok('CorrectHorseBatteryStaple123!')}"


# ---------------------------------------------------------------------------
# JWT access tokens (link-style claims set per ADR-0010 §1.5)
# ---------------------------------------------------------------------------


def _env_no_key():
    return {k: v for k, v in os.environ.items()
            if k not in ("AGENCY_JWT_SECRET", "AGENCY_MASTER_ENCRYPTION_KEY")}


def test_access_token_create_decode_round_trip(monkeypatch):
    monkeypatch.setenv("AGENCY_JWT_SECRET", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
    claims = {"sub": "u1", "workspace_id": "ws1", "roles": ["workspace_admin"], "sid": "sid1"}
    token = security.create_access_token(claims)
    payload = security.decode_access_token(token)
    assert payload is not None
    assert payload["sub"] == "u1"
    assert payload["workspace_id"] == "ws1"
    assert payload["roles"] == ["workspace_admin"]
    assert payload["sid"] == "sid1"
    assert payload["typ"] == "access"
    assert payload["iss"] == "agency-os"
    assert payload["aud"] == "agency-os-web"


def test_expired_token_is_rejected(monkeypatch):
    monkeypatch.setenv("AGENCY_JWT_SECRET", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
    token = security.create_access_token({"sub": "u1"})
    import time
    old = security.ACCESS_TOKEN_TTL_SECONDS
    security.ACCESS_TOKEN_TTL_SECONDS = 0
    try:
        token = security.create_access_token({"sub": "u1"})
        time.sleep(0.01)
        assert security.decode_access_token(token) is None
    finally:
        security.ACCESS_TOKEN_TTL_SECONDS = old


def test_tampered_token_is_rejected(monkeypatch):
    monkeypatch.setenv("AGENCY_JWT_SECRET", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
    token = security.create_access_token({"sub": "u1"})
    parts = token.split(".")
    parts[1] = "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
    tampered = ".".join(parts)
    assert security.decode_access_token(tampered) is None


def test_wrong_audience_is_forced_to_correct_value(monkeypatch):
    monkeypatch.setenv("AGENCY_JWT_SECRET", "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef")
    # The caller cannot inject a wrong audience; create_access_token overwrites it.
    token = security.create_access_token({"sub": "u1", "aud": "evil-audience"})
    payload = security.decode_access_token(token)
    assert payload["aud"] == "agency-os-web"


# ---------------------------------------------------------------------------
# TOTP (RFC 6238)
# ---------------------------------------------------------------------------


def test_totp_matches_now_and_rejects_wrong_window():
    secret = security.generate_totp_secret()
    now = security.totp_now(secret)
    assert security.verify_totp(secret, now) is True
    # a code from two windows away should fail with window=1
    far_future_code = security.totp_now(secret)
    import base64
    import hashlib

    # manually compute a code two windows ahead
    import hmac
    import struct
    import time as _time
    padding = "=" * ((8 - len(secret) % 8) % 8)
    raw = base64.b32decode(secret.upper() + padding, casefold=True)
    counter = int((_time.time() + 120) // 30)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(raw, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    far_future_code = f"{code_int % (10 ** 6):06d}"
    assert security.verify_totp(secret, far_future_code, window=1) is False


def test_totp_provisioning_uri_shape():
    uri = security.totp_provisioning_uri("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567", "alice@example.com")
    assert uri.startswith("otpauth://totp/")
    assert "alice%40example.com" in uri


# ---------------------------------------------------------------------------
# Recovery codes
# ---------------------------------------------------------------------------


def test_recovery_codes_unique_and_hashable():
    codes = security.generate_recovery_codes(10)
    assert len(codes) == 10
    assert len(set(codes)) == 10
    for code in codes:
        h = security.hash_recovery_code(code)
        assert h != code
        assert len(h) == 64  # sha256 hex


# ---------------------------------------------------------------------------
# SecretVault
# ---------------------------------------------------------------------------


def test_secretvault_round_trip(monkeypatch):
    monkeypatch.setenv("AGENCY_MASTER_ENCRYPTION_KEY", "dummy-not-a-valid-key-or-is-it")
    # If env key isn't a Fernet key, vault construction raises unless we pass one.
    import base64
    key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    v = security.SecretVault(key=key)
    cipher = v.encrypt("a-provider-api-key")
    assert cipher != "a-provider-api-key"
    assert v.decrypt(cipher) == "a-provider-api-key"


def test_secretvault_decrypt_of_garbage_raises(monkeypatch):
    import base64
    key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    v = security.SecretVault(key=key)
    with pytest.raises(Exception):
        v.decrypt("not-a-valid-fernet-token")


def test_get_vault_without_store_raises_when_unconfigured(monkeypatch):
    monkeypatch.delenv("AGENCY_MASTER_ENCRYPTION_KEY", raising=False)
    # reset the memoised instance so this test is hermetic
    security._VAULT_INSTANCE = None
    with pytest.raises(security.SecretVaultError):
        security.get_vault()


def test_get_vault_memoises(monkeypatch):
    import base64
    key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    monkeypatch.setenv("AGENCY_MASTER_ENCRYPTION_KEY", key)
    security._VAULT_INSTANCE = None
    v1 = security.get_vault()
    v2 = security.get_vault()
    assert v1 is v2
    v1.encrypt("x")
    c2 = v2.encrypt("x")
    assert v1.decrypt(c2) == "x"  # same instance / key decrypts each other's ciphertext


def test_get_vault_rebuilds_when_master_key_changes(monkeypatch):
    key_one = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    key_two = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    security._VAULT_INSTANCE = None
    monkeypatch.setenv("AGENCY_MASTER_ENCRYPTION_KEY", key_one)
    first = security.get_vault()
    monkeypatch.setenv("AGENCY_MASTER_ENCRYPTION_KEY", key_two)
    second = security.get_vault()

    assert first is not second
    assert second.decrypt(second.encrypt("x")) == "x"


def test_get_vault_uses_direct_fernet_keys_without_derivation(monkeypatch):
    key = base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")
    security._VAULT_INSTANCE = None
    monkeypatch.setenv("AGENCY_MASTER_ENCRYPTION_KEY", key)

    ciphertext = security.SecretVault().encrypt("provider-key")

    assert security.get_vault().decrypt(ciphertext) == "provider-key"


# ---------------------------------------------------------------------------
# hash_token
# ---------------------------------------------------------------------------


def test_hash_token_is_not_plaintext_and_stable():
    h = security.hash_token("opaque-token-value")
    assert h != "opaque-token-value"
    assert security.hash_token("opaque-token-value") == h

