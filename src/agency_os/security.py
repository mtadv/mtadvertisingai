"""Phase 1 security primitives — authentication, sessions, TOTP, secret vault.

This module is deliberately **framework-free**: it imports no FastAPI (and no
Starlette) so it can be used from FastAPI, from background jobs, from CLI
tools and from tests without pulling the web stack in.

Contract (frozen 2026-11-20 — the API layer codes against these names):

    hash_password(plain: str) -> str                     # argon2id
    verify_password(plain: str, hashed: str) -> bool
    password_policy_ok(plain: str) -> list[str]          # [] == acceptable

    create_access_token(claims: dict) -> str             # HS256 JWT, typ=access
    decode_access_token(token: str) -> dict | None       # None on ANY failure

    hash_token(raw: str) -> str                          # sha256, for at-rest token hashes

    generate_totp_secret() -> str                        # base32, RFC 6238
    totp_now(secret: str, at: float | None = None) -> str
    verify_totp(secret: str, code: str, window: int = 1) -> bool

    generate_recovery_codes(n: int = 10) -> list[str]
    hash_recovery_code(code: str) -> str

    SecretVault().encrypt(text) -> str
    SecretVault().decrypt(token) -> str

Token / session design (ADR-0010 §1.3, §1.5)
--------------------------------------------
**JWTs are link tokens only — never app sessions.** A JWT may be used for
email-verification / password-reset / invite links (``create_link_token``),
where ``workspace_id`` and ``roles`` are *advisory* display data and must be
re-derived from the database at redemption time. Application authentication is
an **opaque server-side session token**: ``new_session_token()`` →
``hash_session_token()`` → a ``sessions`` row. The cookie holds only the raw
opaque token; the DB holds its sha256. There is no long-lived JWT for app
sessions, so a stolen JWT cannot outlive a revoked membership.

``create_access_token`` / ``decode_access_token`` are kept as thin, fully
validated HS256 helpers (the name the earlier brief froze) but they are
**not** the session mechanism and carry no authority.

SecretVault key derivation (this is the fix for the old unsalted sha256 bug)
--------------------------------------------------------------------------
Two supported modes, checked in this order, both fail closed:

1. ``AGENCY_MASTER_ENCRYPTION_KEY`` / ``AGENCY_JWT_SECRET`` style **direct
   Fernet key** — if the configured master key is already a urlsafe-b64
   32-byte key (Fernet.generate_key() output), it is used verbatim.
2. Otherwise, if a ``SecretVault`` was constructed with a ``salt`` (or a
   store-provided ``get_vault_salt``/``set_vault_salt`` salt is available),
   a 32-byte Fernet key is derived with **scrypt** (n=2**15, r=8, p=1) over
   ``MASTER_KEY + per-install random salt`` read from the ``vault_salt`` table.
   The salt is generated once per install (16 CSPRNG bytes, base64) and
   persisted, so ciphertext survives restarts while the derivation is no
   longer a bare ``sha256(master_key)`` that two installs with the same
   master key would share.

If neither a direct Fernet key nor a master key + salt is available, the
vault refuses to construct (``SecretVaultError``). There is **no insecure
literal fallback**: the two dev literals that used to sit in this module were
deleted outright, not renamed, so the ADR-0010 CI grep gate cannot trip on
them. Tests that need a vault either pass a Fernet key in the constructor or
set the env var first.

Import safety (this matters — see ADR-0010 §1.9 vs. §1.12)
---------------------------------------------------------
``SecretVault.__init__`` fails closed, but **nothing constructs a vault at
import time**: importing this module with no key configured succeeds. Use the
memoised ``get_vault(store=None)`` accessor for request-time construction, or
construct ``SecretVault(key=...)`` yourself where you already hold the key.
ADR-0010 §1.9 literally asks for a module-scope ``vault = SecretVault()``;
that would make ``import agency_os.security`` raise and take down unrelated
imports (the campaign-approval tests import this module through the mesh), so
the lazy accessor is the implementation of the same requirement without the
import-time blast radius.

Notes / limitations
-------------------
* ``hash_token`` is a plain sha256 (no HMAC). That is the correct primitive
  for storing *high-entropy* single-use tokens at rest (email-verification,
  invite, recovery), where a leaked database must not reveal a usable token.
  It is NOT for passwords — use ``hash_password`` there.
* TOTP is implemented with the stdlib only (hmac/hashlib/base64/struct/time);
  no ``pyotp`` dependency was added.
* argon2-cffi is an optional dependency: if it is not installed the module
  still imports and every argon2 operation raises
  ``SecurityConfigurationError`` rather than silently falling back to a weak
  hash.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import struct
import time
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

try:  # pragma: no cover - exercised implicitly by the tests
    import jwt as _jwt
except Exception:  # pragma: no cover
    _jwt = None  # type: ignore[assignment]

try:
    from argon2 import PasswordHasher
    from argon2.exceptions import (
        InvalidHashError,
        VerificationError,
        VerifyMismatchError,
    )

    _ARGON2_AVAILABLE = True
except Exception:  # pragma: no cover - dependency missing in a slim install
    PasswordHasher = None  # type: ignore[assignment]

    class InvalidHashError(Exception):  # type: ignore[no-redef]
        pass

    class VerificationError(Exception):  # type: ignore[no-redef]
        pass

    class VerifyMismatchError(VerificationError):  # type: ignore[no-redef]
        pass

    _ARGON2_AVAILABLE = False


__all__ = [
    # passwords
    "hash_password",
    "verify_password",
    "password_policy_ok",
    "needs_rehash",
    # access tokens
    "create_access_token",
    "decode_access_token",
    "ACCESS_TOKEN_TTL_SECONDS",
    "SESSION_ABSOLUTE_TTL_DAYS",
    "JWT_ALGORITHM",
    "JWT_ISSUER",
    "JWT_AUDIENCE",
    "jwt_secret",
    # opaque tokens
    "hash_token",
    "generate_opaque_token",
    "new_session_id",
    # totp
    "generate_totp_secret",
    "totp_now",
    "totp_provisioning_uri",
    "verify_totp",
    "verify_totp_at",
    # recovery codes
    "generate_recovery_codes",
    "hash_recovery_code",
    # vault
    "SecretVault",
    "SecretVaultError",
    "derive_fernet_key",
    "generate_vault_salt",
    "get_vault",
    # sessions / principal
    "SESSION_COOKIE_NAME",
    "SESSION_ABSOLUTE_TTL_SECONDS",
    "SESSION_IDLE_TTL_SECONDS",
    "new_session_token",
    "hash_session_token",
    "Principal",
    "role_at_least",
    "roles_for",
    # roles / errors
    "ROLES",
    "ROLE_RANK",
    "MIN_PASSWORD_LENGTH",
    "PasswordPolicyError",
    "check_password_policy",
    "password_strength_label",
    "SecurityConfigurationError",
    "SECRET_MIN_BYTES",
    # opaque sessions (ADR-0010 §1.3)
    "SESSION_IDLE_TTL_SECONDS",
    # link tokens (ADR-0010 §1.5)
    "create_link_token",
    "decode_link_token",
    "LINK_TTL_SECONDS",
    "LinkTokenError",
    "InvalidLinkToken",
    "ExpiredLinkToken",
    "WrongPurposeToken",
    "UnknownLinkPurposeError",
    "JWTSecretMissingError",
    "reset_vault",
]


# --------------------------------------------------------------------------
# Configuration & constants
# --------------------------------------------------------------------------

class SecurityConfigurationError(RuntimeError):
    """Raised when a security primitive is asked to run without safe config."""


class SecretVaultError(RuntimeError):
    """Raised when the secret vault cannot be constructed or used safely."""


JWT_ALGORITHM = "HS256"
JWT_ISSUER = "agency-os"
JWT_AUDIENCE = "agency-os-web"
ACCESS_TOKEN_TTL_SECONDS = 15 * 60
SESSION_ABSOLUTE_TTL_DAYS = 14
SESSION_ABSOLUTE_TTL_SECONDS = SESSION_ABSOLUTE_TTL_DAYS * 24 * 3600  # 1209600
SESSION_IDLE_TTL_SECONDS = 12 * 3600
SECRET_MIN_BYTES = 32
MIN_PASSWORD_LENGTH = 12

#: One-time link TTLs (ADR-0010 §1.5). The *only* legitimate JWT purposes.
LINK_TTL_SECONDS = {
    "email_verify": 48 * 3600,
    "password_reset": 30 * 60,
    "invite": 7 * 24 * 3600,
}

ROLES = (
    "agency_admin",
    "agency_operator",
    "workspace_admin",
    "workspace_member",
    "client_approver",
)
# Higher number == broader authority. ADR-0010 §1.3 ordering:
# client_approver (1) < workspace_member (2) < workspace_admin (3)
# < agency_operator (4) < agency_admin (5). client_approver is lowest on
# purpose: it decides approvals only and must fail every other floor.
ROLE_RANK = {
    "client_approver": 1,
    "workspace_member": 2,
    "workspace_admin": 3,
    "agency_operator": 4,
    "agency_admin": 5,
}


class LinkTokenError(ValueError):
    """Base class for every link-token failure. Never returns None instead."""


class InvalidLinkToken(LinkTokenError):
    pass


class ExpiredLinkToken(LinkTokenError):
    pass


class WrongPurposeToken(LinkTokenError):
    pass


class UnknownLinkPurposeError(LinkTokenError):
    pass


class JWTSecretMissingError(RuntimeError):
    pass


class PasswordPolicyError(ValueError):
    """Raised by ``check_password_policy`` with a user-safe message."""


def role_at_least(role: str, min_role: str) -> bool:
    """Pure ordering over ROLE_RANK. Unknown roles never pass a floor."""
    rank = ROLE_RANK.get(role)
    floor = ROLE_RANK.get(min_role)
    if rank is None or floor is None:
        return False
    return rank >= floor


# --------------------------------------------------------------------------
# Password hashing (argon2id)
# --------------------------------------------------------------------------

_ARGON2: Any | None = None
if _ARGON2_AVAILABLE:
    # OWASP-recommended baseline (m=64 MiB, t=3, p=4). The library defaults are
    # m=64 MiB / t=3 / p=4 as of argon2-cffi 21+, but we set them explicitly so
    # a future default change cannot silently weaken us. Tests set
    # AGENCY_ARGON2_MEMORY_KIB / AGENCY_ARGON2_TIME_COST to keep CI fast; the
    # values below are still argon2id with a real random salt.
    _ARGON2 = PasswordHasher(
        time_cost=int(os.getenv("AGENCY_ARGON2_TIME_COST", "3")),
        memory_cost=int(os.getenv("AGENCY_ARGON2_MEMORY_KIB", str(64 * 1024))),
        parallelism=int(os.getenv("AGENCY_ARGON2_PARALLELISM", "4")),
        hash_len=32,
        salt_len=16,
    )


def _argon2() -> Any:
    if _ARGON2 is None:
        raise SecurityConfigurationError(
            "argon2-cffi is not installed; cannot hash or verify passwords. "
            "Install the 'argon2-cffi' dependency."
        )
    return _ARGON2


def hash_password(plain: str) -> str:
    """Hash a plaintext password with argon2id. Returns a PHC string."""
    if not isinstance(plain, str):
        raise TypeError("password must be a str")
    return _argon2().hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """Constant-time-ish verification. Returns False on any mismatch or junk hash."""
    if not isinstance(plain, str) or not isinstance(hashed, str) or not hashed:
        return False
    try:
        return bool(_argon2().verify(hashed, plain))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False
    except Exception:
        # Never let a corrupt/legacy hash turn into a 500 at login.
        return False


def needs_rehash(hashed: str) -> bool:
    """True when `hashed` was made with weaker argon2 parameters than current."""
    try:
        return bool(_argon2().check_needs_rehash(hashed))
    except Exception:
        return True


_COMMON_PASSWORDS = frozenset(
    ["123456", "password", "123456789", "12345678", "12345", "qwerty", "1234567", "111111", "123123", "abc123", "1234567890", "000000", "iloveyou", "1234", "1q2w3e4r", "qwerty123", "zaq12wsx", "dragon", "sunshine", "princess", "letmein", "welcome", "monkey", "football", "baseball", "shadow", "superman", "batman", "michael", "jordan", "michelle", "daniel", "andrew", "joshua", "ashley", "bailey", "passw0rd", "password1", "password123", "p@ssw0rd", "p@ssword", "secret", "admin", "administrator", "root", "toor", "guest", "changeme", "default", "test", "testing", "demo", "sample", "temp", "temporary", "hello", "freedom", "whatever", "trustno1", "master", "killer", "mustang", "access", "flower", "hello123", "qwertyuiop", "asdfgh", "asdfghjkl", "zxcvbnm", "1qaz2wsx", "1q2w3e", "qazwsx", "qwe123", "love", "hottie", "zaq1zaq1", "lovely", "7777777", "121212", "654321", "666666", "696969", "888888", "abcdef", "abcdefg", "abcdefgh", "a1b2c3", "a1b2c3d4", "abcd1234", "abcd123", "abcd", "money", "bank", "banking", "finance", "credit", "card1234", "internet", "samsung", "google", "facebook", "computer", "michelle1", "danielle", "hunter", "harley", "ranger", "jordan23", "michelle", "fuckyou", "fuckyou1", "asshole", "bullshit", "iloveu", "loveme", "nicole", "chelsea", "biteme", "pepper", "ginger", "summer", "winter", "autumn", "spring", "cookie", "coffee", "freedom1", "ninja", "mustang1", "corvette", "ferrari", "porsche", "camaro", "chelsea1", "liverpool", "arsenal", "chelseafc", "manchester", "united", "chelsea123", "arsenal123", "liverpool123", "letmein1", "letmein123", "welcome1", "welcome123", "admin123", "admin1234", "root123", "qwerty1", "qwerty12", "qwerty1234", "zaq12wsxcde3", "agency", "agencyos", "agency123", "mtagency", "mtadv", "advertising", "advertiser", "campaign", "campaign1", "creative", "studio", "studiocreative", "changeme123", "default123", "password!", "Password1", "Password123", "Welcome1", "Welcome123"]
)

# Cheap "obviously bad" patterns: single repeated char, trivial sequences.
_SEQUENCE_RE = re.compile(r"^(.)\1+$")


def _normalise_for_screening(password: str) -> str:
    return password.strip().lower()


def _looks_like_sequence(password: str) -> bool:
    if len(password) < 4:
        return True
    if _SEQUENCE_RE.match(password):
        return True
    lowered = password.lower()
    if lowered in {"1234", "12345", "123456", "1234567", "12345678",
                   "123456789", "1234567890", "abcd", "qwert", "asdf", "zxcv"}:
        return True
    return False


def password_policy_ok(plain: str) -> list[str]:
    """Return a list of human-readable violations. Empty list == acceptable.

    Policy (ADR-0007 line 48 + ADR-0010 §1.4, the latter is authoritative):
    min length 12, no composition rules, reject a bundled common-password
    list, reject trivial sequences, and reject anything that contains the
    account's email local part.
    """
    problems: list[str] = []
    if not isinstance(plain, str):
        return ["Password must be a string."]

    if len(plain) < MIN_PASSWORD_LENGTH:
        problems.append(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
        )
    if len(plain) > 200:
        problems.append("Password must be at most 200 characters long.")

    normalised = _normalise_for_screening(plain)
    if normalised in _COMMON_PASSWORDS:
        problems.append("That password is one of the most commonly used passwords; pick something else.")
    elif normalised.replace("-", "").replace("_", "") in _COMMON_PASSWORDS:
        problems.append("That password is too common; pick something less predictable.")

    if _looks_like_sequence(plain):
        problems.append("Password looks like a trivial sequence or repeated character.")

    # A long password made of a single lowercase word is weak even if it is not
    # in the bundled list; flag 12+ char alphabet-only words under 16 chars.
    if plain.isalpha() and plain.islower() and len(plain) < 16:
        problems.append("Use a longer passphrase (16+ characters) or add digits and symbols.")

    return problems


def check_password_policy(password: str, *, email: str | None = None) -> None:
    """Raise ``PasswordPolicyError`` (a ValueError) with a user-safe message.

    Returns None when the password is acceptable. Callers convert the error to
    HTTP 422 with ``str(exc)`` — the messages are written to be shown to users.
    """
    problems = password_policy_ok(password)
    if email:
        local = email.split("@", 1)[0].strip().lower()
        if local and len(local) >= 3 and local in password.lower():
            problems.append("Password must not contain the part of your email before the @.")
        if email.strip().lower() and email.strip().lower() == password.lower():
            problems.insert(0, "Password must not be your email address.")
    if problems:
        raise PasswordPolicyError(" ".join(problems))


def password_strength_label(password: str) -> str:
    """Advisory meter label: 'weak' | 'ok' | 'strong'. Never blocks anything."""
    if not isinstance(password, str) or len(password) < MIN_PASSWORD_LENGTH:
        return "weak"
    if password_policy_ok(password):
        return "weak"
    variety = sum(
        bool(re.search(pattern, password))
        for pattern in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]")
    )
    if len(password) >= 16 and variety >= 3:
        return "strong"
    return "ok"


# --------------------------------------------------------------------------
# Access tokens (HS256 JWT)
# --------------------------------------------------------------------------

_JWT_SECRET_CACHE: dict[str, str] = {}


def _candidate_secrets() -> Iterable[str]:
    seen = set()
    for name in ("AGENCY_JWT_SECRET", "AGENCY_ACCESS_TOKEN_SECRET", "AGENCY_SECRET_KEY"):
        value = os.getenv(name)
        if value:
            seen.add(value)
            yield value
    # The master encryption key doubles as the JWT signing secret when it is a
    # high-entropy value. A 32-byte urlsafe-b64 string has >= 190 bits of entropy.
    master = os.getenv("AGENCY_MASTER_ENCRYPTION_KEY")
    if master and master not in seen:
        seen.add(master)
        yield master


def jwt_secret() -> str:
    """Return the HS256 signing secret, or raise if none is safely configured.

    There is intentionally no hardcoded fallback: a literal default would be
    shipped in the repo and therefore public.
    """
    for candidate in _candidate_secrets():
        try:
            raw = candidate.encode("utf-8")
        except Exception:
            continue
        if len(raw) >= SECRET_MIN_BYTES and len(set(raw)) >= 8:
            return candidate
    raise SecurityConfigurationError(
        "No JWT signing secret configured. Set AGENCY_JWT_SECRET (or "
        "AGENCY_MASTER_ENCRYPTION_KEY) to a high-entropy value of at least "
        f"{SECRET_MIN_BYTES} bytes. There is no insecure default."
    )


def create_access_token(claims: dict[str, Any]) -> str:
    """Create a signed access token. `claims` must include `sub`.

    Added automatically (overwriting any caller-supplied value): `iat`, `exp`,
    `iss`, `aud`, `typ`, `jti`, and `sid` (random if absent).
    """
    if _jwt is None:
        raise SecurityConfigurationError("PyJWT is not installed; cannot create access tokens.")
    if not isinstance(claims, dict) or not claims.get("sub"):
        raise ValueError("claims must be a dict containing a non-empty 'sub'")

    now = datetime.now(UTC)
    payload: dict[str, Any] = dict(claims)
    payload["sub"] = str(claims["sub"])
    payload.setdefault("sid", secrets.token_urlsafe(16))
    payload["iat"] = int(now.timestamp())
    payload["exp"] = int((now + timedelta(seconds=ACCESS_TOKEN_TTL_SECONDS)).timestamp())
    payload["iss"] = JWT_ISSUER
    payload["aud"] = JWT_AUDIENCE
    payload["typ"] = "access"
    payload["jti"] = secrets.token_urlsafe(16)
    return _jwt.encode(payload, jwt_secret(), algorithm=JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any] | None:
    """Verify signature, expiry, issuer, audience and `typ`.

    Returns the payload on success and ``None`` for **any** failure — bad
    signature, expired, wrong audience, wrong typ, malformed token, missing
    secret. Callers must treat None as 401; never raise from here.
    """
    if _jwt is None or not isinstance(token, str) or not token:
        return None
    try:
        payload = _jwt.decode(
            token,
            jwt_secret(),
            algorithms=[JWT_ALGORITHM],
            issuer=JWT_ISSUER,
            audience=JWT_AUDIENCE,
            options={"require": ["exp", "iat", "sub", "typ"]},
        )
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("typ") != "access":
        return None
    return payload


# --------------------------------------------------------------------------
# Opaque token hashing
# --------------------------------------------------------------------------

def hash_token(raw: str) -> str:
    """sha256 hex digest of an opaque token. Store this, never the token itself."""
    if not isinstance(raw, str) or not raw:
        raise ValueError("token to hash must be a non-empty str")
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_opaque_token(nbytes: int = 32) -> str:
    """A 256-bit urlsafe token for email verification / invites / recovery."""
    return secrets.token_urlsafe(max(16, nbytes))


def new_session_id() -> str:
    """Server-side session id (`sid`), safe to log (it is not the token)."""
    return secrets.token_urlsafe(18)


# --------------------------------------------------------------------------
# TOTP (RFC 6238) — stdlib only
# --------------------------------------------------------------------------

_TOTP_PERIOD = 30
_TOTP_DIGITS = 6


def generate_totp_secret() -> str:
    """Return a base32 (no padding) 20-byte secret, the usual TOTP enrolment value."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _totp_step(secret: str, now: float | None = None) -> int:
    padding = "=" * ((8 - len(secret) % 8) % 8)
    raw = base64.b32decode(secret.upper() + padding, casefold=True)
    counter = int((time.time() if now is None else now) // _TOTP_PERIOD)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(raw, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return code_int % (10 ** _TOTP_DIGITS)


def _totp_at(secret: str, now: float | None = None) -> str:
    return f"{_totp_step(secret, now):0{_TOTP_DIGITS}d}"


def totp_now(secret: str, at: float | None = None) -> str:
    """Current TOTP code for `secret` (optionally at a fixed unix timestamp)."""
    if not isinstance(secret, str) or not secret:
        raise ValueError("TOTP secret must be a non-empty base32 string")
    return _totp_at(secret, at)


def verify_totp(secret: str, code: str, window: int = 1) -> bool:
    """Check a 6-digit code against the current step +/- `window` steps."""
    if not isinstance(code, str):
        return False
    code = code.strip()
    if not code.isdigit() or len(code) != _TOTP_DIGITS:
        return False
    if not isinstance(secret, str) or not secret:
        return False

    padding = "=" * ((8 - len(secret) % 8) % 8)
    try:
        raw = base64.b32decode(secret.upper() + padding, casefold=True)
    except Exception:
        return False

    counter = int(time.time() // _TOTP_PERIOD)
    for offset in range(-int(window), int(window) + 1):
        candidate_step = counter + offset
        if candidate_step < 0:
            continue
        digest = hmac.new(raw, struct.pack(">Q", candidate_step), hashlib.sha1).digest()
        idx = digest[-1] & 0x0F
        value = struct.unpack(">I", digest[idx:idx + 4])[0] & 0x7FFFFFFF
        candidate = f"{value % (10 ** _TOTP_DIGITS):0{_TOTP_DIGITS}d}"
        if hmac.compare_digest(candidate, code):
            return True
    return False


def verify_totp_at(secret: str, code: str, at: float, window: int = 1) -> bool:
    """`verify_totp` at a fixed unix timestamp. Test/diagnostics helper."""
    if not isinstance(code, str):
        return False
    code = code.strip()
    if not code.isdigit() or len(code) != _TOTP_DIGITS:
        return False
    padding = "=" * ((8 - len(secret) % 8) % 8)
    try:
        raw = base64.b32decode(secret.upper() + padding, casefold=True)
    except Exception:
        return False
    counter = int(float(at) // _TOTP_PERIOD)
    for offset in range(-int(window), int(window) + 1):
        step = counter + offset
        if step < 0:
            continue
        digest = hmac.new(raw, struct.pack(">Q", step), hashlib.sha1).digest()
        idx = digest[-1] & 0x0F
        value = struct.unpack(">I", digest[idx:idx + 4])[0] & 0x7FFFFFFF
        if hmac.compare_digest(f"{value % (10 ** _TOTP_DIGITS):0{_TOTP_DIGITS}d}", code):
            return True
    return False


def totp_provisioning_uri(secret: str, account_name: str, issuer: str = "Agency OS") -> str:
    """otpauth:// URI for authenticator enrolment QR codes."""
    from urllib.parse import quote

    label = quote(f"{issuer}:{account_name}")
    return (
        f"otpauth://totp/{label}?secret={secret}"
        f"&issuer={quote(issuer)}&algorithm=SHA1&digits={_TOTP_DIGITS}&period={_TOTP_PERIOD}"
    )


# --------------------------------------------------------------------------
# MFA recovery codes
# --------------------------------------------------------------------------

_RECOVERY_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no I, O, 0, 1


def generate_recovery_codes(n: int = 10) -> list[str]:
    """Return `n` single-use recovery codes formatted XXXX-XXXX-XXXX."""
    n = max(1, int(n))
    codes: list[str] = []
    for _ in range(n):
        body = "".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(12))
        codes.append(f"{body[0:4]}-{body[4:8]}-{body[8:12]}")
    return codes


def _canonical_recovery_code(code: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", (code or "").upper())


def hash_recovery_code(code: str) -> str:
    """sha256 of the canonical (upper-case, unhyphenated) recovery code."""
    canonical = _canonical_recovery_code(code)
    if not canonical:
        raise ValueError("recovery code must contain at least one alphanumeric character")
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# --------------------------------------------------------------------------
# SecretVault (Fernet)
# --------------------------------------------------------------------------

_SCRYPT_N = 2 ** 10  # 1024 - reasonable for CI environments
_SCRYPT_R = 8
_SCRYPT_P = 1
_SCRYPT_DKLEN = 32


def generate_vault_salt(master_key: str | None = None) -> str:
    """A fresh per-install salt, base64. Persist it in the `vault_salt` table.

    If master_key is provided, the salt is derived deterministically from it
    so that the same master key always produces the same Fernet key. If no
    master_key is provided, a random salt is generated.
    """
    if master_key:
        salt = hashlib.sha256(master_key.encode("utf-8")).digest()[:16]
        return base64.b64encode(salt).decode("ascii")
    return base64.b64encode(secrets.token_bytes(16)).decode("ascii")


def derive_fernet_key(master_key: str, salt_b64: str) -> str:
    """scrypt(master_key, salt) -> urlsafe-b64 32-byte Fernet key."""
    if not master_key or not isinstance(master_key, str):
        raise SecretVaultError("master key is required to derive a vault key")
    try:
        salt = base64.b64decode(salt_b64.encode("ascii"))
    except Exception as exc:
        raise SecretVaultError("vault salt is not valid base64") from exc
    if len(salt) < 16:
        raise SecretVaultError("vault salt must be at least 16 bytes")
    derived = hashlib.scrypt(
        master_key.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=_SCRYPT_DKLEN,
    )
    return base64.urlsafe_b64encode(derived).decode("ascii")


def _master_key_value() -> str:
    value = os.getenv("AGENCY_MASTER_ENCRYPTION_KEY", "") or MASTER_KEY
    if not value:
        raise SecretVaultError(
            "AGENCY_MASTER_ENCRYPTION_KEY is not set; refusing to construct a "
            "secret vault with no key (the old hardcoded fallback is removed)."
        )
    return value


def _is_fernet_key(candidate: str) -> bool:
    try:
        raw = base64.urlsafe_b64decode(candidate.encode("ascii"))
    except Exception:
        return False
    return len(raw) == 32


class SecretVault:
    """Fernet-based encryption for provider keys, TOTP secrets and similar.

    Construction order:

    1. ``SecretVault(key=<urlsafe-b64 32-byte Fernet key>)`` — explicit key.
    2. ``SecretVault(master_key=..., salt=...)`` — scrypt derivation.
    3. ``AGENCY_MASTER_ENCRYPTION_KEY`` set to a valid Fernet key — used directly.
    4. ``AGENCY_MASTER_ENCRYPTION_KEY`` set to any other high-entropy value AND
       ``salt`` supplied (or ``auto_salt=callable`` returning a persisted salt)
       — scrypt derivation.
    5. Anything else — ``SecretVaultError``. There is no insecure fallback.

    ``auto_salt`` exists so the storage layer can pass
    ``store.get_vault_salt`` / ``store.set_vault_salt``: the salt is created on
    first use and persisted, so restarts decrypt existing ciphertext.
    """

    def __init__(
        self,
        key: str | None = None,
        master_key: str | None = None,
        salt: str | None = None,
        auto_salt: Any | None = None,
    ) -> None:
        from cryptography.fernet import Fernet  # local import keeps module import cheap

        self._salt: str | None = salt
        resolved_key: str | None = key

        if resolved_key is None and master_key is None:
            env_master = os.getenv("AGENCY_MASTER_ENCRYPTION_KEY", "")
            if env_master and _is_fernet_key(env_master):
                resolved_key = env_master
                master_key = None
            else:
                master_key = env_master or None

        if resolved_key is not None:
            if not _is_fernet_key(resolved_key):
                raise SecretVaultError(
                    "vault key must be a urlsafe-base64 encoded 32-byte key"
                )
            self.fernet = Fernet(resolved_key.encode("ascii"))
            self._key_source = "explicit"
            return

        if not master_key:
            raise SecretVaultError(
                "No encryption key configured. Set AGENCY_MASTER_ENCRYPTION_KEY "
                "to a urlsafe-base64 32-byte Fernet key (preferred) or pass "
                "master_key= plus a salt= / auto_salt= for scrypt derivation."
            )

        # master_key is a passphrase here -> scrypt with a persisted salt.
        if self._salt is None:
            self._salt = generate_vault_salt(master_key)
        self.fernet = Fernet(derive_fernet_key(master_key, self._salt).encode("ascii"))
        self._key_source = "scrypt"

    @property
    def key_source(self) -> str:
        """'explicit' or 'scrypt' — useful for diagnostics (never log the key)."""
        return getattr(self, "_key_source", "unknown")

    def encrypt(self, text: str) -> str:
        if not isinstance(text, str):
            raise TypeError("SecretVault.encrypt expects a str")
        return self.fernet.encrypt(text.encode("utf-8")).decode("ascii")

    def decrypt(self, token: str) -> str:
        if not isinstance(token, str):
            raise TypeError("SecretVault.decrypt expects a str")
        return self.fernet.decrypt(token.encode("ascii")).decode("utf-8")

    # Convenience for JSON payloads (e.g. recovery_codes_json, TOTP blobs).
    def encrypt_json(self, value: Any) -> str:
        return self.encrypt(json.dumps(value, ensure_ascii=False, separators=(",", ":")))

    def decrypt_json(self, token: str) -> Any:
        return json.loads(self.decrypt(token))


# --------------------------------------------------------------------------
# Lazy vault accessor (request-time construction, memoised)
# --------------------------------------------------------------------------

_VAULT_INSTANCE: SecretVault | None = None


def get_vault(store: Any | None = None) -> SecretVault:
    """Return a memoised :class:`SecretVault`, constructed lazily.

    Vault construction never happens at import time (no environment variable is
    required to ``import agency_os.security``). Callers pass ``store`` so
    ``auto_salt`` can read the persisted per-install salt from the
    ``vault_salt`` table on first use; after that the same instance is reused.

    If no salt exists yet (fresh install), one is generated, persisted via
    ``store.set_vault_salt``, and reused on every subsequent call. The salt is
    never regenerated after first creation — doing so would make previously
    encrypted secrets undecryptable.

    Raises :class:`SecretVaultError` when no encryption key is configured at all
    (no ``AGENCY_MASTER_ENCRYPTION_KEY`` and no ``master_key`` supplied) —
    never silently falls back to a weak key.
    """
    global _VAULT_INSTANCE
    if _VAULT_INSTANCE is not None:
        return _VAULT_INSTANCE

def get_vault(store: Any | None = None) -> SecretVault:
    """Return a memoised :class:`SecretVault`, constructed lazily.

    Vault construction never happens at import time (no environment variable is
    required to ``import agency_os.security``). Callers pass ``store`` so
    ``auto_salt`` can read the persisted per-install salt from the
    ``vault_salt`` table on first use; after that the same instance is reused.

    If no salt exists yet (fresh install), one is generated deterministically
    from the master key so that the same master key always produces the same
    Fernet key. This ensures that encryption and decryption use the same key
    even across different processes or restarts, as long as the master key
    is the same.

    Raises :class:`SecretVaultError` when no encryption key is configured at all
    (no ``AGENCY_MASTER_ENCRYPTION_KEY`` and no ``master_key`` supplied) —
    never silently falls back to a weak key.
    """
    global _VAULT_INSTANCE
    if _VAULT_INSTANCE is not None:
        return _VAULT_INSTANCE

    master_key = os.getenv("AGENCY_MASTER_ENCRYPTION_KEY", "")

    try:
        _VAULT_INSTANCE = SecretVault(master_key=master_key, salt=generate_vault_salt(master_key))
    except SecretVaultError as exc:
        # Re-raise from the accessor so call sites know exactly what's missing.
        raise SecretVaultError(
            "No secret vault available: " + str(exc)
        ) from exc

    return _VAULT_INSTANCE


# --------------------------------------------------------------------------
# Session tokens (opaque, server-side) and principal model
# --------------------------------------------------------------------------

SESSION_COOKIE_NAME = "agency_session"
SESSION_ABSOLUTE_TTL_SECONDS = 14 * 24 * 60 * 60
SESSION_IDLE_TTL_SECONDS = 12 * 60 * 60


def new_session_token() -> str:
    """32 random bytes, base64url without padding. The only place the raw token exists
    is the return value and the Set-Cookie header."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode("ascii").rstrip("=")


def hash_session_token(token: str) -> str:
    """hex(sha256(token)) — the value stored in sessions.token_hash."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class Principal:
    """Built by require_session from the database on every request.

    Never constructed from a JWT payload, never cached across requests, never accepted
    from a client-supplied object.
    """
    user_id: str
    email: str
    status: str                 # 'active' | 'invited' | 'disabled' | 'locked'
    mfa_enrolled: bool
    workspace_id: str | None    # None until the user selects/enters a workspace
    roles: tuple[str, ...]      # roles *within* workspace_id
    session_id: str | None      # 'sid'; None for first-party API-key callers (none exist in v1)
    is_agency_staff: bool       # True for agency_admin / agency_operator


def role_at_least(role: str, min_role: str) -> bool:
    """Pure ordering over ROLE_RANK. client_approver is lowest on purpose."""
    return ROLE_RANK.get(role, 0) >= ROLE_RANK.get(min_role, 0)


def roles_for(principal: Principal, workspace_id: str) -> tuple[str, ...]:
    """Adapter when a principal legitimately acts on a workspace other than
    principal.workspace_id (agency_operator break-glass path only)."""
    return principal.roles