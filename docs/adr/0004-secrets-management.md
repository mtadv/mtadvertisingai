# ADR-0004: Secrets management — retire plaintext `.env` Fernet master key; SSM Parameter Store + KMS envelope encryption

- Status: Proposed (2026-11-19). Design record only — nothing in this ADR is implemented.
- Deciders: user (BYO-key/subscription locked; admin of AWS account pending ADR-0001 Q2); solution-architect (author). Requires security-engineer review before merge of any code touching this path.
- Date: 2026-11-19
- Related: ADR-0003 (Postgres), ADR-0005 (Adobe runner — never stores CC-independent secrets), ADR-0007 (JWT/session secrets), ADR-0008 (provider keys usage path), `src/agency_os/security.py`, `.env` / `.env.example` (repo root — `.env` contains a live `AGENCY_MASTER_ENCRYPTION_KEY`; repo is not git)

## Context

Current state (verified by reading the files, not from memory):

- `src/agency_os/security.py`:
  - `MASTER_KEY` (from `config.py: MASTER_KEY = os.getenv("AGENCY_MASTER_ENCRYPTION_KEY", "")`) is used to **derive** the Fernet key via `hashlib.sha256(raw_key).digest()` → `base64.urlsafe_b64encode` (custom derivation, not a KDF with salt — deterministic, unsalted, no work factor).
  - `SecretVault.encrypt/decrypt` wrap that Fernet instance. All provider API keys stored by `save_provider()` in `provider_credentials.encrypted_key` are ciphertext under this one master key.
  - JWT signing secret falls back to `MASTER_KEY` then to literal `"fallback-secret-for-dev-only"`; `ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 24` (24 h); HS256.
  - `dev-token` literal returns `{"sub": "dev-user", "workspace_id": "default", "role": "admin"}` — an unauthenticated admin bypass.
  - `passlib` and PyJWT are imported but **not declared** in `requirements.txt` / `pyproject.toml` (ambient environment only).
- `.env` (repo root, not git — but untracked ≠ safe: any backup/sync copies plaintext) contains a **real** `AGENCY_MASTER_ENCRYPTION_KEY` (confirmed present, value not printed), plus `.env.example` documenting the Fernet workflow. README instructs developers to paste a Fernet key into `.env`.
- Fernet gives authenticity and confidentiality under the master key, but: (a) the master key is a single static secret in a plaintext file; (b) compromising it decrypts **every** tenant's stored provider keys; (c) no rotation story (re-encrypting all rows by hand is untracked operational toil); (d) no audit of who decrypted what (CloudTrail absent); (e) the custom SHA-256 derivation adds no protection and signals "hand-rolled crypto" to any reviewer.
- The locked model (2026-11-18): **BYO keys, subscription-only, no token resale**. Tenant keys are the highest-value secret class in the system — a leak exposes tenants' paid model accounts and their workloads' data.

## Decision

1. **Retire the `AGENCY_MASTER_ENCRYPTION_KEY` / Fernet-derivation path entirely.** Delete `SecretVault`'s custom KDF; remove the fallback secrets ("fallback-secret-for-dev-only", "fallback-master-key-for-dev"). `security.py` crypto code is rewritten (Phase 1).
2. **Provider API keys: envelope encryption via AWS KMS, one CMK** (e.g. `alias/agency-os/provider-keys`), symmetric. The app does **not** hold a data key; instead it calls `kms:Encrypt`/`kms:Decrypt` per operation with **encryption context** `{"workspace_id": ws, "purpose": "provider-api-key", "provider_id": pid}`. KMS encryption context is authenticated additional data — a ciphertext blob from workspace A cannot be decrypted under workspace B's context, and policy conditions can enforce it. KMS ciphertext (API keys ≤ 4 KB) fits the direct `Encrypt` limit — **no local data-key handling, no Fernet, no master key in the app**.
   - `provider_credentials.encrypted_key` becomes `key_ciphertext` (base64 KMS blob) via the Alembic chain (ADR-0003 Stage A tolerates the rename — the column is opaque to SQL). Migration: for each existing row, decrypt once with old Fernet (transitional code path, feature-flagged, removed after one deploy), re-encrypt with KMS, store. Then delete old code.
   - **Caching**: decrypted keys cached in-process for ≤ 15 minutes (bounded LRU) to avoid a KMS call per agent step; cache is process memory only, never disk/log.
   - **IAM**: app role gets `kms:Encrypt`, `kms:Decrypt` on the CMK **with encryption-context condition**; `kms:GenerateDataKey` NOT granted (direct-encrypt design); `cloudtrail` data events on the CMK ON.
3. **Application config secrets** (JWT/session signing secret, webhook signing secrets, Postgres password if Dockerized, or none if RDS): **SSM Parameter Store, type `SecureString` (KMS-encrypted under `alias/agency-os/app-config`)**, standard tier (free). Read at boot (and on rotation signal) into memory; never logged; never in `.env` in production. Dev uses a git-ignored local `.env` with clearly dummy values and `AGENCY_ENV=dev`; the app **fails fast** in `AGENCY_ENV=prod` if any fallback/dev secret is detected or if `AGENCY_ENV` is unset and env looks production-like.
4. **JWT**: keep **HS256** (single service, single issuer) but the secret comes from SSM (`/agency-os/prod/jwt-secret`, 64 random bytes), rotation procedure = dual-accept window (validate against current + previous for 10 minutes) then revoke old. Move off 24 h tokens per ADR-0007 (opaque server-side sessions; JWT only for the magic-link approver flow if we choose it, short-TTL). Clock skew ≤ 60 s enforced.
5. **Rotation**:
   - KMS CMK: enable **automatic annual rotation** (AWS-managed backing keys). Re-wrap is implicit (KMS handles); no app action.
   - App-config params: rotate JWT secret on schedule (90 d) + on suspicion; webhook secrets per-connector (ADR-5x later); Postgres password via RDS rotation help (Secrets Manager auto-rotation if Option B of ADR-0003 is adopted — otherwise manual 90 d runbook).
   - Provider keys themselves: tenant-owned; UI shows "last rotated at" (we can't force tenant rotation; we *can* detect provider 401s and mark the connection `needs_reauth`).
6. **Dev / prod split**:
   - Dev (`AGENCY_ENV=dev`): LocalStack KMS or a clearly marked dev-only CMK in a dev account/profile; SSM local file (`aws-parameter-store` emulator or plaintext dummy) with `dev-` prefixes; loud banner in `/health` (`{"env": "dev"}`); **never** the production CMK/profile.
   - Prod (`AGENCY_ENV=prod`): IAM instance profile only (no AWS keys in env files at all); instance role can `ssm:GetParameter` on exact `/agency-os/prod/*` ARNs (path-based deny elsewhere), `kms:Decrypt` on the two aliases, `cloudtrail`-logged. No human holds app prod credentials day-to-day; break-glass = user's own IAM with MFA + ticket, all KMS/SSM reads alerted.
   - CI: if repo becomes git (Phase 0), add `gitleaks`-style secret scanning; `.env` added to `.gitignore`; `.env.example` keeps only placeholders.
7. **Compromised-material handling**: the current `.env` master key and every provider key encrypted under it (there are no production ones, only dev ones in `agency_os.db`) are treated as burned: after cutover, re-prompt for any real keys a developer pasted; rotate the released dev key; document in runbook.

## Consequences

Positive:
- No master key in the repository, in the image, or in the environment — compromising the host does not yield tenant keys; compromising KMS policy requires IAM-level action that CloudTrail logs.
- Per-call decryption + context binding gives tenant A / tenant B cryptographic non-interchangeability, reinforcing ADR-0002 at the crypto layer.
- Rotation becomes a runbook, not a data migration; annual CMK rotation is automatic.
- Compliance posture (SOC2-ish later): managed HSM-backed keys, auditability, least-privilege IAM — necessary evidence for B2B pilot conversations.

Negative / costs:
- Dependency on AWS KMS (availability = dependency of provider calls; mitigated by in-process cache + KMS's own 99.99%; document in runbook).
- ~$1/mo per CMK + negligible per-request cost (≈ $0.03/10k decrypts — effectively free at pilot volume).
- App boot fails hard if KMS/SSM unavailable — correct posture, but dev ergonomics require the dev profile to work offline (LocalStack) — accepted.
- The transitional dual-decrypt code path is a temporary liability; scheduled for deletion in the same release.
- IAM/policy design is reviewable infrastructure-as-code; must be reviewed by security-engineer (Phase 1 gate).

Risks:
- Mis-scoped KMS policy could allow cross-tenant decrypt — mitigate with encryption-context condition in policy (`kms:EncryptionContext:workspace_id` present) — write policy from a template, security review mandatory.
- Over-broad instance role (`kms:Decrypt *`) — mitigate with alias-scoped access and condition keys; audit with IAM Access Analyzer.
- Dev key leakage into prod image — mitigate with separate build args and fail-fast validation.
- `.env` remains on disk during transition — mitigate by deleting it after cutover; repository was never committed to git (verified: not a repo), so exposure is local-machine only.

## Alternatives considered

1. **HashiCorp Vault (self-hosted).** Proper design, but a whole second system to run, patch, back up, and monitor — impossible for an AI-agent-only team at this budget. Rejected.
2. **AWS Secrets Manager for everything.** Costlier ($0.40/secret/mo + per-10k API calls) than SSM for low-churn params; superior only for its RDS-password auto-rotation — adopted *only* for the Postgres master password if ADR-0003 Option B is confirmed; everything else SSM. Not chosen as the single store.
3. **Keep Fernet, move master key to SSM/KMS only (minimal change).** Halves the problem: key still a bearer token with app-side custody; no per-tenant context binding; KMS as a glorified key store wastes its main feature (crypto-context). Rejected in favor of direct KMS encrypt/decrypt — simpler app, stronger guarantees.
4. **Envelope with per-tenant data keys (KMS GenerateDataKey → per-tenant Fernet keys stored encrypted in DB).** Stronger tenant crypto-shredding story (destroy tenant's data key = cryptographic erasure for GDPR deletes) — worth considering for a *future* ADR when tenant deletion requests actually exist; adds key-management complexity now. Deferred (not rejected).
5. **K8s External Secrets Operator / CSI.** No Kubernetes (ADR-0001). Rejected.

## Open questions for human decision

1. **AWS account ownership & admin** (needed to create CMKs/SSM/IAM) — same as ADR-0001 Q2; without it Phase 1 cannot land.
2. **Do you approve the current `.env` master key being treated as burned** (rotate/re-enter any real keys pasted during dev)? Recommended yes.
3. **RDS rotation**: adopt Secrets Manager auto-rotation for the Postgres master password (adds ~$0.40/mo) or manual 90-day rotation? (Ties to ADR-0003 Q1.)
4. **Incident contacts for KMS alerts** (decryption anomaly alarm: who gets paged — you, or you + technical-lead agent with your approval)?
5. **Stripe/billing secrets** live under this same scheme later — confirm `/agency-os/prod/stripe-*` path convention now to avoid a second secrets system.
6. **MMR for erasure**: is crypto-shredding (per-tenant data keys) a v1 requirement from any pilot DPA, or can it wait for the first enterprise ask? (Recommend wait; see Alternative 4.)

## Out of scope (v1)

- **The additional department the user wants later — explicitly deferred; v1 stays at 14 departments / 69 roles.** No new secret classes beyond providers/apps/Postgres/Stripe.
- Per-tenant data-key envelope (Alternative 4), HSM-backed custom key stores, CloudHSM.
- Certificate management (ACM covers TLS; no custom CA in v1).
- Secret rotation automation daemons (Lambda rotators) — manual runbooks until scale demands.
- Vault Enterprise / PKI-as-a-service.
