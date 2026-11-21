# ADR-0007: Identity, authentication & authorization — tenant users, agency operators, client approvers; server-side sessions; RBAC

- Status: Proposed (2026-11-19). Design record only — nothing in this ADR is implemented.
- Deciders: user (multi-tenant SaaS + isolation locked); solution-architect (author); security-engineer **must review** before the auth code ships; product-designer for UI flows (white/black MT Advertising look).
- Date: 2026-11-19
- Related: ADR-0002 (workspace tenancy), ADR-0004 (JWT/session secrets in SSM), ADR-0006 (cancel authority), ADR-0008 (capability checks), ADR-0001 (web served from same process), `src/agency_os/security.py`, `src/agency_os/api.py`, `docs/PRD_v1.md` §2, §6.8

## Context

Security as found (all verified in-repo):

- `security.py`: `AuthManager` issues **HS256 JWTs valid 24 h** (`ACCESS_TOKEN_EXPIRE_MINUTES = 60*24`); secret = `AGENCY_JWT_SECRET` or **`MASTER_KEY`** or literal **`fallback-secret-for-dev-only`**. `get_current_user` returns `{"sub":"dev-user","workspace_id":"default","role":"admin"}` for the literal token `dev-token` — a **hard-coded admin bypass present in production paths**. `workspace_isolation()` only compares the workspace claim to a *query parameter* (`?workspace_id=`), so isolation is per-request-string, not object-resolved consistently (e.g., `decide_approval` updates `approvals` by ID with no tenant predicate at all — see ADR-0002).
- `api.py`: `POST /auth/token` **mints a token for any `workspace_id`/`user_id` you pass, no credential check** ("Simplified for the current transition"). Unauthenticated `GET /agents`, `/skills`, `/health` are by design (reference data). `/` dashboard `GET` is unauthenticated by intent (it should stay that way — it renders the login gate, not data). Everything else depends on `get_current_user`, but given the token-minting endpoint + `dev-token`, that is security-theater today.
- No `users`/`sessions`/`roles`/`memberships` tables exist. No password flows, no reset, no MFA, no rate limiting, no lockout, no CSRF tokens, no security headers, no audit of logins. bcrypt via passlib is imported but passlib/PyJWT are **undeclared dependencies**. README's own warning: bind to localhost only. There is no SSO — correct to defer, but the design must not foreclose it.
- Locked UI look-and-feel applies here: login / approval screens are MT Advertising white-on-black, friendly, "talk like a human agency", ChatGPT-like — not a dark neon robot face. WCAG 2.1 AA is the quality floor.

Personas (PRD §2): (P1) client marketing lead — buyer/user, workspace-scoped; (P2) agency operator (MT Advertising staff) — cross-tenant with audit; (P3) client approver — the person who clicks approve/reject on the final campaign package, possibly non-technical; (P4) agency_admin — account/billing owner. A single "admin" role is not sufficient.

## Decision

**A small, boring, server-side-session RBAC model — no OAuth/SSO yet, no JWT microservices.**

### Principals & roles (v1 set)

| Role | Scope | Can |
|---|---|---|
| `agency_admin` | Global (MT Advertising) | Everything, incl. tenant lifecycle, billing plan changes, operator management; **cannot** read tenant content except via audited break-glass (ADR-0002 §6) |
| `agency_operator` | Global | All-tenant operational access (watch runs, failed-workflow queue, run operator commands) — always with `actor_type=agency_operator` audit events; no silent content reads; break-glass content access time-boxed & ticket-bound |
| `workspace_admin` | One workspace | Manage workspace members, provider keys (ADR-0008), connections, brand context, run/cancel workflows (ADR-0006), decide approvals |
| `workspace_member` | One workspace | Create/edit briefs, launch workflows, view all workspace artifacts/activity, request approvals |
| `client_approver` | One workspace | **Decide approvals only** (approve/reject final package + see what it is). No briefs, no keys, no other clients. Read access limited to the approval/artifact views |
| (future) `workspace_viewer` | One workspace | Read-only dashboard for exec observers — add when asked, not before |

### Data model (Alembic, Stage A chain)

- `users(id TEXT PK, email CITEXT UNIQUE NOT NULL, name TEXT, status TEXT CHECK (active|invited|disabled), password_hash TEXT, totp_secret TEXT NULL, created_at, last_login_at)` — no username/password reuse from social profile; email is the identity. (Password hashing: **argon2id** via `argon2-cffi`; drop passlib/bcrypt entirely OR keep bcrypt — see open question; argon2id recommended.)
- `memberships(user_id FK, workspace_id TEXT NOT NULL REFERENCES (workspace) …, role TEXT NOT NULL CHECK (…), UNIQUE(user_id, workspace_id))` — users can belong to multiple workspaces; `workspace_id` here is the same tenant key as ADR-0002; memberships rows are tenant-scoped data (RLS applies, with a carve-out policy so "list my workspaces" works pre-tenant-selection: policy allows rows where `user_id = current_setting('app.user_id')`).
- `sessions(id TEXT PK, user_id FK, token_hash TEXT UNIQUE, created_at, last_seen_at, expires_at, ip TEXT, user_agent TEXT, revoked_at NULL)` — opaque 256-bit token; cookie holds only the token (hash stored server-side, `token_hash = sha256(token)`); absolute expiry 14 days; **idle expiry 12 h**; one cookie per device; revoke-all on password change and on admin disable; `GET /auth/sessions` lists + revokes own sessions.
- `audit_events` gains `actor_user_id` (workspace_id already there) — every auth event (login ok/fail, logout, password change, token mint, approval decision) writes one.
- `login_attempts(email, window_start, count, locked_until)` or Redis-free alternative: keep counters in Postgres with a sliding-window row per email+IP; fine at this scale.

### Authentication flow

1. **Email + password.** Signup is **open self-serve at launch** (any visitor can sign up with email + password → Stripe Checkout → on payment success, a workspace is provisioned and the signer becomes `workspace_admin` of that new workspace). First-login forces password set from emailed single-use token (48 h TTL). Invite-only was rejected; open signup with Stripe is the commercial front door from M6/pilot.
2. **Session cookie**: `HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=1209600` — `Lax` (not `Strict`) so approval links from an email client work top-level navigation; mutating routes additionally require a custom header (`X-Requested-With: agencyos` or per-session CSRF token via double-submit cookie) — implement the double-submit token (cheap, stateless-ish) to also satisfy same-site edge cases.
3. **Rate limiting & lockout**: 5 failed logins / 10 min / email+IP → 15-min lockout + audit event + notification email on lockout and on successful login from a new IP. Login endpoints are the only rate-limited ones in v1; API rate limiting beyond this is post-pilot (ADR-0008 budgets cover spend abuse).
4. **MFA (TOTP, RFC 6238)**: mandatory for `agency_admin` and `agency_operator` (they see across tenants) — enrolled at first login, enforced server-side; recommended-not-required for `workspace_admin` in v1, required from Phase 6 (commercial launch gate: all admins MFA). `client_approver`: MFA off — friction kills approvals; their risk profile is single-workspace, decide-only, and their decisions are reversible-by-note (they cannot execute external actions — approval ≠ action, PRD principle).
5. **Password policy**: ≥ 12 chars, no composition rules, checked against common-breach list (small bundled Bloom/wordlist — offline, no third-party call); reset via emailed 30-min single-use token; all existing sessions revoked on reset.
6. **/auth/token and dev-token deleted**: replace with `POST /auth/login` (email/password → session cookie), `POST /auth/logout`, `GET /auth/me`. During Phase 0/1 development only, a `AGENCY_ENV=dev`-gated `x-dev-token` header bypass may exist **with a loud `/health` banner and never accepted when `AGENCY_ENV` unset or `prod`**.

### Authorization

- Authorization is **membership lookup per request** (`require(role_at_least)`), not JWT claims — revocation is immediate (disable user → memberships inert instantly).
- **Object-level tenancy**: every domain fetch re-resolves the object's `workspace_id` against the caller's memberships (defense in depth on top of RLS — belt, suspenders, and database). "404 not 403" to avoid existence oracles (ADR-0002 T2).
- **Client approver flow** (P3): approver sees the approval inbox filtered to their workspace; the decide endpoint writes `approved_by = user.id` (server-side identity, not a form field — today `req.approved_by` is client-supplied, spoofable); approver cannot enumerate artifacts beyond the package awaiting their decision (artifact list filtered to the workflow bound to the approval).
- **Agency operator break-glass**: `agency_operator` content read requires `POST /support/break-glass {workspace_id, reason, ticket}` → 60-minute window → all reads inside it tagged `break_glass=true` in audit; client notified by email after the fact (disclosure) unless legal holds.
- **SSM/IAM**: app reads only `/agency-os/prod/*`; sessions/JWT hash pepper if used comes from same path; nothing from `.env` in prod (ADR-0004).

### Session & storage security details

- Session tokens: 256-bit CSPRNG, base64url; store `sha256(token)` only. Cookie never readable by JS (`HttpOnly`), no token in URL, no token in localStorage.
- Password hashing: argon2id (`argon2-cffi`), parameters at OWASP-recommended (m=64 MiB, t=3, p=4) — verify device cost; fallback bcrypt(12) only for migration of legacy hashes (none exist — no passwords today).
- Security headers middleware (all responses): `Content-Security-Policy: default-src 'self'` (+ per-route relaxations for the single-page dashboard), `X-Content-Type-Options: nosniff`, `Referrer-Policy: same-origin`, `frame-ancestors 'none'`, HSTS once TLS+domain stable. CSP is the highest-value one and must be exercised by the accessibility/UI pass (inline scripts in `web/index.html` currently make a strict CSP painful — required: move inline JS to static files or use CSP nonces; that is an implementation task for the frontend pass, noted here as a constraint).
- CSRF: double-submit cookie (`XSRF-TOKEN`) required on all POST/PUT/DELETE for cookie-auth; Bearer-auth (if ever added for API clients) is exempt.
- SSO later: OIDC (Google Workspace first — design agencies use Workspace; then Microsoft Entra ID). Schema-ready: `identities(user_id, issuer, subject)` table reserved; passkeys/WebAuthn as a fast-follow if asked. **No SAML in v1.** The RBAC model above maps 1:1 to OIDC group→role claims later.

### UI notes (locked look-and-feel constraint)

Login, invite, reset, sessions list, and the approver inbox are white-background/black-text, friendly and human ("Sign in to your agency", "Your approval is needed — take 30 seconds"), ChatGPT-like typography consistent with `web/index.html` and mtadv.com. No dark glassmorphism, no neon. WCAG 2.1 AA contrast (pure black on white passes at any size), keyboard-complete flows, focus-visible rings, 44px touch targets for approval buttons, screen-reader labels on all form fields, and the approval action is labeled with the consequence ("Approve final package — this does not publish anything by itself" — truthful microcopy).

## Consequences

Positive: real perimeter — invites, hashed passwords, revocable sessions, MFA where it matters, rate limits, audit on every auth event; kills the open token-mint and `dev-token` bypass (Phase 1 security gate); honest 404s close the existence-oracle; client approver flow becomes viable for non-technical users without weakening anything; SSO is a later additive step, not a rework.

Negative / costs: email delivery dependency for invites/resets/password resets (SES, ~free at this volume — **must be verified** in pilot or approvals stall: monitor bounce rate); sessions table grows (prune revoked/expired rows nightly, trivial); argon2 adds ~100 ms per login (fine); support burden of "lost laptop → revoke sessions" is a feature, documented; open self-serve signup increases support/fraud surface vs invite-only (mitigate: rate-limit signup, email verification before Stripe, Stripe handles payment risk).

Risks: invite emails spam-foldered (mitigate: SPF/DKIM on the sending domain, plain-text + HTML, human sender name); session fixation via ID in login (mitigate: new session ID on login, standard); break-glass abuse by operators (mitigate: dual audit + after-the-fact client notification + monthly review); MFA recovery path becomes the weakest link (mitigate: recovery codes issued at enrollment, stored hashed, single-use; recovery requires two agency admins).

## Alternatives considered

1. **JWT-everything (24 h HS256 as today, hardened).** Stateless is appealing but revocation (disable user ⇒ live tokens for up to 24 h) is unacceptable for cross-tenant operators; short TTL + refresh adds moving parts without beating server-side sessions for a same-region monolith. Rejected for app sessions.
2. **Clerk / Auth0 / WorkOS / Cognito.** Real options; Cognito is near-free at 1k MAU but its UX/branding fight the locked look-and-feel, custom flows get hairy, and every user then exists in a third system's dashboard (data-control smell for a privacy-sensitive agency tool); Clerk/Auth0 are excellent but $25–125+/mo scaling with MAU and lock the login UX. Rejected for v1; **OIDC later keeps this option open at the edge** (we can put Cognito/Auth0 in front without changing RBAC internals).
3. **Magic-link-only auth (passwordless for everyone).** Lowest friction for P3 approvers, but phishing-prone for operators and annoying for daily-driver workspace users; reserved as the *P3 fallback* (see open question) — approving a campaign from your phone with no password is genuinely good UX.
4. **Self-hosted Keycloak.** Capable, but another Java fleet for an AI-agent-only team; fails budget/simplicity at pilot scale. Rejected; revisit only for white-label/enterprise tier.
5. **OAuth social login (Google) for clients.** Great for agencies on Workspace — deferred to first customer request; passwordless+SSO are compatible later.

## Open questions for human decision

1. ~~**Self-serve signup**: invite-only or open signup with Stripe checkout at launch?~~ — **RESOLVED 2026-11-20: open self-serve signup with Stripe Checkout at launch.** Signup → Stripe Checkout → on payment success, workspace provisioned, signer = workspace_admin. Email verification before Stripe; Stripe handles payment risk.
2. **argon2id vs bcrypt**: approve argon2id + drop passlib (recommended)?
3. **Client approver auth**: password (uniform) vs single-workspace **magic link** (email, 15-min TTL, one-click decide view)? (Recommendation: magic link as *additional* option for approvers who don't want a password; uniform RBAC either way.)
4. **MFA for workspace_admins**: required at launch, or recommended-then-mandatory at Phase 6? (Recommendation: mandatory at Phase 6, TOTP enrollment prompted but optional before.)
5. **SSO scope for M1**: **deferred to M6/post-pilot** (user confirmed 2026-11-20). M1 = email+password+MFA only. OIDC/Google Workspace SSO added later; `identities(user_id, issuer, subject)` table stays reserved in the data model.
6. **SMTP/SES sending identity** (which domain — mtadv.com? a dedicated `mail.` subdomain?) and who administers it; without this, invites/password resets fail silently.
7. **Break-glass disclosure**: must clients be notified after operator access (recommended yes, with reason + duration), and is there any client segment (regulated) for whom break-glass is forbidden entirely (then those tenants get operator-free mode)?
8. **Session absolute expiry**: 14 days ok? (30 days = friendlier, 7 days = stricter; pick.)
9. **Passwordless/magic-link for workspace admins too**, or operators must have password+MFA always (recommended operators password+MFA, no exception)?

## Out of scope (v1)

- **The additional department the user wants later — explicitly deferred; v1 stays at 14 departments / 69 roles.** Roles/permissions here are organization-of-humans roles, not agent roles (agent autonomy levels L0–L4 are a separate axis, wired in the runtime per PRD §3.1(3)).
- SSO (OIDC/SAML) implementation — schema-ready, later phase.
- WebAuthn/passkeys — fast-follow candidate, not v1.
- SCIM/directory sync, group claims mapping.
- IP allowlisting for operators (nice-to-have post-pilot).
- Fine-grained per-resource ACLs beyond workspace+role (artifact-level ACLs are noise at pilot scale; approver read-scoping per ADR-0002 suffices).
