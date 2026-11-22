# M2 Plan — Durable Workflow Runtime (DAG engine)

**Milestone:** M2 — Durable workflow runtime (PRD §7 / ADR-0006).
**Owner:** technical-lead (integration), with backend-engineer implementation, qa-lead gate, security-engineer sign-off.
**Definition of done (one sentence):** The 23-step `CAMPAIGN_STEPS` DAG executes asynchronously in parallel where dependencies are met, supports bounded quality-driven revision loops, runs through a durable Postgres-backed queue with workers, retries, per-step/workflow timeouts, cancellation and resumable runs, exposes a human review queue at the `awaiting_client_approval` boundary, survives restarts, passes the cross-tenant isolation test matrix (extends M1), and has security-engineer sign-off — evidenced by a golden-brief dry run that runs end-to-end and survives a restart.

---

## 1. Milestone statement

M2 turns `mesh.py`'s current sequential `for step in wf['steps']` executor into a real DAG runtime: steps fan out in parallel as soon as their dependencies complete; Quality & Compliance Director (`agent_69`) and Creative Quality Controller (`agent_19`) can trigger bounded revision loops; execution is durable (Postgres-backed queue, workers, leases, retries, timeouts, cancellation, resume-on-restart); and a human review queue gates `awaiting_client_approval`. No external broker (Redis/SQS/Temporal) in v1 — ADR-0006 §25 uses `SKIP LOCKED` on Postgres.

Exit evidence per PRD §7 / ADR-0006: golden-brief dry run end-to-end survives restart; cross-tenant isolation suite 100%; security-engineer sign-off.

---

## 2. Work breakdown

Tasks are numbered `M2-T01…M2-T25`, grouped by workstream. Owner roles are from the approved set: `backend-engineer`, `test-automation-engineer`, `security-engineer`, `qa-lead`, `technical-writer`, `release-manager`, `solution-architect`, `technical-lead`. Every task has a verifiable DoD (checkable with a command).

### 2.1 DAG Engine

**M2-T01 — DAG executor & scheduler split; dependency resolution, level computation, parallelism**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/mesh.py` (keep as DAG definition + context builder + structured-deliverable checker), `src/agency_os/orchestration/executor.py` (NEW — step execution), `src/agency_os/orchestration/scheduler.py` (NEW — readiness/level computation + fan-out)
- Depends on: none
- Parallelizable: y (root task)
- DoD: `CAMPAIGN_STEPS` steps resolve to execution levels; steps with all deps `completed` become runnable; a per-workspace semaphore (`AGENCY_MAX_PARALLEL_STEPS`, default 4) caps concurrency; `mesh.run_campaign` no longer uses a plain sequential `for` loop (verify `grep -n "for step in" src/agency_os/orchestration/mesh.py` returns only the planner/build, not execution); unit test `pytest tests/orchestration/test_dag.py -q` passes (level computation + readiness).

**M2-T02 — Cycle detection on CAMPAIGN_STEPS at workflow creation**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/mesh.py` (`create_campaign`)
- Depends on: M2-T01
- Parallelizable: y
- DoD: `create_campaign` rejects a cyclic step graph with a clear error before persisting; unit test `pytest tests/orchestration/test_dag.py::test_cycle_rejected -q` passes; a synthetic cyclic `CAMPAIGN_STEPS` copy raises, an acyclic one does not.

**M2-T03 — Context inheritance for parallel steps (immutable upstream snapshots)**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/mesh.py`, `src/agency_os/orchestration/executor.py`
- Depends on: M2-T01
- Parallelizable: n (needs executor from T01)
- DoD: each step receives `upstream_handoffs` = completed results of only its direct `depends_on` roles; no cross-step shared mutable state; parallel steps 2–4 (research fan-out) and 15/17/19 (media/social/digital fan-out) can run simultaneously without clobbering context; verified by a DAG unit test asserting disjoint context per sibling step.

### 2.2 Revision Loops

**M2-T04 — Structured handoff contract extended with optional revision_request; emitter restriction (agent_19, agent_69 only)**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/mesh.py` (`_structured_deliverable`), `src/agency_os/orchestration/executor.py`
- Depends on: M2-T01
- Parallelizable: y
- DoD: `_structured_deliverable` accepts an optional `revision_request:{target_role_id, reasons, required_changes}`; only `agent_19` and `agent_69` may emit it (enforced in code, not convention); any other role emitting `revision_request` is treated as `needs_internal_review`; unit test `pytest tests/orchestration/test_revision.py::test_emitter_restriction -q` passes.

**M2-T05 — Workflow schema columns: revision_count, max_revisions, wall_timeout_at**
- Owner: backend-engineer (data-engineer consulted for migration)
- Files: `src/agency_os/storage.py` (`init_db` / `_ensure_column`), Alembic migration per ADR-0003 (Stage A+)
- Depends on: none (independent schema change; follows existing `_ensure_column` idempotent pattern used for `approvals`/`workflow_steps` workspace_id at storage.py:94–95)
- Parallelizable: y (root task)
- DoD: `workflows` gains `cancel_requested BOOLEAN DEFAULT false`, `revision_count INTEGER DEFAULT 0`, `max_revisions INTEGER DEFAULT 2`, `wall_timeout_at TIMESTAMPTZ`; migration is idempotent and runs against both SQLite (dev) and Postgres (Stage A); `pytest tests/storage/test_migrations_idempotent -q` passes.

**M2-T06 — Revision loop execution: increment revision_count, re-queue target + dependents, inject QA feedback, halt at max_revisions to human review**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/executor.py`, `src/agency_os/orchestration/mesh.py`
- Depends on: M2-T04, M2-T05
- Parallelizable: n (needs T04 contract + T05 columns)
- DoD: a step returning `revision_request` increments `workflows.revision_count`, re-queues the target step and its direct dependents with QA feedback injected into context; when `revision_count >= max_revisions` (default 2) the workflow halts in `revision_requested` and surfaces to the human review queue (no auto-approve); revision loops stop dead at the client-approval boundary; unit test `pytest tests/orchestration/test_revision.py -q` passes (bounded depth, dependent re-run, halt).

### 2.3 Durability

**M2-T07 — Write-ahead persistence of every state transition; skip-completed on resume**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/executor.py`, `src/agency_os/orchestration/mesh.py`, `src/agency_os/storage.py` (`update_step`/`update_task`/`update_workflow`)
- Depends on: M2-T01
- Parallelizable: n (needs executor from T01)
- DoD: every `status` transition on `workflow_steps`/`tasks`/`workflows` is persisted before the next begins; on restart, steps already `completed` are skipped (existing mesh.py skip-completed behavior preserved inside the job executor); `pytest tests/orchestration/test_resume.py::test_skip_completed_on_restart -q` passes.

**M2-T08 — Resumable runs: requeue running jobs whose lease expired; requeue `queued` jobs on worker restart**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/scheduler.py` (reaper), `src/agency_os/orchestration/executor.py`
- Depends on: M2-T07
- Parallelizable: n (needs T07 write-ahead)
- DoD: after a simulated process kill/restart, `running` jobs with expired leases are reclaimed by the 60s reaper and re-queued with `attempt+1`; `queued` jobs run normally; a workflow mid-DAG completes after restart with identical results; `pytest tests/orchestration/test_resume.py -q` passes.

### 2.4 Queue & Workers

**M2-T09 — `jobs` table + claim loop (`SELECT … FOR UPDATE SKIP LOCKED`)**
- Owner: backend-engineer
- Files: `src/agency_os/storage.py` (new `jobs` table: id, workspace_id, kind, workflow_id, payload_json, status, run_after, attempts, max_attempts, dedupe_key, created_at, updated_at), Alembic migration per ADR-0006 §24
- Depends on: none
- Parallelizable: y (root task)
- DoD: `jobs` table exists with `workspace_id NOT NULL + RLS`; claim loop atomically leases the oldest due unleased job; dedupe key = `workflow_id:step_id:attempt`; `pytest tests/storage/test_jobs_claim_loop -q` passes (two concurrent workers never double-claim the same job).

**M2-T10 — In-process asyncio workers (N = 1×vCPU, default 2–4) + per-workspace semaphore**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/scheduler.py`, `src/agency_os/orchestration/executor.py`
- Depends on: M2-T09
- Parallelizable: n (needs jobs table from T09)
- DoD: `N` worker loops dequeue and execute jobs; per-workspace concurrency capped by semaphore; workers survive a single job raising without killing the loop; `pytest tests/orchestration/test_workers -q` passes (N jobs complete, no worker crash on job failure).

**M2-T11 — Retries: max_attempts=3, backoff 30s×4^n+jitter, retryable vs non-retryable classification**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/executor.py`
- Depends on: M2-T09, M2-T10
- Parallelizable: n (needs workers from T10)
- DoD: retryable classes (provider 429/5xx, network, lease loss) retry with exponential backoff + jitter up to `max_attempts`; non-retryable (auth 401, validation failure, `needs_internal_review`) fail fast without retry; after max_attempts the step goes `failed` → workflow `needs_attention`; `pytest tests/orchestration/test_retries -q` passes (429 retries then succeeds; 401 fails fast).

**M2-T12 — Timeouts: per-step 10 min (`asyncio.wait_for`), per-workflow `wall_timeout_at` 6h, 60s lease-reaper reclaiming expired leases**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/scheduler.py` (reaper), `src/agency_os/orchestration/executor.py`
- Depends on: M2-T09, M2-T10
- Parallelizable: n (needs workers from T10)
- DoD: a provider call hanging past 10 min is cancelled via `asyncio.wait_for` and the step retries/fails per classification; workflow older than `wall_timeout_at` is reaped to `needs_attention`; leases older than 15 min are reclaimed; `pytest tests/orchestration/test_timeouts -q` passes.

**M2-T13 — Cancellation: `POST /workflows/{id}/cancel`, `cancel_requested` flag, worker checkpoints, RBAC (workspace_admin + agency_operator; client approvers may not)**
- Owner: backend-engineer (security-engineer review for RBAC)
- Files: `src/agency_os/api.py` (cancel route), `src/agency_os/orchestration/executor.py`, `src/agency_os/storage.py`
- Depends on: M2-T01 (workflow model), M2-T10 (worker checkpoints)
- Parallelizable: n (needs executor + workers)
- DoD: `cancel_requested=true` persists; workers check before starting a step, before each provider call, and before each revision re-queue; in-flight provider call finishes or hits its 10-min cap; remaining steps transition to `cancelled`; approvals decided while cancelled remain decided; client-approver token receives 403/404 on cancel; `pytest tests/api/test_workflows.py::test_cancel_rbac -q` passes.

### 2.5 Human Review Queue

**M2-T14 — `awaiting_client_approval` boundary: no agent can set `client_approved`; approval record bound to workflow**
- Owner: backend-engineer
- Files: `src/agency_os/api.py` (decide_approval route), `src/agency_os/storage.py` (`decide_approval`, `pending_workflow_approval`)
- Depends on: M2-T01
- Parallelizable: y (independent of revision loop execution; shares storage)
- DoD: workflow ends happy path at `awaiting_client_approval` with a workflow-bound approval record (`client_approval.final_campaign_package`); only an authorized principal (per ADR-0007 roles) can transition to `client_approved` / `revision_requested`; no agent role can mark `client_approved`; `pytest tests/api/test_approvals.py::test_agent_cannot_approve -q` passes.

**M2-T15 — Operator review queue for `needs_attention`/failed steps and exceptions**
- Owner: backend-engineer
- Files: `src/agency_os/api.py`, `src/agency_os/orchestration/executor.py`
- Depends on: M2-T11 (failure classification), M2-T12 (needs_attention)
- Parallelizable: n (needs failure/timeout semantics)
- DoD: `GET /workflows/{id}/timeline` and an operator exceptions list surface `needs_attention`, `failed`, and `revision_requested` workflows with failed_role and error; operator can inspect but not silently execute external actions; `pytest tests/api/test_review_queue -q` passes.

**M2-T16 — Approval decision surface: approve → `client_approved`; reject → `revision_requested` with revision context**
- Owner: backend-engineer
- Files: `src/agency_os/api.py`, `src/agency_os/storage.py` (`decide_approval`)
- Depends on: M2-T14, M2-T06
- Parallelizable: n (needs boundary + revision loop)
- DoD: `approve` sets workflow `client_approved` and unlocks connector actions (gate only — no external action executed by M2); `reject` sets `revision_requested` and feeds the QA/context note back into the workflow for resumption; previous artifacts remain versioned; `pytest tests/api/test_approvals.py -q` passes.

### 2.6 Testing (extends M1 isolation gate)

**M2-T17 — Cross-tenant isolation matrix for DAG jobs/steps (extends M1 T1–T5)**
- Owner: test-automation-engineer
- Files: `tests/test_isolation.py` (new), `tests/` fixtures (workspaces A/B)
- Depends on: M2-T01, M2-T09, M2-T02 (cycle/graph)
- Parallelizable: n (needs implemented DAG + jobs)
- DoD: for every `Store`/`executor` method touching jobs/steps/workflows, tenant A cannot read or write tenant B's rows (rowcount 0 / not-found); API matrix with A-token/B-resource returns 404/403; RLS negative test as `agency_app` with `SET app.workspace_id='B'` sees 0 rows of A; `pytest tests/test_isolation.py -q` passes 100% and is added to the CI gate (extends ADR-0002 T1–T5).

**M2-T18 — Revision loop tests (bounded depth, emitter restriction, dependent re-run, halt to human review)**
- Owner: test-automation-engineer
- Files: `tests/orchestration/test_revision.py` (new)
- Depends on: M2-T06
- Parallelizable: n
- DoD: `pytest tests/orchestration/test_revision.py -q` passes; verifies max_revisions=2 halt, agent_19/agent_69 emitter-only restriction, dependents re-queued with feedback, halt surfaces to review queue.

**M2-T19 — Restart/resume drill tests (persist, requeue expired leases, skip completed)**
- Owner: test-automation-engineer
- Files: `tests/orchestration/test_resume.py` (new)
- Depends on: M2-T07, M2-T08
- Parallelizable: n
- DoD: `pytest tests/orchestration/test_resume.py -q` passes; simulates process kill mid-DAG, verifies identical final results after restart and no double-execution of completed steps.

**M2-T20 — Fault-injection adversarial double-dispatch test for external-side-effect steps**
- Owner: qa-lead (with test-automation-engineer implementing)
- Files: `tests/orchestration/test_fault_injection.py` (new)
- Depends on: M2-T11 (retry/idempotency), ADR-0006 §43 connector contract
- Parallelizable: n (needs retry/dedupe)
- DoD: adversarial test verifies an external-side-effect step (idempotency-keyed) is not double-dispatched on lease reclaim/retry; idempotency key `workflow_id:step_id:attempt` enforced; `pytest tests/orchestration/test_fault_injection.py -q` passes.

### 2.7 Ops

**M2-T21 — CI pipeline for M2 tests (pytest + compileall + lint) on every push**
- Owner: devops-sre / test-automation-engineer
- Files: CI config (`.github/workflows/` or repo equivalent — verify path), `pyproject.toml`/`requirements` test deps
- Depends on: M2-T17, M2-T18, M2-T19, M2-T20
- Parallelizable: n (needs test suites)
- DoD: CI runs `pytest -q` (target: 27+ passing incl. new M2 tests) + `compileall` + lint on every push; merge blocked on failure; no hard-coded secrets in CI logs.

**M2-T22 — Observability: audit_events on every transition; metrics counters; `/workflows/{id}/timeline` endpoint**
- Owner: backend-engineer
- Files: `src/agency_os/orchestration/executor.py`, `src/agency_os/api.py` (timeline endpoint), `src/agency_os/storage.py` (`event`)
- Depends on: M2-T01
- Parallelizable: y (independent of queue/revision once DAG defs exist)
- DoD: every workflow/step/job status transition writes `audit_events`; counters logged as structured JSON to stdout (steps queued/completed/failed/revised, queue depth, lease reclaims); `GET /workflows/{id}/timeline` returns ordered transitions; `pytest tests/api/test_timeline.py -q` passes.

**M2-T23 — Security-engineer sign-off: RLS on `jobs`, lease double-execute risk, cancellation authority, approval spoofing**
- Owner: security-engineer
- Files: review of `src/agency_os/orchestration/*`, `src/agency_os/storage.py`, `src/agency_os/api.py`
- Depends on: M2-T09, M2-T10, M2-T11, M2-T12, M2-T13, M2-T14
- Parallelizable: n (needs queue + human review implemented)
- DoD: written sign-off recorded in this plan / PR; RLS policies on `jobs` verified (tenant A cannot select B's jobs); lease-reaper double-execute risk assessed (idempotency keys + approval-gated side effects per `docs/AGENT_MESH_AND_CONNECTORS.md`); cancellation authority confirmed per ADR-0007 (workspace_admin + agency_operator may cancel; client approvers may not).

**M2-T24 — M2 runbook / ops docs (restart drill, cancellation SOP, review-queue SOP)**
- Owner: technical-writer
- Files: `docs/ops/` (new, e.g. `docs/ops/m2-runbook.md`)
- Depends on: M2-T21, M2-T23
- Parallelizable: n (needs CI green + security sign-off content)
- DoD: runbook documents restart/resume drill, cancellation SOP, review-queue SOP, and on-call escalation; reviewed by technical-lead.

**M2-T25 — M2 exit gate review & golden-brief dry run (end-to-end survives restart)**
- Owner: release-manager / technical-lead
- Files: none (gate decision; evidence in tests + runbook)
- Depends on: all M2-T01…M2-T24
- Parallelizable: n
- DoD: golden-brief dry run executes a full 23-step campaign end-to-end, survives a simulated restart, reaches `awaiting_client_approval`, and isolation + security sign-off are on record; M2 gate declared met.

---

## 3. Dependency graph & critical path

Text adjacency (task → depends-on):

```
M2-T01  (root)  ──► M2-T02 ──┐
                            │
M2-T05  (root)              │
M2-T09  (root) ──► M2-T10 ──► M2-T11 ──► M2-T12 ──► M2-T13 ──┐
                              │                               │
M2-T01 ──────────────────────► M2-T07 ──► M2-T08              │
                                   │                          │
M2-T01 ───────────────────────────► M2-T14 ──► M2-T16 ───────┤
M2-T04 ───────────────────────────► M2-T06 ──────────────────┤
                                                              ▼
                                                       M2-T23 (security sign-off) ──► M2-T25 (gate)

M2-T11 ─► M2-T20 (fault injection)
M2-T01 ─► M2-T22 (observability)
M2-T17, T18, T19, T20 ─► M2-T21 (CI) ─► M2-T24 (runbook) ─┘
                                                          M2-T25
```

**Critical path (longest dependency chain):**
`M2-T01 → M2-T09 → M2-T10 → M2-T11 → M2-T12 → M2-T13 → M2-T23 → M2-T25`

with `M2-T06` and `M2-T16` merging into `M2-T23` as parallel prerequisites, and `M2-T07 → M2-T08 → M2-T19 → M2-T21 → M2-T24` as a parallel chain feeding `M2-T25`.

---

## 4. Exit criteria / gate checklist (M2)

| # | Criterion | Evidence needed | Checkbox |
|---|-----------|-----------------|----------|
| G1 | DAG engine: parallel execution where deps met; cycle detection; level computation | `pytest tests/orchestration/test_dag.py -q` passes; `grep` confirms no sequential execution loop in `run_campaign` | [ ] |
| G2 | Revision loops: agent_19/agent_69 only; bounded to max_revisions=2; dependents re-queued; halt to human review | `pytest tests/orchestration/test_revision.py -q` passes | [ ] |
| G3 | Durability: write-ahead transitions; skip-completed on restart; resume after simulated kill | `pytest tests/orchestration/test_resume.py -q` passes; golden-brief survives restart | [ ] |
| G4 | Queue & workers: SKIP LOCKED claim (no double-claim); retries 30s×4^n+jitter; per-step 10min + workflow 6h timeout; 60s reaper | `pytest tests/orchestration/test_workers test_retries test_timeouts -q` passes | [ ] |
| G5 | Cancellation: workspace_admin/operator cancel; client approver 403/404; in-flight finishes or caps; remaining steps cancelled | `pytest tests/api/test_workflows.py::test_cancel_rbac -q` passes | [ ] |
| G6 | Human review queue: `awaiting_client_approval` boundary; no agent sets `client_approved`; approve/reject transitions | `pytest tests/api/test_approvals.py -q` passes | [ ] |
| G7 | Cross-tenant isolation (extends M1): T1–T5 matrix 100% for jobs/steps/workflows; RLS negative test | `pytest tests/test_isolation.py -q` passes 100% | [ ] |
| G8 | Fault injection: no double-dispatch on external-side-effect steps | `pytest tests/orchestration/test_fault_injection.py -q` passes | [ ] |
| G9 | Observability: audit_events on every transition; metrics to stdout; `/workflows/{id}/timeline` | `pytest tests/api/test_timeline.py -q` passes | [ ] |
| G10 | CI green on every push; merge blocked on failure | CI workflow runs `pytest -q` (27+ passing) + compileall + lint | [ ] |
| G11 | Security-engineer sign-off | Written sign-off recorded (RLS on `jobs`, lease double-execute, cancellation authority) | [ ] |
| G12 | Restart/resume drill performed and documented | Runbook `docs/ops/m2-runbook.md`; drill executed and timed | [ ] |
| G13 | M2 exit gate | Release-manager/technical-lead declares gate met | [ ] |

M2 is **not** shippable until G1–G13 are checked, with G11 (security sign-off) and G12 (restart/resume drill) explicitly evidenced.

---

## 5. Risks to M2 delivery & mitigations

| Risk | Mitigation |
|------|------------|
| Lease-reaper double-executes a step with external side effects | All external-side-effect steps carry idempotency keys (`workflow_id:step_id:attempt`) and are approval-gated per `docs/AGENT_MESH_AND_CONNECTORS.md`; adversarial test M2-T20 |
| Revision loops ping-pong / burn tenant BYO-key tokens | Hard bound `max_revisions=2` (configurable), then halt to human review; only agent_19/agent_69 can emit |
| Provider hang stalls a step/workflow | Per-step `asyncio.wait_for` 10 min + workflow `wall_timeout_at` 6h + reaper; step fails → `needs_attention`, not whole-workflow death |
| One flaky 429 kills a 23-step campaign | Retry classification (429/5xx retryable; 401/validation fail fast) with backoff + jitter |
| Cross-tenant leak via unscoped `update_*`/`decide_approval`/`get_workflow` | Add `workspace_id` predicates to storage write/get methods (see Gaps) + RLS + isolation test matrix M2-T17 |
| In-process workers coupled to API host (no separate scaling) | Accepted for v1 per ADR-0006; documented upgrade path to SQS/Redis |
| `runtime.py` half-async defect copied into new executor | Delete/empty `runtime.py` and merge error classification into executor (ADR-0006 §32); `planner.py` deleted or explicitly retained |
| Open approval-timeout / max_revisions / transport (poll vs SSE) decisions stall implementation | Defaults locked (max_revisions=2, hold+reminders, polling); flagged as open questions for owner, not blockers |

---

## 6. Out of scope for M2 (explicit)

- Multimodal adapters (image/video/voice generation) — M3
- Live connectors (Meta, Google Ads, YouTube, TikTok, LinkedIn/X, HubSpot/Salesforce, WordPress/Shopify, Google Drive, Slack) — M5a
- Adobe on-client-machine track — M5b
- Billing UI, Stripe webhooks, subscription lifecycle — M6
- SSO/OIDC, WebAuthn, SCIM — deferred per ADR-0007
- Event sourcing / CQRS, saga compensation, multi-tenant fair scheduling — post-v1

---

## Gaps I found (with file:line evidence)

These are contradictions or missing pieces between the authoritative docs and current code that M2 must address (not silently resolved):

1. **`storage.py` write/get methods lack `workspace_id` predicate** — `update_step` (storage.py:260–267), `update_task` (storage.py:181–188), `update_workflow` (storage.py:269–276), `update_media_job` (storage.py:351–358) all `UPDATE … WHERE id=:id` with no tenant scope. ADR-0002 §19 flags `update_step()` touching by `step_id` alone. M2 must add `AND workspace_id=:w` to every mutating/get-by-id method. **Gap for M2-T17 / storage hardening.**
2. **`decide_approval` updates by `id` alone, no tenant predicate** — storage.py:213–223. ADR-0002 §19: "decide_approval() updates by `id` alone". M2 human review queue (M2-T14/T16) must scope by workspace. **Gap.**
3. **`pending_workflow_approval` queries by `workflow_id` only** — storage.py:204–211, no workspace filter. **Gap.**
4. **`get_workflow` / `get_task` / `get_approval` fetch by `id` only, no `workspace_id` predicate** — storage.py:239–258 (`get_workflow`), :175–179 (`get_task`), :198–202 (`get_approval`). ADR-0002 T4 meta-test requires every tenant lookup to be scoped. **Gap.**
5. **No `jobs` table exists** — storage.py `init_db` (storage.py:61–95) has no `jobs` table; ADR-0006 §24 requires it. **Gap for M2-T09.**
6. **`workflows` / `workflow_steps` lack M2 columns** — storage.py:69–70: no `cancel_requested`, `revision_count`, `max_revisions`, `wall_timeout_at` on `workflows`; no `attempt`, `lease_owner`, `lease_expires_at` on `workflow_steps`. ADR-0006 §24. **Gap for M2-T05.**
7. **`mesh.py` runs steps sequentially** — `for step in wf['steps']` at mesh.py:63 with dependency gating but no parallelism, no revision loop, no queue, no retry/timeout/cancel/resume. **Gap for M2-T01.**
8. **`runtime.py` is broken half-async** — `task = self.store.get_task(task_id)` etc. without `await` (runtime.py:16, 20, 23), returns coroutine objects. ADR-0006 §14: delete or merge into executor. **Gap for M2 runtime consolidation.**
9. **`planner.py` is dead code** — never referenced by API/mesh path (ADR-0006 §15). Must be deleted or explicitly retained. **Decision needed.**
10. **`CAMPAIGN_STEPS` tuples carry no per-step metadata** — mesh.py:10–34 are 4-tuples with no `timeout`, `max_attempts`, `critical`, or `allowed_revision_emitters`. ADR-0006 §32 requires optional per-step metadata. **Gap for M2-T01/T04.**
11. **Open questions not yet decided (owner input needed)** — ADR-0006 Q1 approval-timeout policy, Q2 default `max_revisions=2`, Q5 live-activity transport (poll vs SSE). Defaults assumed in this plan (hold+reminders, max_revisions=2, polling) but are not owner-locked.

No contradictions found between ADR-0006 and PRD §7 beyond the open questions above.

---

## Recommended first 3 tasks (2 engineers available)

With two engineers, start with the three dependency-free root tasks that unblock everything else:

1. **M2-T01 — DAG executor & scheduler split** (backend-engineer): foundation for parallel execution, revision loops, durability, observability, and human review. Blocks T02, T03, T04, T06, T07, T08, T13, T14, T22.
2. **M2-T09 — `jobs` table + SKIP LOCKED claim loop** (backend-engineer): foundation for workers, retries, timeouts, cancellation. Blocks T10, T11, T12, T13, T20, T23.
3. **M2-T05 — Workflow schema columns (revision_count, max_revisions, wall_timeout_at, cancel_requested, attempt, lease_*)** (backend-engineer, small): independent schema change following the existing idempotent `_ensure_column` pattern (storage.py:94–95). Blocks T06, T08.

Suggested split: Engineer A owns M2-T01 → M2-T03 → M2-T07 → M2-T08. Engineer B owns M2-T09 → M2-T10 → M2-T11 → M2-T12 → M2-T13. Both contribute to M2-T05 early. Test automation begins writing M2-T17 isolation fixtures as soon as T01/T09 surfaces code to test.
