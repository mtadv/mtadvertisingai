# M1 API tenancy conversion spec

Status: **working spec, not implemented.** Derived from ADR-0010 (frozen contracts) and a
line-by-line audit of `src/agency_os/api.py` at commit `2a5235d`. Nothing here is done.

Owner: CTO (this file). `api.py` is CTO-owned; do not edit it without coordination.

---

## 1. The defect, stated precisely

Two independent flaws, both in `api.py` + `security.py`:

**(a) `workspace_isolation()` authorises against a claim, not a membership.**
`security.py` (pre-rewrite) did:

```python
def workspace_isolation(user, required_workspace=None):
    user_workspace = user.get("workspace_id", "default")
    if required_workspace and user_workspace != required_workspace:
        raise HTTPException(403, ...)
```

It compares the *requested* workspace against `user["workspace_id"]` — a value read out
of the JWT payload. It never consults `memberships`. So "isolation" only holds if the
token is trustworthy.

**(b) The token is not trustworthy.** `api.py:25-30`:

```python
@app.post('/auth/token')
def login(workspace_id: str = 'default', user_id: str = 'admin'):
    token = AuthManager.create_access_token({"sub": user_id, "workspace_id": workspace_id})
```

No credential check. Any caller picks their own `user_id` and `workspace_id` from the
query string and is issued a valid token. Combined with (a), **cross-tenant isolation is
decorative**: `POST /auth/token?workspace_id=<victim>&user_id=admin` then read anything.

**(c) Five routes have no workspace filter at all** — they resolve a row by id and act on
it, checking workspace only to *record* it, never to authorise:

| Route | Line | Why it is worse |
|---|---|---|
| `POST /tasks/{task_id}/request-approval` | 175 | files an approval against any task id |
| `POST /approvals/{approval_id}/decision` | 183 | **approves any tenant's approval** |
| `POST /workflows/{workflow_id}/run` | 246 | runs any tenant's campaign, spending their BYO key |
| `GET /workflows/{workflow_id}` | 256 | reads any tenant's campaign |
| `POST /tasks/{task_id}/run` | 162 | runs any tenant's task |

`decide` (183) is the worst: it does `actual_ws = workflow['workspace_id']` at line 194 and
then *uses that value as the audit actor scope*, so the response looks authorised while
nothing was checked.

---

## 2. The rule

> `workspace_id` is never read from the request. It is derived from the authenticated
> session's `memberships` row. A caller who is not a member of the resolved workspace gets
> **404**, not 403, so route existence is not leaked. A caller who *is* a member but lacks
> the role gets **403**.

Per ADR-0010 §1.3 `require_workspace(request, response, store, *, min_role, workspace_id)`
does this. `workspace_id` may be passed **by the router**, never by the client.

404-vs-403 rationale (ADR-0002 T2): 403 on a non-member confirms the tenant exists and that
the caller guessed the id. 404 is indistinguishable from "no such tenant".

---

## 3. Route conversion table

Auth classes: **PUB** = no auth · **AUTH** = any active session · **MEMBER(n)** = membership
with role ≥ n. Roles ordered `client_approver < workspace_member < workspace_admin <
agency_operator < agency_admin`.

| # | Route | Line | New auth | Workspace source | Today's exposure |
|---|---|---|---|---|---|
| 1 | `GET /health` | 22 | PUB | — | none (intended) |
| 2 | `POST /auth/token` | 25 | **DELETE** | — | **critical** — mints any identity |
| 3 | `POST /auth/signup` | new | PUB (rate-limited) | — | n/a |
| 4 | `POST /auth/verify-email` | new | PUB (token-bound) | — | n/a |
| 5 | `POST /auth/login` | new | PUB (rate-limited) | — | n/a |
| 6 | `POST /auth/mfa/verify` | new | AUTH (pre-MFA) | — | n/a |
| 7 | `POST /auth/logout` | new | AUTH | session | n/a |
| 8 | `POST /auth/refresh` | new | AUTH (session) | session | n/a |
| 9 | `GET /agents` | 32 | PUB | — | none (static catalog) |
| 10 | `GET /agents/{role_id}` | 35 | PUB | — | none |
| 11 | `GET /skills` | 40 | PUB | — | none |
| 12 | `GET /clients` | 43 | MEMBER(member) | session | cross-tenant read |
| 13 | `POST /clients/{id}` | 48 | MEMBER(member) | **body → session** | cross-tenant write |
| 14 | `GET /clients/{id}` | 55 | MEMBER(member) | query → session | cross-tenant read |
| 15 | `PUT /clients/{id}` | 62 | MEMBER(admin) | query → session | cross-tenant write |
| 16 | `GET /clients/{id}/versions` | 71 | MEMBER(member) | query → session | cross-tenant read |
| 17 | `POST /providers/credentials` | 77 | MEMBER(admin) | query → session | cross-tenant key write |
| 18 | `GET /providers` | 88 | MEMBER(admin) | query → session | cross-tenant key metadata |
| 19 | `POST /media/images` | 109 | MEMBER(member) | **body → session** | cross-tenant spend |
| 20 | `POST /media/videos` | 128 | MEMBER(member) | **body → session** | cross-tenant spend |
| 21 | `GET /media/jobs` | 148 | MEMBER(member) | query → session | cross-tenant read |
| 22 | `POST /tasks` | 153 | MEMBER(member) | **body → session** | cross-tenant write |
| 23 | `POST /tasks/{id}/run` | 162 | MEMBER(member) | **none → session** | **critical** — any task |
| 24 | `POST /workflows/campaign` | 168 | MEMBER(member) | query → session | cross-tenant read |
| 25 | `POST /tasks/{id}/request-approval` | 175 | MEMBER(member) | **none → session** | **critical** — any task |
| 26 | `POST /approvals/{id}/decision` | 183 | MEMBER(approver) | **none → session** | **critical** — approve any tenant |
| 27 | `POST /print/preflight` | 202 | AUTH | — | low (pure fn) |
| 28 | `POST /print/adapt-ratio` | 209 | AUTH | — | low (pure fn) |
| 29 | `GET /departments` | 215 | AUTH | — | none (static) |
| 30 | `GET /connectors/catalog` | 222 | AUTH | — | none (static) |
| 31 | `POST /connections` | 226 | MEMBER(admin) | query → session | cross-tenant write |
| 32 | `GET /connections` | 234 | MEMBER(member) | query → session | cross-tenant read |
| 33 | `POST /workflows/campaign/create` | 239 | MEMBER(member) | **body → session** | cross-tenant write |
| 34 | `POST /workflows/{id}/run` | 246 | MEMBER(member) | **none → session** | **critical** — any campaign |
| 35 | `GET /workflows/{id}` | 256 | MEMBER(member) | **none → session** | **critical** — any campaign |
| 36 | `GET /workflows` | 264 | MEMBER(member) | query → session | cross-tenant read |
| 37 | `GET /events` | 269 | MEMBER(member) | query → session | cross-tenant read |
| 38 | `GET /messages` | 274 | MEMBER(member) | query → session | cross-tenant read |
| 39 | `POST /messages` | 279 | MEMBER(member) | **body → session** | cross-tenant write |
| 40 | `GET /artifacts` | 290 | MEMBER(member) | query → session | cross-tenant read |
| 41 | `POST /artifacts` | 295 | MEMBER(member) | **body → session** | cross-tenant write |
| 42 | `GET /` | 302 | PUB | — | none (static shell) |
| 43 | `GET /mtlogo.png` | 307 | PUB | — | none |

Counts: 5 critical (23, 25, 26, 34, 35) · 4 routes taking workspace from the **body**
(13, 19, 20, 22, 33, 39, 41) · 13 taking it from the **query string**.

`POST /auth/token` (2) is deleted, not converted — there is no credential-free token mint
in the target design.

---

## 4. Schema prerequisites (owned by backend-engineer)

ADR-0010 Contract 2, plus the two migrations the M1 gate depends on:

- `approvals` gains `workspace_id TEXT` (line 33 today: absent)
- `workflow_steps` gains `workspace_id TEXT` (line 37 today: absent)

Both via idempotent `ADD COLUMN IF NOT EXISTS`-style probes, backfilled from
`workflows`/`tasks`. Until these exist, routes 23/25/26/34/35 **cannot** be made safe —
there is nothing to filter on. This is the hard dependency for section 3.

Also: the legacy `'default'` sentinel must become a real `workspaces` row
(`ws_legacy_default`, `status='active'`) with every `workspace_id='default'` rewritten in
the same transaction (ADR-0010 §2.2). **No default-tenant fallback may survive** — an
unauthenticated caller gets 401/404, never a silent default tenant.

---

## 5. Order of work

1. **Schema first.** `memberships`, `sessions`, `users`, `workspaces`, + the two
   `workspace_id` columns. Nothing else can be verified without them.
2. **`require_session` / `require_workspace` / `require_role`** wired as dependencies.
   Middleware populates `request.state.principal`.
3. **Delete `POST /auth/token`**, add the real auth routes. Until this lands the API is
   *strictly worse* than before if left half-done, so it ships in one change.
4. **Convert the 5 critical routes** (23, 25, 26, 34, 35) — filter by `workspace_id` in the
   WHERE clause, not in Python after the fetch.
5. **Convert the query-param routes** — delete the parameter, use `principal.workspace_id`.
6. **Convert the body-param routes** — reject/ignore `workspace_id` in the body; override
   from the session. `models.py` fields stay (wire compat) but are ignored.
7. **Cross-tenant suite green** before merge.

Step 3 and 4 must be one commit: a half-converted API is exploitable in a new way (a route
that used to 403 now 404s, but its sibling still trusts the body).

---

## 6. Open items blocking this spec

| Item | Owner | Blocks |
|---|---|---|
| `memberships` + `sessions` tables exist | backend-engineer | steps 2-7 |
| `approvals.workspace_id` / `workflow_steps.workspace_id` | backend-engineer | steps 1, 4 |
| `require_session` signature frozen | solution-architect | step 2 |
| Whether `/agents`, `/skills`, `/departments` stay public | security-engineer | step 3 |
| Legacy `'default'` → `ws_legacy_default` migration | backend-engineer | step 1 |

Public-surface question (4): I have assumed the agent/skill/department catalogs stay public
because they are static product data with no tenant content. If the security gate disagrees,
routes 9-11 and 29 become AUTH and the dashboard needs a session before first paint.