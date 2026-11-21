# ADR-0010: Phase 1 identity & tenancy implementation — `security.py` contract, identity schema, request-derived `workspace_id`, auth flows

- Status: Proposed (2026-11-21). Design record only — nothing in this ADR is implemented. This document exists because three engineers are writing code against this contract *now*; the contract is frozen for Phase 1 and may only change by superseding this ADR, not by discussion in a pull request.
- Deciders: user (locked decisions 2026-11-18/19/20: true multi-tenant SaaS day 1; open self-serve signup + Stripe Checkout at launch; email verification before Stripe; M1 = email+password+TOTP MFA, SSO deferred to M6; argon2id; RDS `db.t4g.micro` from Phase 1; BYO keys encrypted under a KMS-backed master key); solution-architect (author); security-engineer **must review** the `security.py` contract and the tenancy rule before any auth code merges; backend-engineer owns the implementation of `security.py` + `models_phase1.py`; technical-lead owns the `api.py` route rewrites.
- Date: 2026-11-21
- Related: ADR-0002 (tenant key + RLS + T1/T2 isolation tests), ADR-0003 (Alembic chain, `AGENCY_DATABASE_URL`), ADR-0004 (KMS/SSM, retired Fernet derivation, JWT secret), ADR-0005 (Adobe runner token scope), ADR-0006 (queue tables in the same chain), ADR-0007 (roles, sessions, MFA, password policy — this ADR is its implementation contract), ADR-0008 (capability check order after auth), ADR-0001 (single-host topology), `docs/PRD_v1.md` §5.5, §6.1, §6.6, §9, `src/agency_os/security.py`, `src/agency_os/api.py`, `src/agency_os/storage.py`, `src/agency_os/config.py`

## Context

What is true in the repository as read for this ADR (not from memory):

- `security.py` is 86 lines and contains four things that make the current API decoration, not security:
  - `JWT_SECRET = os.getenv("AGENCY_JWT_SECRET", MASTER_KEY or "fallback-secret-for-dev-only")` — a literal fallback signing secret reachable in any environment.
  - `get_current_user` returns `{"sub": "dev-user", "workspace_id": "default", "role": "admin"}` for the bearer literal `dev-token` — an unauthenticated admin bypass on a production code path (ADR-0007 line 12 records this too).
  - `workspace_isolation(user, required_workspace)` compares one JWT claim to one string and raises 403; it never resolves membership, never resolves objects.
  - `SecretVault` derives the Fernet key as `sha256(raw_key)` of `AGENCY_MASTER_ENCRYPTION_KEY` (or the literal `fallback-master-key-for-dev`) — unsalted, no work factor, and the raw key is a plaintext `.env` value that ADR-0004 already classified as burned.
- `api.py` (confirmed by the CTO during this task, not re-derived here): `POST /auth/token` (lines 25–30) mints a token for any `workspace_id`/`user_id` supplied with **no credential check**; `run_task` (163), `decide` (184), `request_approval` (176), `run_full_campaign` (247) and `get_workflow` (257) never filter by workspace. Nine route families (`clients`, `providers`, `tasks`, `workflows`, `media`, `connections`, `artifacts`, `events`, `messages`, plus `approvals`) take `workspace_id: str = 'default'` as a **query parameter** and thread it into store calls; `save_connection`/`create_artifact`/`send_agent_message` accept a client-supplied `payload` dict and never re-derive the tenant.
- `storage.py` `init_db()` creates 13 tables; `approvals` (line 33) and `workflow_steps` (line 37) have **no `workspace_id` column at all** — they are cross-tenant by construction (ADR-0002 line 16–17, ADR-0003 line 31). `provider_credentials` already has `encrypted_key` as Fernet ciphertext under the burned key.
- No `users`, `sessions`, `memberships`, `invites`, `mfa_enrollments` or `email_verifications` tables exist. `passlib` and `PyJWT` are imported but undeclared in `requirements.txt`/`pyproject.toml` (ADR-0007 line 14).
- Runtime is Python 3.12.8 in `.venv` (verified). ADR-0007's "argon2 adds ~100 ms" and `m=64 MiB, t=3, p=4` are the OWASP numbers to adopt, not to re-litigate.
- `config.py` exposes only `DB_PATH = AGENCY_DATABASE_PATH` (default `./agency_os.db`); there is no `AGENCY_DATABASE_URL` yet — ADR-0003 line 30 introduces it and this ADR depends on it.

The three constraints that shape every decision below:

1. **The token is not the authorization.** A session identifies *who*; membership rows decide *what*. ADR-0007 line 53 already requires per-request membership lookup. The JWT must therefore carry no authority that outlives the DB lookup, and no route may treat a `workspace_id` it received as anything but an untrusted hint.
2. **Existence oracles are worse than denials.** ADR-0002 T2 (line 39) and ADR-0007 line 54 both mandate **404 over 403** for out-of-tenant access. Any route that returns 403 for "exists but not yours" leaks the tenant graph.
3. **The migration chain is the only place schema changes happen.** ADR-0003 Stage A already contains the `workspace_id` backfill for `approvals`/`workflow_steps`; ADR-0010 adds the identity tables as *later revisions in the same chain*, idempotently, so an existing `agency_os.db` is never a special case.

## Decision

1. **One authentication authority: `security.py`, with a frozen public API (§ "Contract 1").** No route, store method or worker may import `passlib`, `jwt`, `argon2` or `Fernet` directly; they call the functions in Contract 1. This makes the security-engineer review a single file instead of a grep across `api.py`. (ADR-0007 §Authentication; PRD §6.1 "secrets via SSM + KMS".)
2. **Session = opaque 256-bit server-side token; JWT exists only for email-verification and password-reset links, never for app sessions.** The claims set frozen in Contract 1 (`sub, email, workspace_id, roles, sid, iss, aud, iat, exp`) is used *exclusively* by short-TTL (15 min) single-purpose link tokens, where `workspace_id`/`roles` are advisory and re-checked at redemption; the session cookie carries only an opaque token whose `sha256` is stored in `sessions`. (ADR-0007 line 38, 81; ADR-0004 line 30.)
3. **`workspace_id` is never taken from the request.** Every route derives the tenant from `require_session` + `require_workspace`, which reads `memberships` for the authenticated `user_id` and returns 404 (not 403) when the caller is not a member. Query parameters named `workspace_id` are deleted from all route signatures. (ADR-0002 rule 1/5, ADR-0007 line 53–54.)
4. **Every tenant table carries `workspace_id NOT NULL`, including the two that do not today.** `approvals` and `workflow_steps` gain it via idempotent `ALTER TABLE … ADD COLUMN IF NOT EXISTS` + backfill from `tasks`/`workflows`, in ADR-0003's chain, *before* RLS is enabled on them. (ADR-0002 rule 2, ADR-0003 line 31.)
5. **`AGENCY_MASTER_ENCRYPTION_KEY` becomes a validated Fernet key, not a password.** `security.py` requires a urlsafe-b64 32-byte value, decodes and length-checks it at import, and **fails closed** (process exit, loud message, no default) if absent, malformed, or if `AGENCY_ENV` is unset/`prod` with a dev-looking value. The `sha256`-of-key derivation is deleted, not deprecated. The current `.env` key is **burned at cutover**: every `provider_credentials.encrypted_key` row is re-encrypted under the new key by a one-shot re-encrypt migration, and any real key pasted during dev is re-entered by the tenant. (ADR-0004 lines 13, 24, 39.)
6. **Open self-serve signup, email verification *before* Stripe, workspace provisioned *only* by the Stripe webhook.** Account row is created unverified (`status='invited'`); checkout is created for that user; the `checkout.session.completed` webhook creates the workspace, the `workspace_admin` membership and the session-eligible state in one transaction. Stripe being down leaves a *verifiable but non-provisioned* account, never a half-provisioned one. (PRD §5.5.1, §6.6; ADR-0007 line 44, 89.)
7. **Webhook trust = signature over the raw body + replay protection.** `Stripe-Signature` verified with the endpoint secret (constant-time, `t=`/`v1=` parsing, ±300 s tolerance), the *raw* bytes before JSON parsing, and uniqueness on `stripe_events.stripe_event_id` as the idempotency key inside the provisioning transaction. (PRD §6.3 "webhook signature verification" pattern; ADR-0008 decision 2 ordering.)
8. **argon2id with OWASP parameters, no composition rules, 12-char minimum, breached-password screen from a bundled offline list.** `hash_password`/`verify_password` are the only entry points; `passlib` and `bcrypt` are dropped from the dependency set entirely. (ADR-0007 lines 36, 48, 62; open question 2 of ADR-0007 — this ADR answers it as *recommended*.)
9. **M1 MFA = TOTP (RFC 6238) implemented with the stdlib (`hmac`, `hashlib`, `base64`, `time`, `secrets`), no third-party OTP library.** Mandatory for `agency_admin`/`agency_operator` at enrollment; recommended for `workspace_admin`; off for `client_approver`. Recovery codes: 10 single-use, `sha256`-stored, shown once. (ADR-0007 lines 47, 77; PRD §6.1.)
10. **Migration strategy: single chain, additive, idempotent, SQLite-capable.** Identity tables land as Alembic revisions that use dialect-guarded DDL so an existing `agency_os.db` can be brought forward without a PG server, while `AGENCY_DATABASE_URL` remains the switch to RDS. No `DROP`, no `INSERT OR REPLACE`, no `AUTOINCREMENT` in any new migration (ADR-0003 risk line 82). (ADR-0003 lines 29–34, 41–49.)
11. **Failure behaviour is explicit per flow and every flow is idempotent or retryable by design.** Signup retry, checkout retry, webhook replay, session refresh and password-reset redemption are each specified as a state machine in § "Auth flow sequence" so that "Stripe was down" is a documented state, not an incident. (PRD §5.5, §6.6.)
12. **Nothing in this ADR is a code change and nothing in it is implemented.** The contracts are the spec; the gates in § "Traceability matrix" are what prove them.

## Contract 1 — `security.py` public API (FROZEN)

Scope rule for implementers: everything below is module-level in `src/agency_os/security.py`. `api.py` imports **only** these names. Any helper the implementer needs stays private (leading underscore) and is not part of the contract. All functions are synchronous except where marked `async`; `api.py` handlers are already `async`, so a sync call to argon2 (CPU-bound, ~100 ms) is acceptable and must not block the event loop for more than one call per request — if the implementer finds a hot path, they must raise it, not silently make these async.

Types referenced below: `Principal` = a frozen dataclass, see 1.1.

### 1.1 Principal

```python
@dataclass(frozen=True)
class Principal:
    user_id: str
    email: str
    status: str                 # 'active' | 'invited' | 'disabled' | 'locked'
    mfa_enrolled: bool
    workspace_id: str | None    # None until the user selects/enters a workspace
    roles: tuple[str, ...]      # roles *within* workspace_id, e.g. ('workspace_admin',)
    session_id: str | None      # 'sid'; None for first-party API-key callers (none exist in v1)
    is_agency_staff: bool       # True for agency_admin / agency_operator
```

`Principal` is built by `require_session` from the database on **every** request. It is never constructed from a JWT payload, never cached across requests, and never accepted from a client-supplied object.

### 1.2 Password hashing (argon2id)

```python
def hash_password(password: str) -> str
    # Returns a PHC-format string: "$argon2id$v=19$m=65536,t=3,p=4$<salt>$<hash>".
    # Params fixed at module import: time_cost=3, memory_cost=65536 (KiB), parallelism=4,
    # hash_len=32, salt_len=16, type=argon2id. Random 16-byte salt per call (CSPRNG).
    # Raises: PasswordPolicyError if password fails the policy (1.4). Never returns a
    #         non-PHC string. Never logs the password or the returned hash.

def verify_password(password: str, password_hash: str) -> bool
    # Constant-time verification. Returns False (never raises) for a malformed/legacy
    # hash, an unknown scheme, or a plain mismatch — callers must not distinguish.
    # On success, if the stored hash's params differ from current params, returns True
    # AND the caller MUST call hash_password + persist (transparent rehash on login).

def needs_rehash(password_hash: str) -> bool
    # True when verify-time params are weaker than current params or the scheme is
    # not argon2id. Used by the login handler to trigger the transparent upgrade.
```

Dependency decision: `argon2-cffi` is added to `requirements.txt` and `pyproject.toml` with a pinned version. `passlib` and `bcrypt` are removed. Any import of `passlib` anywhere in `src/` is a build failure (CI grep gate).

### 1.3 Sessions (opaque token, DB-backed)

```python
def new_session_token() -> str
    # 32 random bytes from secrets.token_bytes(32), base64url without padding.
    # The *only* place a raw token exists is the return value and the Set-Cookie header.

def hash_session_token(token: str) -> str
    # hex(sha256(token)) — the value stored in sessions.token_hash. No pepper, no HMAC:
    # the DB compromise surface is covered by KMS/SSM (ADR-0004) and the token is
    # already 256-bit; a pepper would only add a rotation problem.

async def require_session(request, response, store) -> Principal
    # Reads the 'agency_session' cookie. Missing / unknown / expired / revoked →
    # HTTPException(401, "Not authenticated") — and MUST set the cookie to expired.
    # Steps: hash token → store.get_session_by_hash → if revoked_at or expires_at past
    # → 401; if idle_expired (now > last_seen_at + 12h) → revoke + 401;
    # else store.touch_session(sid) (throttled to ≥60 s since last_seen_at) →
    # store.get_user(user_id) → if status != 'active' → 401 + revoke all sessions →
    # store.list_memberships(user_id) → build Principal.
    # Raises: HTTPException(401) only. Never 403. Never 404 (no object resolution here).

async def require_workspace(request, response, store, *, min_role: str = 'workspace_member',
                            workspace_id: str | None = None) -> Principal
    # Requires require_session's result in request.state.principal (middleware sets it);
    # if absent → 401. Resolves tenant as:
    #   ws = workspace_id if workspace_id is not None else principal.workspace_id
    #   # NOTE: workspace_id may be passed *by the router*, never by the client.
    #   # Any value that arrived from query/body/path is a 404 before this line runs.
    # Membership check: row in memberships(user_id, ws). None → 404 (NOT 403) with
    # detail "Not found" — ADR-0002 T2, ADR-0007 line 54.
    # Role check: ROLE_RANK[min_role] <= ROLE_RANK[member.role] else 403
    #   "Insufficient role" (403 is correct here: the caller *is* a member, the role
    #    is the only thing missing — no existence is leaked).
    # Returns Principal with workspace_id=ws and roles=member.roles_for(ws).

def require_role(min_role: str)
    # Dependency factory: returns an async dependency that calls require_workspace with
    # the bound min_role. Usage: `user: Principal = Depends(require_role('workspace_admin'))`.
    # Router-level `dependencies=[Depends(require_role(...))]` is preferred where the
    # whole family shares a floor (e.g. clients: workspace_member; providers: workspace_admin).

def role_at_least(role: str, min_role: str) -> bool
    # Pure ordering over ROLE_RANK = {client_approver:1, workspace_member:2,
    # workspace_admin:3, agency_operator:4, agency_admin:5}. client_approver is *lowest*
    # on purpose: it decides approvals only and must fail every other floor.

def roles_for(principal: Principal, workspace_id: str) -> tuple[str, ...]
    # Adapter used when a principal legitimately acts on a workspace other than
    # principal.workspace_id (agency_operator break-glass path only, ADR-0002 rule 6).

def set_session_cookie(response, token: str, *, max_age: int = 1209600) -> None
    # 'agency_session' = token; HttpOnly; Secure (unless AGENCY_ENV == 'dev');
    # SameSite=Lax; Path=/; Max-Age=max_age. No Domain attribute (host-only).
    # Lax not Strict: approval emails must work as top-level navigation (ADR-0007 line 45).

def clear_session_cookie(response) -> None
```

`ROLES` is a module constant: `('agency_admin', 'agency_operator', 'workspace_admin', 'workspace_member', 'client_approver')`. The DB `CHECK` constraint and this tuple must agree; a test asserts it.

### 1.4 Password policy

```python
MIN_PASSWORD_LENGTH: int = 12

class PasswordPolicyError(ValueError): ...

def check_password_policy(password: str, *, email: str | None = None) -> None
    # Raises PasswordPolicyError with a *user-safe* message (no composition rules, no
    # "must contain a digit" — ADR-0007 line 48).
    # Rules, all of them:
    #   (a) len(password) >= 12
    #   (b) password.lower() not in BREACHED_PASSWORDS (a bundled frozenset of the
    #       top ~10k leaked passwords + 'agencyos', 'mtadvertising', the email local-part,
    #       and the domain name) — offline, no network call, ADR-0007 line 48
    #   (c) not equal (case-insensitive) to email local-part or full email
    #   (d) <= 200 chars (argon2 DoS guard)
    # Returns None on success. Callers convert PasswordPolicyError → 422 with the message.

def password_strength_label(password: str) -> str
    # 'weak' | 'ok' | 'strong' — advisory only, for the signup meter. Never blocks.
```

`BREACHED_PASSWORDS` ships as `src/agency_os/data/breached_passwords.txt` (one per line, ~10k entries, ~100 KB) loaded once at import. It is a floor, not a guarantee, and the UI must not claim otherwise.

### 1.5 JWT (link tokens only — NEVER app sessions)

```python
JWT_ALGORITHM: str = "HS256"
JWT_ISSUER: str = "agency-os"
JWT_AUDIENCE: str = "agency-os-web"
LINK_TTL_SECONDS: dict[str, int] = {
    "email_verify": 48 * 3600,
    "password_reset": 30 * 60,
    "invite": 7 * 24 * 3600,
}
JWT_SECRET: str   # from SSM at boot (/agency-os/prod/jwt-secret); loader in 1.8.

def create_link_token(*, purpose: str, sub: str, email: str,
                      workspace_id: str | None = None, roles: tuple[str, ...] = (),
                      sid: str | None = None) -> str
    # HS256. Claims, exactly:
    #   sub         str   user_id (required)
    #   email       str   user email, for display + re-check at redemption (required)
    #   workspace_id str|None  advisory; membership re-checked at redemption
    #   roles       list[str] advisory; re-derived at redemption, never trusted
    #   sid         str|None  session id if the link was issued from a live session
    #   iss         "agency-os"
    #   aud         "agency-os-web"
    #   iat         int (unix seconds, UTC)
    #   exp         int = iat + LINK_TTL_SECONDS[purpose]
    #   purpose     str   one of LINK_TTL_SECONDS — REQUIRED. A token with no/unknown
    #                     purpose is rejected on decode (prevents cross-purpose replay).
    #   jti         str   uuid4 hex — for single-use replay detection via token_links
    # Raises: UnknownLinkPurposeError; JWTSecretMissingError.
    # The token is bound to a DB row (token_links) at issue time; a token whose jti is
    # not in token_links or is consumed/expired is rejected even if the signature is valid.

def decode_link_token(token: str, *, purpose: str) -> dict[str, Any]
    # Verifies: signature, alg == HS256 (no 'none'), iss, aud, exp (with 60 s leeway),
    # and purpose == expected (else LinkTokenError).
    # Returns the claims dict on success.
    # Raises: LinkTokenError (subclasses: InvalidLinkToken, ExpiredLinkToken,
    #         WrongPurposeToken). NEVER returns None — callers must not be able to
    #         forget to check a falsy return (the current decode_access_token bug).
```

Rationale for the shape: the claims set the brief named (`sub, email, workspace_id, roles, sid, iss, aud, iat, exp`) is exactly what a **link** token needs, and it is exactly what an **app session** must not have — because a session that carries `workspace_id` + `roles` makes stale authorization possible. ADR-0007 line 53 forbids that. So the claims set is frozen *for link tokens*, and the session cookie carries only an opaque id. `roles` and `workspace_id` in a link token are advisory context for the email template and the post-redemption redirect; redemption re-runs `require_session` semantics against the DB.

### 1.6 One-time tokens for email verification / reset / invites

```python
def new_opaque_token(nbytes: int = 32) -> str      # base64url, no padding
def hash_token(token: str) -> str                  # hex sha256 — the stored form
def token_expired(created_at, ttl_seconds: int) -> bool   # tz-aware UTC comparison

async def issue_token(store, *, purpose: str, user_id: str, email: str,
                      ttl_seconds: int | None = None,
                      workspace_id: str | None = None) -> str
    # Inserts a row into token_links(id, purpose, user_id, email, token_hash UNIQUE,
    # workspace_id, expires_at, consumed_at, created_at) and returns the RAW token.
    # purpose ∈ LINK_TTL_SECONDS. Only one live token per (purpose, user_id):
    # supersede (mark consumed) any existing row first — prevents token pile-up and
    # makes the newest email the only valid one.

async def consume_token(store, *, purpose: str, token: str) -> dict
    # Atomic: UPDATE token_links SET consumed_at=now() WHERE token_hash=:h AND purpose=:p
    #         AND consumed_at IS NULL AND expires_at > now() RETURNING *.
    # Zero rows → LinkTokenError (invalid, expired, or already used — indistinguishable,
    # deliberately: no oracle). One row → returns the row as a dict.
    # Callers must perform the *effect* in the same transaction as the UPDATE.
```

### 1.7 TOTP (RFC 6238, stdlib only)

```python
TOTP_PERIOD: int = 30
TOTP_DIGITS: int = 6
TOTP_ALGORITHM: str = "sha1"      # RFC 6238 default; compatible with every authenticator

def generate_totp_secret() -> str
    # 20 random bytes (160 bits, RFC 4226 recommendation), base32 (no padding, upper).
    # This is the value shown as a QR / typed by the user; stored plaintext because
    # the server must be able to verify — mfa_enrollments.totp_secret is encrypted at
    # rest by the DB volume (ADR-0002) and access is audited. (Alternative considered,
    # Alternative 5: KMS-encrypt it. Deferred: no v1 requirement, adds a KMS call per
    # login for a 6-digit code.)

def totp_now(secret: str, *, at: int | None = None) -> str
    # RFC 6238: T = floor(unix/30); HMAC-SHA1(secret, T as 8-byte big-endian);
    # dynamic truncation; mod 10^6; zero-padded to 6.
    # at defaults to time.time(); the parameter exists for tests only.

def verify_totp(secret: str, code: str, *, at: int | None = None,
                window: int = 1) -> bool
    # Accepts code if it matches T-1, T, or T+1 (window=1 → ±30 s drift tolerance).
    # Constant-time comparison via hmac.compare_digest. Strips spaces/dashes; rejects
    # non-6-digit input as False. NEVER raises on bad input.

def totp_provisioning_uri(*, secret: str, email: str, issuer: str = "Agency OS") -> str
    # otpauth://totp/{issuer}:{email}?secret=...&issuer=...&algorithm=SHA1&digits=6&period=30
    # percent-encoded; used by the enrollment screen.

def totp_qr_svg(uri: str) -> str
    # Optional convenience: returns an inline <svg> for the QR so the frontend needs no
    # JS QR library (keeps the locked CSP in ADR-0007 line 63 easy). If the implementer
    # skips this, the enrollment screen shows the secret + manual entry — acceptable.

async def enroll_totp(store, *, user_id: str, secret: str, code: str) -> None
    # Verifies code first (raise TotpEnrollmentError on failure), then persists
    # mfa_enrollments(user_id, totp_secret, confirmed_at=now()) in one transaction,
    # and sets users.mfa_enrolled=true. Idempotent for the same secret; a second
    # enrollment for the same user must supersede the previous row.

async def verify_mfa(store, *, user_id: str, code: str) -> bool
    # False if not enrolled, code wrong, or the enrollment is unconfirmed.
    # On success: store.touch_mfa_used(user_id) for the audit trail.
```

### 1.8 Recovery codes

```python
def generate_recovery_codes(n: int = 10) -> list[str]
    # n codes, each formatted XXXX-XXXX-XXXX (base32-ish alphabet excluding 0/O/1/I/L),
    # ~44 bits entropy each, CSPRNG. Returned ONCE, in plaintext, to the caller.

def hash_recovery_code(code: str) -> str
    # sha256(normalised code) where normalise = strip non-alphanumerics, upper-case.
    # Stored in mfa_recovery_codes.code_hash UNIQUE.

async def consume_recovery_code(store, *, user_id: str, code: str) -> bool
    # Atomic delete-and-return-true: DELETE FROM mfa_recovery_codes
    #   WHERE user_id=:u AND code_hash=:h RETURNING id. One row → True. Zero → False.
    # A consumed code is never valid again; the remaining count is shown in the UI.
    # Low count (≤3) → warning email; zero → force re-enrollment at next login.
```

### 1.9 SecretVault — the Fernet key decision (ADR-0004 implementation)

```python
class SecretVaultError(RuntimeError): ...

def _load_fernet_key() -> bytes
    # READS os.environ["AGENCY_MASTER_ENCRYPTION_KEY"]. Missing → SecretVaultError.
    # base64.urlsafe_b64decode (validate=True after padding fix) → must be exactly
    # 32 bytes → else SecretVaultError with a *safe* message (never echo the value,
    # never echo its length — "AGENCY_MASTER_ENCRYPTION_KEY must be a urlsafe-base64
    # encoding of exactly 32 bytes. Generate one with:
    #   python -c \"import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())\"").
    # Fail closed: called at import time by `vault = SecretVault()` at module scope.
    # NO sha256. NO default. NO 'fallback-master-key-for-dev'. If AGENCY_ENV == 'dev',
    # a dev key may come from a git-ignored .env *only* when AGENCY_ENV is exactly 'dev'
    # and the key is prefixed 'dev:' (checked, rejected otherwise).
    # In prod (AGENCY_ENV unset or 'prod') the key MUST come from SSM
    # (/agency-os/prod/master-encryption-key) loaded by config, not from the process env.

class SecretVault:
    def __init__(self, key: bytes | None = None) -> None
        # key defaults to _load_fernet_key(). Constructs Fernet(key) directly.
    def encrypt(self, plaintext: str) -> str
    def decrypt(self, ciphertext: str) -> str
        # Raises SecretVaultError (never returns None, never logs plaintext).
```

**Cutover obligation (binding on the migration, not on this ADR's code):** the existing `AGENCY_MASTER_ENCRYPTION_KEY` value in the repo root `.env` is **burned**. At cutover: (a) generate a fresh 32-byte urlsafe-b64 key, store it in SSM, remove `.env` from disk; (b) run the one-shot re-encrypt job that decrypts every `provider_credentials.encrypted_key` with the old key and re-encrypts with the new one inside a transaction; (c) if any row fails to decrypt, fail the job and require the tenant to re-enter that key — do not skip it; (d) delete the old key material and any backup of it; (e) record the rotation in the runbook. There are no production provider keys today (ADR-0004 line 39), which is exactly why the cutover is safe *now* and expensive later.

### 1.10 JWT secret loading (SSM)

```python
class JWTSecretMissingError(RuntimeError): ...

def load_jwt_secret() -> str
    # prod: AWS SSM GetParameter Name=/agency-os/prod/jwt-secret WithDecryption=True.
    # dev:  AGENCY_JWT_SECRET env var, required non-empty, no default.
    # Missing in any env → JWTSecretMissingError → process fails to start.
    # Cached in-process; 90-day rotation is a runbook with a dual-accept window
    # (ADR-0004 line 30): decode accepts current + previous secret for 10 minutes.

def hash_token_for_storage(token: str) -> str   # alias of hash_token (1.6) — one name, one impl
```

### 1.11 CSRF

```python
CSRF_COOKIE: str = "agency_csrf"
CSRF_HEADER: str = "X-CSRF-Token"

def new_csrf_token() -> str                      # 32 random bytes, base64url
def set_csrf_cookie(response, token: str) -> None # readable by JS (NOT HttpOnly), SameSite=Lax
async def require_csrf(request) -> None
    # Dependency for every POST/PUT/PATCH/DELETE authenticated by cookie.
    # Compares cookie to header with hmac.compare_digest; mismatch/missing → 403.
    # Bearer-authenticated requests (none in v1) would be exempt; there are none, so
    # this is unconditional for cookie sessions. Emptied/absent cookie → 403.

def security_headers(response) -> None
    # X-Content-Type-Options: nosniff; Referrer-Policy: same-origin;
    # X-Frame-Options: DENY; Content-Security-Policy: default-src 'self';
    # Strict-Transport-Security when not dev. Applied by a middleware, not per route.
```

### 1.12 What must be deleted from `security.py`

`pwd_context`/`passlib` import, `HTTPBearer` + `HTTPAuthorizationCredentials`, the `dev-token` branch, `JWT_SECRET`'s three-way fallback, `ACCESS_TOKEN_EXPIRE_MINUTES = 60*24`, `decode_access_token` returning `Optional`, `SecretVault`'s `sha256` derivation and its `'fallback-master-key-for-dev'`, and `workspace_isolation()`. A CI grep gate fails the build if any of `passlib`, `dev-token`, `fallback-secret-for-dev-only`, `fallback-master-key-for-dev`, `sha256(raw_key` appears under `src/`.

## Contract 2 — Identity data model (FROZEN)

All tables are created by Alembic revisions appended to ADR-0003's chain. Every tenant table carries `workspace_id TEXT NOT NULL` and is RLS-enabled in the separate RLS migration (ADR-0002 line 30). `TEXT` ids with `new_id()` prefixes (`usr_`, `ws_`, `ses_`, `inv_`, `mem_`) per ADR-0003 Stage B decision to keep TEXT ids. Timestamps are `TIMESTAMP DEFAULT now()` (SQLite-compatible), `TIMESTAMPTZ` is Stage B.

### 2.1 `users`

| column | type | notes |
|---|---|---|
| `id` | TEXT PK | `usr_…` |
| `email` | TEXT NOT NULL UNIQUE | stored **lowercased + trimmed**; `CITEXT` only on PG (migration emits `CITEXT` for PG, plain `TEXT` + a lower-unique index for SQLite) |
| `email_normalized` | TEXT NOT NULL UNIQUE | lower(email) — the lookup key, dialect-independent |
| `name` | TEXT NULL | |
| `status` | TEXT NOT NULL DEFAULT 'invited' | CHECK in (`invited`,`active`,`disabled`) |
| `password_hash` | TEXT NULL | NULL until the user sets a password (invite/SSO later) |
| `mfa_enrolled` | BOOLEAN NOT NULL DEFAULT false | denormalised flag, source of truth is `mfa_enrollments` |
| `created_at` | TIMESTAMP NOT NULL DEFAULT now() | |
| `last_login_at` | TIMESTAMP NULL | |
| `disabled_at` | TIMESTAMP NULL | |

`email_verified_at` deliberately **not** a column: verification state is the existence of a consumed `email_verifications` row + a `users.email_verified_at` timestamp kept in sync in the same transaction. (Simpler for the "did the link arrive" support question; a column is denormalisation with no query benefit at this scale. Implementers: if you add the column, add it, don't keep both semantics — pick the column and drop the join. **Frozen choice: add `email_verified_at TIMESTAMP NULL`.**)

### 2.2 `workspaces`

| column | type | notes |
|---|---|---|
| `id` | TEXT PK | `ws_…`; replaces the legacy `'default'` sentinel |
| `name` | TEXT NOT NULL | |
| `slug` | TEXT NOT NULL UNIQUE | URL-safe, used for future subdomain routing |
| `status` | TEXT NOT NULL DEFAULT 'pending' | CHECK (`pending`,`active`,`past_due`,`cancelled`,`suspended`) |
| `stripe_customer_id` | TEXT NULL UNIQUE | |
| `stripe_subscription_id` | TEXT NULL UNIQUE | |
| `plan` | TEXT NULL | tier key; tiers are a commercial decision (PRD §5.5.1) |
| `created_at` / `updated_at` | TIMESTAMP | |
| `created_by_user_id` | TEXT NULL | FK users(id) ON DELETE SET NULL |
| `provisioned_at` | TIMESTAMP NULL | set by the Stripe webhook, never by signup |

**Legacy migration:** the existing `'default'` workspace id in `agency_os.db` becomes a real row `ws_legacy_default` (`status='active'`), and every `workspace_id='default'` is rewritten in the same transaction. No `DEFAULT` workspace fallback survives: an unauthenticated or membership-less caller gets 401/404, never a default tenant (ADR-0002's core defect).

### 2.3 `memberships`

`id TEXT PK` (`mem_…`), `user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE`, `workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE`, `role TEXT NOT NULL CHECK (role IN (...5 roles...))`, `created_at`, `created_by_user_id TEXT NULL`, **UNIQUE(user_id, workspace_id)**.

RLS note (ADR-0007 line 37): the carve-out policy is `USING (user_id = current_setting('app.user_id', true))` so "list my workspaces" works before a tenant is selected. This is the *only* table with such a policy.

### 2.4 `invites`

`id TEXT PK` (`inv_…`), `workspace_id TEXT NOT NULL` (RLS), `email TEXT NOT NULL`, `role TEXT NOT NULL`, `invited_by_user_id TEXT NOT NULL`, `token_hash TEXT NOT NULL UNIQUE`, `status TEXT NOT NULL DEFAULT 'pending'` CHECK (`pending`,`accepted`,`revoked`,`expired`), `expires_at TIMESTAMP NOT NULL`, `accepted_by_user_id TEXT NULL`, `accepted_at TIMESTAMP NULL`, `created_at`. UNIQUE(workspace_id, email) WHERE status='pending'.

### 2.5 `sessions`

`id TEXT PK` (`ses_…` = the `sid` claim), `user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE`, `token_hash TEXT NOT NULL UNIQUE` (hex sha256), `workspace_id TEXT NULL` (the tenant in context at login; NULL means "not selected"), `created_at`, `last_seen_at`, `expires_at` (created_at + 14 d), `idle_expires_at` (last_seen_at + 12 h, maintained on touch), `ip TEXT NULL`, `user_agent TEXT NULL`, `revoked_at TIMESTAMP NULL`, `revoked_reason TEXT NULL` (`logout`|`password_change`|`admin_disable`|`idle_timeout`|`mfa_reset`). Indexes: `(user_id, revoked_at)`, `(expires_at)`.

### 2.6 `mfa_enrollments`

`user_id TEXT PK REFERENCES users(id) ON DELETE CASCADE`, `totp_secret TEXT NOT NULL`, `confirmed_at TIMESTAMP NULL`, `created_at`, `last_used_at TIMESTAMP NULL`. One enrollment per user (re-enrollment overwrites inside a transaction after re-verification).

### 2.7 `mfa_recovery_codes`

`id TEXT PK`, `user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE`, `code_hash TEXT NOT NULL`, `used_at TIMESTAMP NULL`, `created_at`. UNIQUE(user_id, code_hash).

### 2.8 `email_verifications`

`id TEXT PK`, `user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE`, `email TEXT NOT NULL`, `token_hash TEXT NOT NULL UNIQUE`, `expires_at TIMESTAMP NOT NULL`, `consumed_at TIMESTAMP NULL`, `created_at`. Kept as an audit row after consumption (do not delete) — "when did this address verify" is a support question.

### 2.9 `token_links` (one-time links: reset + invite redemption use `invites`; this is reset/verify/others)

`id TEXT PK`, `purpose TEXT NOT NULL` CHECK (`email_verify`,`password_reset`,`invite`), `user_id TEXT NOT NULL`, `email TEXT NOT NULL`, `workspace_id TEXT NULL`, `token_hash TEXT NOT NULL UNIQUE`, `expires_at TIMESTAMP NOT NULL`, `consumed_at TIMESTAMP NULL`, `created_at`. (Email-verification tokens live here and are *also* mirrored to `email_verifications` for the audit row; if the implementer finds that duplication annoying, keep `email_verifications` as the only table and add `purpose` to it — but pick one and do not split semantics across two tables. **Frozen: `token_links` is the operational table; `email_verifications` is the audit table.**)

### 2.10 `stripe_events`

`stripe_event_id TEXT PK` (the `evt_…` id), `type TEXT NOT NULL`, `api_version TEXT NULL`, `livemode BOOLEAN NOT NULL`, `received_at TIMESTAMP NOT NULL DEFAULT now()`, `processed_at TIMESTAMP NULL`, `status TEXT NOT NULL DEFAULT 'received'` CHECK (`received`,`processed`,`failed`), `error TEXT NULL`, `payload_json TEXT NOT NULL` (raw body, for replay/debug). PK insert is the idempotency lock.

### 2.11 `identities` (reserved for M6 SSO — created now, unused)

`id TEXT PK`, `user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE`, `issuer TEXT NOT NULL`, `subject TEXT NOT NULL`, `created_at`, UNIQUE(issuer, subject). No code path reads or writes this in Phase 1; a CI check asserts it stays empty except in the SSO tests.

### 2.12 Additions to existing tables (idempotent, two statements)

```sql
ALTER TABLE approvals      ADD COLUMN IF NOT EXISTS workspace_id TEXT;
ALTER TABLE workflow_steps ADD COLUMN IF NOT EXISTS workspace_id TEXT;
```

Backfill, in the same revision, before the NOT NULL and the index:

```sql
UPDATE approvals      SET workspace_id = COALESCE((SELECT w.workspace_id FROM workflows w WHERE w.id = approvals.workflow_id),
                                                  (SELECT t.workspace_id FROM tasks t     WHERE t.id = approvals.task_id))
  WHERE workspace_id IS NULL;
UPDATE workflow_steps SET workspace_id = (SELECT w.workspace_id FROM workflows w WHERE w.id = workflow_steps.workflow_id)
  WHERE workspace_id IS NULL;
-- abort the migration if either statement leaves NULLs:
--   SELECT count(*) FROM approvals WHERE workspace_id IS NULL;       -- must be 0
--   SELECT count(*) FROM workflow_steps WHERE workspace_id IS NULL;  -- must be 0
ALTER TABLE approvals      ALTER COLUMN workspace_id SET NOT NULL;
ALTER TABLE workflow_steps ALTER COLUMN workspace_id SET NOT NULL;
CREATE INDEX IF NOT EXISTS ix_approvals_ws      ON approvals (workspace_id, workflow_id);
CREATE INDEX IF NOT EXISTS ix_workflow_steps_ws ON workflow_steps (workspace_id, workflow_id, sequence_no);
```

Unresolvable orphans abort the migration loudly (ADR-0003 line 44) — they are never assigned to a guess. `IF NOT EXISTS` + `COALESCE` make the revision re-runnable; the NOT NULL step is the only one that can fail on a re-run, which is correct (fail loud, fix data).

### 2.13 `audit_events` additions

`actor_user_id TEXT NULL`, `actor_type TEXT NOT NULL DEFAULT 'user'` CHECK (`user`,`agency_operator`,`system`,`agent`), `break_glass BOOLEAN NOT NULL DEFAULT false`. Additive only; `workspace_id` is already present.

## Contract 3 — Tenancy enforcement rule (FROZEN, non-negotiable)

**The rule.** `workspace_id` is never accepted from a request — not from the path, not from the query string, not from the JSON body, not from a header. The only legitimate source is `require_workspace`, which derives it from the caller's `memberships` row for the authenticated session. A route that needs a workspace the caller is not a member of returns **404 with a generic body**. It never returns 403 for that case, because 403 distinguishes "exists" from "does not exist" and hands an attacker the tenant graph.

**Why 404 and not 403, exactly.** ADR-0002 T2 line 39: "expect 403/404 (404 preferred over 403 to avoid existence oracle)". ADR-0007 line 54: "'404 not 403' to avoid existence oracles (ADR-0002 T2)". A 403 is reserved for "you are a member of this workspace but your role is too low" — a case where the caller already knows the resource exists. Conflating the two is the single most likely way for an implementer to reintroduce the oracle.

**Enforcement layers, all three required (ADR-0002 rule 5):**

1. **Route layer** — `Depends(require_role(...))` on the family; the handler receives a `Principal` and never a `workspace_id` parameter.
2. **Store layer** — every `Store` method takes `workspace_id: str` as its **first positional argument** and puts it in the `WHERE` clause. Methods that update/delete by id alone (`decide_approval`, `update_step`, `get_task`) change signature to `(workspace_id, id, ...)`; a store method that cannot be called safely without a tenant is a compile-visible break, not a review comment.
3. **Database layer** — RLS policies on every tenant table (ADR-0002 rule 4), plus a SQLAlchemy `Session` event that sets `SET LOCAL app.workspace_id` from `request.state.principal.workspace_id` in one choke point. Nothing in the request ever sets the GUC.

**Route family map.** "Floor" is the minimum role. "Object re-check" is the second, independent tenancy test the handler must perform after the family dependency passes.

| Route family (api.py lines) | Today | New behaviour | Floor | Object re-check |
|---|---|---|---|---|
| `GET /clients`, `GET /clients/{id}`, `POST /clients/{id}`, `PUT /clients/{id}`, `GET /clients/{id}/versions` (43–76) | `workspace_id` query param, default `'default'` | Tenant from session; the query param is removed. `POST /clients/{client_id}` keeps the caller-supplied client id but writes `workspace_id` from the principal. | `workspace_member` | `clients.workspace_id == ws` else 404; versions filtered by `workspace_id` too (ADR-0002 composite index). |
| `POST /providers/credentials` (77), `GET /providers` (88) | `workspace_id` query param | Tenant from session; **only `workspace_admin`** may write credentials; `GET /providers` lists profiles with capabilities but **never** key material (ADR-0008 line 27). | `workspace_member` read / `workspace_admin` write | `provider_credentials` composite PK `(workspace_id, provider_id)` already enforces it; add the check anyway (defense in depth). |
| `POST /media/images` (109), `POST /media/videos` (128), `GET /media/jobs` (148) | no tenant argument on the POSTs at all | Tenant from session on all three; `media_jobs` filtered by `(workspace_id)` and, when `workflow_id` is given, by `(workspace_id, workflow_id)`. Capability check (ADR-0008) runs *after* the tenant check. | `workspace_member` (submit), `workspace_member` (list) | `media_jobs.workspace_id`; `workflow_id` must belong to the tenant. |
| `POST /tasks` (153), `POST /tasks/{id}/run` (163) | `run_task` ignores tenant entirely | `create_task` stamps `workspace_id`; `run_task` loads the task **with** `WHERE workspace_id = :ws` and 404s if it is not the caller's. | `workspace_member` | `tasks.workspace_id`. |
| `POST /workflows/campaign` (168), `POST /workflows/campaign/create` (239), `POST /workflows/{id}/run` (247), `GET /workflows/{id}` (257), `GET /workflows` (264) | `run_full_campaign` and `get_workflow` never filter; `plan_campaign` takes `workspace_id` + `client_id` as query params | All tenant args removed; the client must belong to the tenant before a campaign is planned against it; `get_workflow` returns 404 for a foreign workflow. | `workspace_member` (read), `workspace_admin` (create/run — run burns BYO tokens) | `workflows.workspace_id`, and `workflows.client_id → clients.workspace_id`. |
| `POST /tasks/{id}/request-approval` (176), `POST /approvals/{id}/decision` (184) | `decide` updates by id, no tenant; `approved_by` is client-supplied | `decide` resolves the approval with `WHERE workspace_id = :ws` → 404; `approved_by` is set from `principal.user_id`, **never** from the body (ADR-0007 line 55). `client_approver` may decide only in its own workspace. | `workspace_member` (request), `client_approver` + `workspace_member`+ (decide — approver decides; admins may also decide) | `approvals.workspace_id` (the new column), plus `approvals.workflow_id → workflows.workspace_id`. |
| `GET/POST /connections` (226, 234), `GET/POST /artifacts` (290, 295) | `workspace_id` query param; `config_json`/`content_json` accept arbitrary client dicts | Tenant from session; `config_json` is redacted on write (secrets must not enter the connections table — ADR-0008 decision 8, flagged to security-engineer). | `workspace_admin` (write), `workspace_member` (read) | `connections.workspace_id`, `artifacts.workspace_id` (+ `workflow_id` ownership). |
| `GET /events` (269), `GET /messages` (274), `POST /messages` (279) | `workspace_id` query param | Tenant from session; `workflow_id`, when supplied, must resolve to a tenant-owned workflow. | `workspace_member` | `audit_events.workspace_id`, `agent_messages.workspace_id` (+ workflow). |
| `POST /print/preflight` (202), `POST /print/adapt-ratio` (209) | unauthenticated pure functions | Keep unauthenticated (no tenant data, no persistence) but rate-limit per IP in Phase 1b; document as the only unauthenticated POSTs. | — | none (stateless). |
| `GET /agents`, `/agents/{role_id}`, `/skills`, `/departments`, `/connectors/catalog` (32–41, 215, 222) | unauthenticated by design | **Stay unauthenticated** — reference data, ADR-0007 line 13. No change. | — | none. |
| `GET /health` (22), `GET /` (302), `/mtlogo.png` (307) | unauthenticated | `/health` gains `{"env": "dev"|"prod"}` and must never include a bypass banner in prod. `/` renders the login gate. | — | none. |
| `POST /auth/token` (25–30) | mints a token for any workspace/user with no credential check | **Deleted.** Replaced by `POST /auth/login`. The route must be gone, not deprecated — a deprecated minting endpoint is a live minting endpoint. | — | — |

**The two sentences an implementer must be able to recite:** *If it came from the request, it is not a tenant.* *If the caller is not a member, the answer is 404.*

## Contract 4 — Auth flow sequence

Conventions: all timestamps UTC; `sid` = session id; `ws` = `workspace_id` from `require_workspace`; every state change writes an `audit_events` row with `actor_user_id` + `workspace_id`.

### 4.1 Signup → verify → checkout → webhook → workspace → session

```
POST /auth/signup {email, password, name?}
  1. check_password_policy → 422 on failure.
  2. Normalise email. If users row exists:
       - active  → 200 "check your inbox" (indistinguishable from success; no enumeration)
       - invited → resend verification, same 200
       - disabled→ 200 same body (no signal)
     (Deliberately no 409 — account enumeration is a support/scam vector.)
  3. Create users row (status='invited', password_hash=argon2id), no workspace.
  4. issue_token(purpose='email_verify', ttl=48h) → email with link.
  5. Return 202 {email}. No session is issued. The user cannot log in yet.

GET /auth/verify-email?token=...
  1. consume_token(purpose='email_verify') — atomic; bad/expired/used → friendly
     "this link has expired, request a new one" page (no detail about why).
  2. In the SAME transaction: users.status='active', users.email_verified_at=now().
  3. Redirect to /signup/complete (choose plan) — still no session.

POST /auth/checkout {plan, success_url, cancel_url}
  1. require_session (user must be active + verified) — 401 otherwise.
  2. Create/find Stripe Customer (store stripe_customer_id on users→workspaces later).
  3. stripe.checkout.Session.create(mode='subscription', customer=..., line_items=[plan],
     client_reference_id=user_id, metadata={user_id, email}, success_url, cancel_url)
  4. Return {checkout_url}. Nothing is provisioned. No workspace row exists.
     (Failure → 502 with a retryable message; the user stays active+verified and can
      retry — this is the "Stripe is down" state and it is a valid resting state.)

Stripe redirects to success_url → the frontend polls
GET /auth/provisioning-status
  1. require_session; returns {state: 'pending'|'provisioned', workspace_id?} read from
     workspaces WHERE created_by_user_id = me. The redirect page must NOT optimistically
     show a workspace; the webhook is the only event that creates one.

POST /stripe/webhook   (public, no session; Stripe-Signature required)
  1. Read the RAW body bytes. Do not json.loads before verification.
  2. Verify Stripe-Signature: parse t= and v1=; reject if |now - t| > 300 s;
     HMAC-SHA256(f"{t}.{raw_body}", endpoint_secret) compared in constant time to v1.
     Any failure → 400, no processing, no logging of the body.
  3. Insert stripe_events(stripe_event_id=evt.id, ...) — PK conflict → return 200
     immediately (replay; already handled). This is the idempotency lock.
  4. Handle by type, inside one transaction:
     - checkout.session.completed / customer.subscription.created|updated:
         ws = workspaces row FOR UPDATE where stripe_customer_id = payload.customer
         if none: create workspaces(name, status='active', stripe_customer_id,
                  stripe_subscription_id, plan, provisioned_at=now(), created_by_user_id)
                  + memberships(user_id, ws, 'workspace_admin')
                  + backfill users→ nothing; mark stripe_events processed.
         if exists: update plan/status; never create a second workspace.
     - customer.subscription.deleted → workspaces.status='cancelled' (data retained
       per retention policy; PRD §5.5.4).
     - invoice.payment_failed → workspaces.status='past_due', dunning email queued.
  5. Return 200 quickly; heavy work (emails) is enqueued, not done inline.
  6. On any unhandled exception: stripe_events.status='failed', return 500 so Stripe
     retries with backoff. A 500 is safe; a 200 on a half-done transaction is not.

POST /auth/login {email, password, totp?}
  1. Rate limit: 5 failures / 10 min / (email, ip) → 429 + lockout row + audit +
     notification email (ADR-0007 line 46). Lockout response is 429, not 401.
  2. Unknown email → verify_password against a dummy hash (constant-ish time) → 401
     "Invalid email or password" (one message for both).
  3. status='disabled' → 401 same message. status='invited' → 401 "verify your email".
  4. Password OK + mfa_enrolled + no totp supplied → 200 {mfa_required: true, mfa_token}
     where mfa_token is a 5-minute single-use cookie-bound challenge (opaque, stored
     in mfa_challenges — or a signed short-TTL link token with purpose 'mfa'; either is
     acceptable, **frozen: signed link token, purpose='mfa', ttl=300s, jti tracked**).
     No session is issued.
  5. Password OK + (no MFA, or totp valid) → create session:
       sid = new_session_token(); store sessions(row with sha256, expires_at=+14d,
       idle=+12h, ip, user_agent); set_session_cookie; set_csrf_cookie;
       users.last_login_at=now(); audit 'login'.
     Session fixation: always a **new** sid on login; never reuse.
  6. verify_totp failure → 401 + audit; 5 failures → require recovery code path.
  7. Optional 'remember me' unchecked → session Max-Age = idle 12 h instead of 14 d.

GET /auth/me → Principal as JSON (never the token hash, never the secret).
POST /auth/logout → revoke current session (revoked_at, reason='logout'), clear cookies,
  audit. Idempotent: logging out twice returns 200.
GET /auth/sessions → own sessions (id, created_at, last_seen_at, ip, user_agent, current?)
DELETE /auth/sessions/{sid} → revoke own session (404 if not yours — no oracle).
POST /auth/mfa/challenge {code} → consumes the mfa_token, requires a valid TOTP or
  recovery code, issues the session. (Separate endpoint so the password is not replayed.)

POST /auth/password-reset {email}
  1. Always 200 "if an account exists, an email is on its way" (no enumeration).
  2. If active: issue_token('password_reset', 30 min) → email. Everywhere single-use.
POST /auth/password-reset/confirm {token, new_password}
  1. check_password_policy → 422.
  2. consume_token('password_reset') + hash_password + users.password_hash update +
     **revoke all sessions** (revoked_reason='password_change') in one transaction.
  3. audit 'password_reset'; email confirmation "your password was changed".
```

### 4.2 Invite → accept

`POST /workspaces/{ws}/invites {email, role}` (workspace_admin) → invite row + token_link(7 d) → email. `GET /auth/invites/{token}` (unauthenticated, renders accept page) → `POST /auth/invites/accept {token, name, password}` → consume token, create user if absent (or attach to existing **active** user), membership row, status='active', session issued, audit. An invite for an email that already belongs to another workspace adds a membership; it never merges or reassigns accounts. Re-using a consumed invite → friendly error.

### 4.3 Refresh

There is no refresh token. "Refresh" = `require_session` touching `last_seen_at` (idle 12 h) with an absolute cap of 14 days. When the absolute expiry hits, the user re-authenticates. (Alternative 1 explains why this is deliberate.)

### 4.4 Logout, session revoke, admin disable

`logout` revokes one session; `DELETE /auth/sessions/{sid}` revokes another of yours; a workspace_admin revoking a member's sessions is `DELETE /workspaces/{ws}/members/{user_id}/sessions` (audit, reason='admin_disable'); disabling a user (`users.status='disabled'`) revokes **all** sessions in the same transaction. Every revoke takes effect on the next request because `require_session` reads the DB every time.

### 4.5 Stripe webhook idempotency & replay (explicit)

- Signature: `Stripe-Signature: t=...,v1=...`; HMAC-SHA256 over `f"{t}.{raw_body}"` with the endpoint's signing secret from SSM (`/agency-os/prod/stripe-webhook-secret`). Constant-time compare. Tolerance ±300 s. Missing/invalid → 400.
- Replay: `stripe_events.stripe_event_id` is the PK; insert-first, then process. A duplicate delivery returns 200 without re-processing. A replayed *old* event (valid signature, outside tolerance) is rejected by the timestamp check; a replayed event inside tolerance but already in `stripe_events` is a no-op.
- Ordering: events can arrive out of order (`updated` before `created`). The handler must be **state-machine safe**: `workspaces` transitions are monotonic (`pending → active → past_due → cancelled`), and an `active` workspace receiving an older `pending` event ignores it. `processed_at`/`status` make the current state auditable.
- Unknown event types: record in `stripe_events` with `status='processed'`, take no action, return 200 (Stripe sends types we may not handle yet; a 400 causes retries and noise).

## Failure modes and rollback

| Failure | Behaviour | Why not the alternative |
|---|---|---|
| **Stripe API/Checkout unavailable at signup** | User is created + verified but has **no workspace**. `POST /auth/checkout` returns 502 with "we could not start checkout, please try again"; the account is fully resumable. | Rejected alternative: create the workspace at signup and "fix billing later". That produces a live tenant using the product without payment — the exact half-provisioned state this ADR exists to prevent (PRD §6.6 ties workspace provisioning to Stripe confirmation). |
| **Stripe webhook never arrives** (network, misconfig) | `workspaces` stays absent; user is stuck at "pending". Mitigation: a reconciliation cron (`GET /v1/checkout/sessions/{id}`) re-drives provisioning for sessions older than 10 min; the `provisioning-status` endpoint reports `pending` honestly, never a fake workspace. | A client-side "I paid" button that provisions would trust the browser; rejected. |
| **Webhook arrives twice / replayed** | `stripe_events` PK conflict → 200 no-op. | Processing without the insert-first lock would double-create workspaces; rejected. |
| **Webhook arrives out of order** | Monotonic state machine ignores stale transitions; `updated_at`/`processed_at` record the last applied state. | Last-write-wins blindly would flip an `active` tenant back to `pending`; rejected. |
| **Webhook handler partially fails** (email enqueue throws) | Whole transaction rolls back, `stripe_events.status='failed'`, 500 → Stripe retries. Emails are enqueued in the same transaction (outbox row) so a rollback also rolls back the enqueue. | Doing the email inline after commit loses the email silently on crash; rejected. |
| **Provider/DB unavailable** | `require_session` cannot read `memberships` → 401? No: **503** with retry-after. A 401 on a DB outage would log users out; a 500 is indistinguishable from a bug. | Returning 401 is the classic "auth outage logs everyone out" failure; rejected. |
| **Session DB row missing but cookie present** | 401 + clear cookie. | Treating it as a valid stateless token would reintroduce the JWT-session flaw; rejected. |
| **argon2 verify raises (corrupt hash)** | `verify_password` returns False; login 401 + audit `auth_failure` with reason `corrupt_hash`; ops alert. | Letting it 500 leaks that the row exists; rejected. |
| **Migration fails mid-chain** (e.g. backfill leaves NULLs) | Alembic transaction rolls back; the revision aborts loudly; SQLite file untouched; `AGENCY_DATABASE_URL` can be unset to return to the previous DB. | Auto-assigning orphans to `'default'` would silently cross-tenant-share data; rejected (ADR-0003 line 44). |
| **Old Fernet key not rotated at cutover** | Old ciphertext remains readable only by the burned key — treated as plaintext by anyone who has `.env`. Re-encrypt job is mandatory and blocking for Phase 1 exit. | "Rotate later" is how the current `.env` key became a permanent liability; rejected. |

**Rollback plan (migration).**

1. The SQLite path stays first-class: `AGENCY_DATABASE_URL` unset → `AGENCY_DATABASE_PATH` (default `./agency_os.db`) as today; set → `postgresql+asyncpg://…/agency_os` (ADR-0003 line 30). Every identity revision is written with `IF NOT EXISTS` / dialect guards so it applies to both.
2. Before the PG cutover: `aws rds create-db-snapshot` + file copy of `agency_os.db`; both retained 90 days (ADR-0003 line 49).
3. Rollback = point `AGENCY_DATABASE_URL` at the pre-migration snapshot (or unset it and restore the `.bak` file), restart, re-run the smoke suite (health, one workspace round-trip, login). No down-migration is required for v1 because no v1 data is irreplaceable; if a down-migration is written it must be tested on a copy.
4. Rollback of the auth layer specifically: `POST /auth/token` is gone, so "roll back to the old auth" means "roll back the deploy", which is why the deploy is a single unit and the old code is not left reachable behind a flag. A feature flag that re-enables a token-minting endpoint is not an acceptable rollback.

**Security note for reviewers (per the security-awareness rule):** `/stripe/webhook` and `/auth/signup`, `/auth/login`, `/auth/password-reset` are intentionally unauthenticated network endpoints. They are protected by a Stripe signature, rate limiting, and constant-time/indistinguishable responses respectively — not by a session. `/print/*` is the only unauthenticated *state-changing* endpoint without a signature, and it is stateless; it must be rate-limited per IP before Phase 1 exit.

## Options considered and rejected

1. **JWT-only sessions (hardened, 15-min TTL + refresh token).** Stateless, no `sessions` table. Rejected: revocation becomes eventual (up to 15 min of a disabled operator's access), refresh tokens reintroduce server-side state anyway, and ADR-0007 line 81 already rejected this for cross-tenant operators. The session table is 13 columns and one index; the operational saving is not worth the security regression.
2. **Server-side sessions with *no* JWT at all.** The purist reading of ADR-0007. Rejected as *absolute*: ADR-0007 line 38 and ADR-0004 line 30 both keep JWT for a narrow purpose (magic-link/short-TTL), and email verification + reset need a signed, self-contained, tamper-evident link that survives a DB read. Contract 1.5 keeps JWT for exactly that and nothing else.
3. **`identities` table deferred to M6 (don't create it now).** Rejected: ADR-0007 line 65 requires it schema-ready; creating an empty table in Phase 1 is cheaper than a migration that rewrites `users` during the SSO milestone. Created unused, with a CI check that it stays empty.
4. **Per-request membership lookup vs. claims-only authorization.** Rejected claims-only: it is what today's code does (a claim is trusted for 24 h), and ADR-0007 line 53 forbids it — disable must be instant.
5. **Magic-link / passwordless for client approvers in M1.** Deferred, not rejected (ADR-0007 line 91, open question 3). Phase 1 ships password+TOTP-capable approvers; a magic-link is an additive second credential later. Recording it here so an implementer does not build a half-magic-link path "because the ADR mentioned it".
6. **Phone/OTP (SMS) as the second factor.** Rejected for v1: adds a paid dependency (SNS/Twilio), a phone-number PII store, SIM-swap risk, and per-message cost against a $0–100/mo cap (PRD §9.1 Q4). TOTP covers the same threat model with zero marginal cost and no new PII.
7. **Passkeys/WebAuthn as the primary factor.** Rejected for v1 (ADR-0007 line 65): platform authenticators are still uneven in 2026, and the recovery story for a lost device is worse than TOTP+recovery codes at this scale. Design the login UI so a passkey can be added as a second factor later without a schema change (the `identities`/`mfa_enrollments` shape already allows a `webauthn_credential` table).
8. **SSO in M1 (Google Workspace / Entra).** Rejected by the owner 2026-11-20 (PRD §9.1 Q7, ADR-0007 line 93). Not re-litigated: M1 is email+password+TOTP; `identities` stays reserved.
9. **Invite-only signup (the pre-11-20 default).** Rejected by the owner (PRD §10, ADR-0007 line 89). This ADR keeps the invite machinery for *member* invitations, which is a different feature from invite-only *signup*.
10. **Email verification *after* Stripe (checkout first, verify later).** Rejected: it lets an unverified address create a paying workspace, and the "verify before Stripe" ordering is the owner's locked decision (ADR-0007 line 89). Verification-first also gives a clean "no workspace until payment" invariant.
11. **Provision the workspace at signup, attach billing on webhook.** Rejected: it is the half-provisioned state in reverse — a tenant can use the product, accumulate artifacts and BYO keys, and never pay. The webhook is the only event trusted to create a workspace (Decision 6).
12. **Magic-link for approvers as the *only* approver credential.** Rejected for v1: approvers are the least technical persona, but a link in an email is a bearer token in a mailbox, and the approval action is legally meaningful (PRD §5.2). Password + optional TOTP is the uniform floor; the link is a later convenience.
13. **argon2id vs bcrypt.** argon2id chosen (ADR-0007 line 90 recommendation). bcrypt is memory-hard but not as configurable per-cost-unit; passlib's bcrypt backend has a 72-byte truncation that is a footgun for a 200-char policy. Not re-litigated.
14. **`AGENCY_MASTER_ENCRYPTION_KEY` = sha256(passphrase) (status quo).** Rejected (ADR-0004 line 13, 24): unsalted, no work factor, and it trains reviewers that hand-rolled KDFs are acceptable. The new rule (urlsafe-b64 32 bytes, fail closed) makes the key an opaque high-entropy value whose only job is to be a Fernet key.
15. **`SecretVault` migrating to KMS envelope encryption now.** Deferred to the ADR-0004 implementation milestone, not rejected (ADR-0004 line 25). Phase 1's Fernet path is the *interim*: it removes the sha256 derivation and the plaintext `.env` key, but the KMS migration is what actually delivers per-tenant crypto-context binding. **This deferral is the single largest known gap between this ADR and ADR-0004 and must be closed before Phase 2.**

## Consequences

**Positive.** Three engineers can write code against a fixed signature set without a meeting. The tenancy rule reduces to one sentence and two tests (T1/T2), so the isolation suite in ADR-0002 becomes a mechanical gate rather than a reading exercise. Deleting `/auth/token` and the `dev-token` branch removes the two bypasses that make every other control decorative today. argon2id + revocable sessions + TOTP + recovery codes turn "security-theater" into a reviewable perimeter for the first pilot security conversation. Keeping the SQLite path viable means a failed RDS/network setup does not block development, and `AGENCY_DATABASE_URL` remains the single switch (ADR-0003).

**Negative / costs.** The `sessions` table is read on every request (~1 SELECT + 1 UPDATE throttled to 60 s) — fine at pilot scale, a cache candidate later, and *never* a reason to put claims back in the cookie. `workspace_id` threading changes the signature of most `Store` methods, which is a wide but shallow diff. The webhook contract is stateful and must be tested against Stripe CLI fixtures, not unit-tested only. Email deliverability is now on the critical path for signup and reset (ADR-0007 line 75): SPF/DKIM and a monitored bounce rate are Phase 1 exit items, not nice-to-haves. The dual Fernet→KMS story means two secrets systems exist briefly; the runbook must say when the first one is deleted.

**Operational cost.** One RDS `db.t4g.micro` (ADR-0003), one KMS CMK + SSM SecureString parameters (ADR-0004, ~$1–2/mo), SES for transactional mail (~$0.10/1k, effectively free at pilot volume), Stripe fees per subscription. No new service, no Redis, no queue beyond ADR-0006's Postgres jobs.

## Open questions for the owner

1. **AWS account access for KMS/SSM/IAM** (ADR-0004 Q1, ADR-0003, PRD §9.1 Q4). *Recommendation: grant it now — this is the only question that blocks Phase 1 from starting rather than finishing.* If never answered: `load_jwt_secret` and `_load_fernet_key` fail closed in `AGENCY_ENV=prod`, so the app runs only with `AGENCY_ENV=dev` and a local `.env`; Phase 1 can be built and tested locally but cannot be deployed or store a real provider key, and the Phase 1 exit gate cannot be signed off.
2. **SES sending domain and sender identity** (ADR-0007 Q6). *Recommendation: a dedicated `mail.mtadv.com` subdomain with SPF/DKIM, sender "Agency OS <no-reply@mail.mtadv.com>", administered by whoever owns DNS.* If never answered: email verification and password reset cannot be delivered → signup is unusable → the whole self-serve funnel is dead in production. This is the second hard blocker. (A temporary fallback is SES in sandbox mode with verified recipient addresses — fine for a friendly pilot, not for launch.)
3. **Session absolute expiry = 14 days** (ADR-0007 Q8; 30 friendlier, 7 stricter). *Recommendation: 14 days absolute / 12 h idle, as frozen in Contract 1.3.* If never answered: implementers default to 14/12; changing it later is a config constant and a copy change, not a migration.
4. **argon2id approval** (ADR-0007 Q2). *Recommendation: approve — Contract 1.2 freezes m=64 MiB, t=3, p=4 and drops passlib/bcrypt.* If never answered: implementers ship argon2id as specified; the only cost of a later "no" is swapping one function body.
5. **Break-glass notification policy** (ADR-0007 Q7). *Recommendation: notify the client by email after every operator access, with actor, reason, ticket and duration; no regulated segment gets an operator-free mode in v1 (there are none in the target market).* If never answered: the break-glass path ships with audit-only and the notification hook left unimplemented — which is acceptable for pilot but must not be described as "disclosed" in a DPA.
6. **Stripe sandbox/live key custody** (not in the brief, raised because the webhook secret is needed at boot). *Recommendation: same SSM path, `/agency-os/prod/stripe-{secret,webhook-secret}`, restricted to the app role.* If never answered: no webhook verification is possible → no workspace provisioning → no Phase 1 exit.

## Traceability matrix

| Requirement | Source | Where satisfied in this ADR | Verifying gate |
|---|---|---|---|
| Server-side sessions, opaque token, 256-bit, sha256 stored, 14 d absolute / 12 h idle | ADR-0007 line 38 | Contract 1.3, 2.5, §4.3–4.4 | Unit: `new_session_token` length/entropy; integration: cookie is HttpOnly+Secure+Lax; test: idle expiry revokes at 12 h, absolute at 14 d |
| `dev-token` bypass removed | ADR-0007 line 49 | Contract 1.12 (deletion list) | CI grep gate for `dev-token`; test: literal `dev-token` → 401 |
| `/auth/token` token-minting endpoint deleted | ADR-0007 line 12, api.py 25–30 | Contract 3 route map | Test: `POST /auth/token` → 404/405; route absent from OpenAPI |
| Authorization = per-request membership lookup, not claims | ADR-0007 line 53 | Contract 1.3 `require_session`/`require_workspace`, 1.2 `roles_for` | Test: disable user → next request 401 without waiting for token expiry |
| Object-level tenancy with 404-not-403 | ADR-0007 line 54, ADR-0002 T2 (line 39) | Contract 3 + route map | ADR-0002 T1/T2 matrix run per PR; test asserts 404 for foreign ids on every family |
| `approvals.workspace_id` + `workflow_steps.workspace_id` | ADR-0002 rule 2, ADR-0003 line 31 | Contract 2.12 | ADR-0002 T4 meta-test (non-null workspace_id) + T6 backfill checklist (0 NULLs) |
| `users`, `memberships`, `sessions` schema (incl. `identities` reserved) | ADR-0007 lines 36–37, 65 | Contract 2.1–2.3, 2.11 | Alembic upgrade on a copy of `agency_os.db` succeeds; CI check `identities` empty |
| argon2id, drop passlib/bcrypt, OWASP params | ADR-0007 lines 36, 62 | Contract 1.2 | Test: hash starts `$argon2id$`, verify round-trip, `passlib` absent from lockfile |
| Password policy ≥12 chars, no composition, breach list offline | ADR-0007 line 48 | Contract 1.4 | Unit tests: 11 chars → reject; `Password123!` in list → reject; no network call (monkeypatch socket) |
| TOTP RFC 6238, stdlib only | ADR-0007 line 47, PRD §6.1 | Contract 1.7 | Test vectors from RFC 6238 Appendix B (`sha1`, 8 digits variant adapted) pass; `pyotp` absent from deps |
| Recovery codes: 10, hashed, single-use | ADR-0007 line 77 | Contract 1.8 | Test: reuse → False; count ≤3 triggers warning |
| MFA mandatory for agency_admin/operator | ADR-0007 line 47 | Contract 1.7 + route floors | Test: operator without TOTP cannot complete login |
| Password reset revokes all sessions | ADR-0007 line 48 | §4.1 step 3 | Test: reset → previous session cookie → 401 |
| Login rate limit 5/10 min, 15-min lockout, audit | ADR-0007 line 46 | §4.1 login steps 1–2 | Test: 5 failures → 429 + `login_attempts` row + audit event |
| Open self-serve signup, email verify before Stripe | ADR-0007 line 89, PRD §5.5.1 | Decisions 6, §4.1 | Test: unverified user → `/auth/checkout` 401; no workspace before webhook |
| Workspace provisioned only by verified webhook | PRD §6.6, ADR-0007 line 89 | Decisions 6–7, §4.1, §4.5 | Test: duplicate delivery creates one workspace; bad signature → 400; out-of-order event ignored |
| Stripe webhook signature + replay + `stripe_event_id` uniqueness | ADR-0008 decision 2 (ordering), PRD §6.3 | Contract 2.10, §4.5 | Test: tampered body → 400; replayed `evt_` → 200 no-op; forged timestamp → 400 |
| `AGENCY_MASTER_ENCRYPTION_KEY` urlsafe-b64 32 bytes, fail closed, no sha256 | ADR-0004 lines 13, 24 | Contract 1.9 | Test: missing/short/malformed key → process exits with the generation hint; `sha256(` absent under `src/` |
| Old `.env` key burned at cutover | ADR-0004 line 39 | Contract 1.9 cutover obligation | Runbook + one-shot re-encrypt job; Phase 1 exit checklist item |
| JWT secret from SSM, no fallback | ADR-0004 line 30, ADR-0007 line 57 | Contract 1.10 | Test: prod boot without SSM → `JWTSecretMissingError`; grep for `fallback-secret-for-dev-only` |
| Session cookie flags + CSRF + security headers | ADR-0007 lines 45, 63–64 | Contract 1.3, 1.11 | Test: `Set-Cookie` contains HttpOnly/Secure/SameSite=Lax; POST without `X-CSRF-Token` → 403 |
| `workspace_id` never from request | ADR-0002 rule 1/5 | Contract 3 | Grep gate: no `workspace_id: str =` query params; T2 matrix with `?workspace_id=attacker` ignored |
| `store` methods require tenant as first positional arg | ADR-0002 rule 5 | Contract 3 layer 2 | Type-check / grep: no `def get_task(self, task_id` shape; T1 store matrix |
| `audit_events.actor_user_id` + `actor_type` + `break_glass` | ADR-0007 line 39, 56 | Contract 2.13 | Test: every auth event writes a row with a non-null actor |
| Migration idempotent, SQLite path intact | ADR-0003 lines 29–34, 41–49 | Decision 10, §Failure modes, Contract 2.12 | CI: `alembic upgrade head` on SQLite copy twice succeeds; `INSERT OR REPLACE`/`AUTOINCREMENT` grep gate |
| `POST /print/*` only unauthenticated mutating routes, rate-limited | this ADR | Contract 3 route map, security note | Test: unauthenticated preflight works; 429 after N per IP |
| Security headers / CSP | ADR-0007 line 63 | Contract 1.11 | Test: every response carries the five headers |

## Out of scope (v1 / this ADR)

- KMS envelope encryption for provider keys (ADR-0004's target state) — this ADR only fixes the interim Fernet key handling and *requires* the KMS migration before Phase 2.
- Magic-link authentication for approvers; passkeys/WebAuthn; SSO/OIDC/SAML; SCIM.
- Break-glass tooling beyond the `break_glass` audit column (ADR-0007 line 56; implemented in the support-tools phase).
- Per-workspace row quotas, IP allowlisting for operators, session anomaly detection.
- The additional department deferred out of v1 (ADR-0002 out-of-scope; unchanged here).
- Token resale or any inference metering path (ADR-0008, permanently out).