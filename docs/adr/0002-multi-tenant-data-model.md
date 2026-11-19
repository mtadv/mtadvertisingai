# ADR-0002: Multi-tenant data model & isolation strategy — shared schema + mandatory `workspace_id` + PostgreSQL Row-Level Security

- Status: Proposed (2026-11-19). Design record only — nothing in this ADR is implemented.
- Deciders: user (locked decisions 2026-11-18/19: TRUE multi-tenant SaaS day 1; isolation non-negotiable, do not weaken for budget); solution-architect (author).
- Date: 2026-11-19
- Related: ADR-0001 (topology), ADR-0003 (SQLite→Postgres migration), ADR-0004 (secrets), ADR-0006 (workflow runtime), ADR-0007 (authn/RBAC), `docs/AGENT_MESH_AND_CONNECTORS.md`, `docs/PRD_v1.md`

## Context

Audit of the current codebase shows a **partially workspace-scoped** model that is not safe for multi-tenant SaaS as-is:

**Tables that carry `workspace_id`** (created in `src/agency_os/storage.py::init_db`, lines ~31–42):
`provider_credentials (workspace_id, provider_id, ...)`, `provider_profiles`, `tasks`, `audit_events`, `agent_messages`, `workflows`, `connections`, `artifacts`, `clients`, `client_context_versions`, `media_jobs`.

**Tables with NO `workspace_id` — cross-tenant leakage by construction:**
- `approvals (id, task_id, workflow_id, action, status, requested_by, approved_by, note, created_at)` — approvals can be listed/decided across tenants if a caller guesses an ID; `decide_approval()` updates by `id` alone.
- `workflow_steps (id, workflow_id, role_id, objective, depends_on_json, status, task_id, result_json, sequence_no)` — readable/updatable only via join through `workflow_steps.workflow_id` → `workflows.workspace_id`; `update_step()` touches by `step_id` alone.

**Application-layer scoping is the only guard today** and it is hand-rolled: `workspace_isolation()` in `src/agency_os/security.py` compares a JWT `workspace_id` claim (default `'default'`) against a query parameter — including a literal `dev-token` bypass that injects `{workspace_id: 'default', role: 'admin'}` (see ADR-0007). Endpoints pass `workspace_id` as a *query parameter* (e.g. `GET /clients?workspace_id=`, `GET /events?workspace_id=`) and rely on each handler to thread it through correctly — easy to miss, impossible to verify globally by review. `get_current_user` never checks object-level tenancy beyond the workspace claim; object IDs (task/workflow/approval/media-job) are globally unique-ish (`new_id()` prefixes, `src/agency_os/models.py`) but nothing enforces that a caller from workspace A cannot act on workspace B's ID if the route forgets the check. Conversely, routes that *do* check only compare the workspace string — they do not verify that, e.g., the target workflow belongs to that workspace before `decide_approval` proceeds (it re-fetches `get_workflow(workflow_id)` afterwards — the approval update itself happens unscoped).

**Quality-first** (locked) argues for defense in depth. **Budget** (locked) argues against schema-per-tenant migration complexity and against per-tenant databases.

## Decision

Adopt **shared database, shared schema, mandatory tenant key + PostgreSQL Row-Level Security (RLS)**, with these binding rules:

1. **Single tenant key:** keep `workspace_id` as the tenant column on every application table (rename only cosmetically if ever — no, keep `workspace_id`; renaming adds churn for zero security gain). Each row of tenant-owned data carries `workspace_id NOT NULL`.
2. **Every table gets `workspace_id` directly — no join-derived tenancy.** `approvals` and `workflow_steps` gain `workspace_id` in ADR-0003's migration (filled by backfill from `workflows`/`tasks`). All future tables must carry it. CI meta-test asserts every table in `public` schema has a non-nullable `workspace_id` (or is explicitly listed as global, e.g. reference catalogues like nothing in v1).
3. **Composite keys/indexes:** primary keys remain single-column `id` where they exist, but **every lookup index and unique constraint is tenant-leading** (e.g. `UNIQUE(workspace_id, client_id, version)` already exists on `client_context_versions` — keep that pattern). FKs between tenant tables include `workspace_id` (or are guaranteed by RLS + join scope).
4. **RLS enforced:** `ALTER TABLE … ENABLE ROW LEVEL SECURITY` + `FORCE ROW LEVEL SECURITY` on every tenant table, with policies keyed off a session GUC `app.workspace_id` (`current_setting('app.workspace_id', true)`), used for `USING` and `WITH CHECK`. The application sets `SET LOCAL app.workspace_id = …` at the start of each transaction (SQLAlchemy event listener on `Session`/`AsyncSession` checkout). The app connects as a **non-superuser, non-`BYPASSRLS` role** (`agency_app`). The migration/owner role (`agency_migrator`) is the only role that can create tables/policies.
5. **Defense in depth:** application-layer scoping is *kept* (every store method still filters `WHERE workspace_id = :w`). RLS is the seatbelt, not the steering wheel. No query may rely on RLS alone.
6. **Agency-operator cross-tenant access** (MT Advertising staff servicing tenants — PRD persona 2.2) uses a distinct `agency_operator` role with `BYPASSRLS` **never granted**; instead, a separate audited role/connection path (`agency_support`) with explicit `SET app.workspace_id` to the target tenant + dual audit events (actor + target tenant) + mandatory ticket reference in payload. No ambient cross-tenant read API exists. Service-mode access is a break-glass, time-boxed operation (default 60 min grant).
7. **Global/reference data** (agent catalogue `agents/`, skills, connector catalogue) is read-only reference, not tenant data; stays in the database only if needed, otherwise stays as files. Secrets never live in tables RLS protects — they live in KMS (ADR-0004).
8. **Deletion/retention:** tenant offboarding = export (S3) + `DELETE FROM … WHERE workspace_id = :w` in one transaction after approval; audit events for the deletion are retained (anonymized) per retention policy.

**Cross-tenant test strategy (acceptance for this ADR):**

- **T1 — Store-layer matrix:** for *every* method on `Store`, run with two seeded workspaces A/B and assert zero cross-visibility of rows (reads) and zero cross-effect (writes: update/delete of A's row by B yields rowcount 0 / not-found). Table-driven; new methods fail the test until they pass it.
- **T2 — API-layer matrix:** FastAPI `TestClient` exercising every router with A-token/B-resource and vice versa; expect 403/404 (404 preferred over 403 to avoid existence oracle). Covers current leak shape (query-param `workspace_id`).
- **T3 — RLS negative tests:** connect as `agency_app`, `SET app.workspace_id='B'`, attempt direct SQL on A's rows; expect 0 rows / policy violation on INSERT/UPDATE/DELETE. Includes `FORCE RLS` proof (table owner cannot bypass either).
- **T4 — Meta-test:** query `information_schema.columns`; every base table must have non-nullable `workspace_id`. Every FUTURE migration without it fails CI.
- **T5 — Leak fuzzing:** randomized creation/interleaving of A/B entities across clients, workflows, approvals, artifacts, media_jobs; invariant sweeps over all list/get endpoints.
- **T6 — Migration backfill checklist:** ADR-0003 script asserts 100% non-null `workspace_id` post-backfill on `approvals`, `workflow_steps`; zero orphan rows (join `workflow_steps`→`workflows`, `approvals`→`tasks`/`workflows`).
- **T7 — Audit trail review:** quarterly manual review of `audit_events` for anomalous cross-tenant patterns (portfolio/ops task, not CI).
- CI gate: T1–T5 run on every PR; merge blocked on failure. (CI itself does not exist yet — Phase 0.)

**Residual risks:** application bugs that mis-set `app.workspace_id` (mitigate: set it in one choke point — SQLAlchemy session init from the authenticated request context, never from user input); connection-pool GUC bleed (mitigate: `SET LOCAL` inside transaction, pool returns clean session; verify via T3); superuser misuse (mitigate: migrator creds only on the operator's machine for migrations, not in the app's environment).

## Consequences

Positive:
- Isolation no longer depends on every developer remembering a `WHERE` clause — the database refuses cross-tenant access. This is the strongest affordable posture on a minimal budget.
- One schema → migrations and tooling stay simple; fits ADR-0003's Alembic plan; fits Dockerized Postgres and RDS equally.
- Satisfies the locked "non-negotiable" isolation decision with an auditable, testable mechanism.

Negative / costs:
- Every transaction carries two statements (`SET LOCAL` + query) and two roles to manage. Small perf overhead (<1–2%), acceptable.
- RLS policies must be written and maintained for every table (13 tables today). Policy mistakes are silent (row invisible) — mitigated by T1–T3 failing loudly.
- Some queries get awkward (reporting across a tenant = fine; across tenants for ops = break-glass only).
- Slightly harder debugging ("why is this empty?" → check GUC first). Mitigate: log effective `app.workspace_id` at debug level; operator runbook entry.
- Backfill of `approvals`/`workflow_steps` required before RLS can be enabled on them (they currently have no column to policy on).

## Alternatives considered

1. **Schema-per-tenant** (`tenant_123.clients`, …): strong isolation, migrations become N× (13 tables × N tenants), connection/search_path juggling, Alembic multi-schema support is workable but error-prone for an AI-agent-only team; extension of tables (new feature tables) touches every schema. Postgres handles it at 10s of tenants but the ops and blast radius of a bad migration multiply. Rejected for v1; reconsider if a regulated tenant demands physical separation.
2. **Database-per-tenant** (one DB per workspace): strongest isolation, weakest economics (one RDS instance per tenant destroys the $100/mo cap; SQLite-per-tenant backups N× files on a single host — fragile, backup/restore per tenant, no shared point-in-time tooling). Rejected decisively.
3. **App-layer scoping only (status quo, tightened).** Zero DB complexity, but every leak is one forgotten predicate; no defense in depth; fails quality-first. Kept as layer 5 *plus* RLS, not instead of.
4. **Per-tenant KMS data keys (at-rest encryption isolation).** Complementary, not alternative — KMS isolation does not stop logic bugs; it protects backups/dumps. Recommended as future hardening; not v1-critical because all tenant data sits in one encrypted volume/DB with KMS-encrypted secrets (ADR-0004).
5. **Citus / distributed Postgres.** Massive overkill and cost at 1–10 tenants.
6. **Logical decoding / row-tagged audit to external store.** Orthogonal; audit_events stays in-DB for v1 with S3 export for retained evidence.

## Open questions for human decision

1. **Is v1 single-agency-internal (MT Advertising uses it for its own clients) or external SaaS tenants from day 1?** Both are supported by this design, but "external tenants from day 1" raises the bar on support tooling (break-glass audit) and on onboarding — confirm so we sequence it.
2. **Data residency**: any tenant requiring EU/UK data residency in v1? If yes, region choice (ADR-0001 Q2) and per-region stacks must be decided before first external contract.
3. **Approval/visibility of agency operators**: are client-facing users allowed to know that MT Advertising staff can break-glass into their workspace? (Recommended: yes, disclose in DPA + workspace settings toggle to opt out with defined support SLA loss.)
4. **Retention periods** for `audit_events` and deleted tenants (recommend: 13 months audit, 30 days post-deletion anonymized tombstone) — legal/compliance call.
5. **Quota model**: do we enforce per-workspace row/storage limits in v1 (recommend: soft warnings only; hard caps after ADR-0008 metering data exists)?

## Out of scope (v1)

- **The additional department the user wants later — explicitly deferred; v1 stays at 14 departments / 69 roles.** Isolation design does not depend on department count.
- Schema-per-tenant / DB-per-tenant as "enterprise tier" — future commercial packaging decision, not v1.
- Cross-region replication; per-tenant encryption keys (see Alternative 4).
- Billing/metering tables (`usage_ledger` is defined in ADR-0008, follows the same `workspace_id` + RLS rules as every other table).
- Real-time streaming isolation (WebSocket per-tenant fan-out) — transport concern, handled in ADR-0006/0007 implementation, not in the data model.
