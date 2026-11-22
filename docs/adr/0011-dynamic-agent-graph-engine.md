# ADR-0011: Phase 2 Dynamic Agent Graph (DAG) engine — replace linear campaign execution in `orchestration/mesh.py`

- Status: Design record only — nothing in this ADR is implemented. (2026-11-22)
- Deciders: user (quality-first locked; full agency 69 roles/14 departments; isolation non-negotiable; M2 = durable workflow runtime); solution-architect (author); backend-engineer owns implementation of `orchestration/executor.py` + `orchestration/scheduler.py`; qa-lead gate on revision-loop and isolation tests; security-engineer review of tenancy rule before merge.
- Date: 2026-11-22
- Related: ADR-0002 (workspace tenancy + `workspace_id` on `approvals`/`workflow_steps`), ADR-0003 (Alembic chain, `AGENCY_DATABASE_URL`), ADR-0006 (workflow runtime — queue, leases, retries, cancellation, resume; this ADR refines its DAG semantics into a concrete contract), ADR-0007 (Principal, require_workspace, roles), ADR-0008 (capability check order, metering), `src/agency_os/orchestration/mesh.py` (`run_campaign` lines 49–105), `src/agency_os/orchestration/runtime.py`, `src/agency_os/orchestration/planner.py`, `src/agency_os/storage.py` (workflow/step/task methods), `src/agency_os/security.py` (Principal, require_workspace), `docs/PRD_v1.md` §5 (workflow/runtime), §6 (acceptance criteria), §7 (M2 milestone)

## Context

`src/agency_os/orchestration/mesh.py` currently runs the 23-step `CAMPAIGN_STEPS` in a plain sequential `for step in wf['steps']` loop (lines 63–92). Dependency metadata exists (`depends_on` zero-based indexes into `CAMPAIGN_STEPS`, resolved to role IDs) and a dependency gate marks unmet steps `blocked`, but:

- No parallelism: research steps 3/4 (Market Research, Competitor Intelligence), media/social/digital fan-out steps 15/17/19, and creative steps 10/11 all run one after another despite having no ordering between them.
- No revision loop: `agent_19` (Creative Quality Controller) and `agent_69` (Quality & Compliance Director) cannot push work back to a previous step; quality gates are advisory only.
- One flaky provider 429 marks the whole workflow `failed` and kills all downstream review (lines 89–92).
- Restart resumability is limited to "skip steps already `completed`"; blocked/failed steps do not resume.
- `runtime.py` is half-async (calls async `Store` methods without `await`) and duplicates mesh logic; `planner.py` is dead code. ADR-0006 already decides to consolidate executor/scheduler into `orchestration/executor.py` + `orchestration/scheduler.py` and delete/empty `runtime.py` + `planner.py`. This ADR contracts that executor/scheduler boundary.

PRD §5 (workflow/runtime), §6.2 and §7 M2 require: dependency enforcement with `blocked` steps, async durable execution with resume, retries/backoff, per-step timeouts, cancellation, structured-handoff contract, human review queue, and golden-brief regression. ADR-0006 §4–6 covers queue/lease/retry/timeout/cancellation/resume; ADR-0011 contracts the *DAG execution algorithm* and the *quality revision loop* on top of that substrate.

## Decision summary

The following decisions are frozen for Phase 2 and traceable to the cited ADR/PRD sections. Each is a contract the backend engineer codes against and the test-automation engineer verifies.

1. **DAG replaces the sequential loop.** Steps become DAG nodes with `depends_on` edges; execution order is derived from the graph, not from list position. Traces to ADR-0006 §1 (finish the async DAG engine), PRD §6.2 (dependency enforcement), PRD Appendix A (`CAMPAIGN_STEPS` dependency order).
2. **Parallel execution of ready steps.** Multiple steps whose dependencies are all `completed` run concurrently (async), bounded by a per-workspace concurrency semaphore (default 4, `AGENCY_MAX_PARALLEL_STEPS`). Traces to ADR-0006 §3, PRD §6.2 (async durable execution).
3. **Failed step blocks dependents; never skips silently.** A failed step marks itself `failed`, marks all transitively dependent steps `blocked`, and the workflow status reflects `needs_attention` (not `failed-dead` unless the step is critical-path). Traces to ADR-0006 §5, PRD §6.2 (blocked never run out of order).
4. **Bounded quality revision loop.** After a step completes, only `agent_19` or `agent_69` may trigger a `request_revision`. A revision creates a new step node (`revision_of` pointing at the revised step) carrying `revision_feedback`; dependents of the revised step re-run with the revised output. Max revision-chain depth 3. Traces to ADR-0006 §4, PRD §5.1 step 6, PRD §5.2 (rejection → `revision_requested`).
5. **Durable, resumable execution.** Every step state change persists to `workflow_steps` (status, result_json, task_id, sequence_no) before the next begins. On `run_campaign` re-invocation, `completed` steps are not re-executed; `blocked`/`failed` steps resume from where they left off. Each step carries a `task_id` into the `tasks` table. Traces to ADR-0006 §7, PRD §6.2 (resume from last completed step).
6. **Cancellation semantics.** `cancel_campaign` sets `cancellation_requested_at`; workers stop starting new steps; in-flight steps complete but their dependents do not start. Workflow transitions to `cancelled`. Traces to ADR-0006 §6, PRD §6.2 (cancellation).
7. **Cycle rejection at campaign creation.** `create_campaign` runs topological sort + cycle detection over the planned DAG; a cycle returns HTTP 400 and no workflow is created. Traces to ADR-0006 §1, PRD §6.2 (a step whose dependencies have not completed is `blocked`, never run out of order — a cycle makes that unsatisfiable).
8. **Steps with no dependencies run immediately at campaign start.** In-degree-zero steps are seeded into the ready set when `run_campaign` begins. Traces to ADR-0006 §3, PRD §5.1 (workflow runner executes in dependency order).
9. **Tenancy from authenticated session, never request.** All DAG operations scope by `workspace_id` resolved from the authenticated `Principal` (ADR-0007), never from a request body/query parameter. Cross-workspace access returns 404 (not 403, to avoid existence oracles). Traces to ADR-0002 §4–5, ADR-0007 §Authorization, ADR-0010 §1.3.
10. **Executor/scheduler split; `mesh.py` stays the DAG definition + context builder.** `mesh.py` keeps `CAMPAIGN_STEPS`, `create_campaign`, and structured-deliverable checking; the executor moves to `orchestration/executor.py` + `orchestration/scheduler.py`; `runtime.py` and `planner.py` are deleted/emptied per ADR-0006 §9. Traces to ADR-0006 §9.
11. **No external broker in v1.** The durable queue is Postgres `SKIP LOCKED` (ADR-0006 §2); no Redis/SQS/Temporal added for the DAG engine. Revisit only at > ~50 concurrent workers. Traces to ADR-0006 §2, ADR-0001 (smallest isolation-preserving footprint, ~$0–100/mo).
12. **Approvals boundary unchanged.** The workflow still ends at `awaiting_client_approval`; `client_approved`/`revision_requested` are human decisions; no agent can mark `client_approved`; no external action unlocks before approval. Traces to ADR-0006 §11, PRD §5.2, PRD §6.7.

## The contracts

### a. DAG execution contract (algorithm)

**Graph model.** `CAMPAIGN_STEPS` (mesh.py lines 10–34) is the static plan: each entry `(role_id, name, objective, deps)` where `deps` are zero-based indexes into `CAMPAIGN_STEPS`. `create_campaign` resolves each `deps[index]` to the predecessor's `role_id` and persists `depends_on_json` per step plus a computed `level` (DAG depth: 0 for roots, `1 + max(level of dependencies)` otherwise). Each step row also stores `sequence_no` (original plan order) and `revision_of` (NULL unless a revision node).

**Runnable predicate.** A step is runnable when:
- its status is `queued` (not `completed`, `failed`, `blocked`, `cancelled`), AND
- every dependency step id in `depends_on` has status `completed`.

A step with zero dependencies is runnable at campaign start.

**Execution loop (`run_campaign`).**

1. Load workflow + steps; verify `workspace_id` matches the authenticated Principal's workspace (404 otherwise).
2. If `status` is `awaiting_client_approval` / `client_approved` / `revision_requested` / `completed`/`cancelled`, return the current human-decision-boundary summary (unchanged behavior from mesh.py lines 52–53).
3. Build in-degree map: `indeg[step] = count of dependencies not yet completed`. Seed the ready set with all `indeg == 0` steps whose status is `queued`.
4. While the ready set is non-empty and `cancellation_requested_at` is NULL:
   - Take a batch of ready steps bounded by the per-workspace concurrency semaphore.
   - Execute the batch concurrently (asyncio task group / gather): for each step, resolve provider credential (decrypt via SecretVault), build the payload (brief + client_context + upstream_handoffs from completed dependencies), create a `tasks` row, mark step `running` + `task_id`, send assignment message + audit event, call `gateway.run`, parse `_structured_deliverable`, mark task `completed` and step `completed` + `result_json`, persist, send deliverable_handoff messages to direct downstream recipients + audit event.
   - For each step that just completed: decrement `indeg` of each dependent; if a dependent's `indeg` reaches 0 and it is `queued`, add it to the ready set.
   - For each step that failed: mark step `failed`, mark task `failed`; then mark every transitively dependent step (reachable via dependents edges) that is still `queued` as `blocked` (persist `result_json = {'blocked_reason': 'dependency_failed', 'failed_step': <id>}`). Do NOT schedule blocked steps. Emit audit event `agent.step.failed` / `agent.step.blocked`.
   - Recompute the ready set from the updated in-degree map; loop.
5. Termination: no ready steps remain.
   - If every step is `completed` → workflow `awaiting_client_approval`, create approval record (unchanged).
   - If any step is `failed` or `blocked` and no ready steps remain → workflow `needs_attention`, summary lists `failed_steps` and `blocked_steps`.
6. Persist final workflow status + summary; emit `workflow.finished` audit event.

**Failure semantics.** A provider exception on one step fails *only that step* (and blocks its dependents); it does not fail the whole workflow. Non-retryable errors (auth 401, validation failure, `needs_internal_review` declared by model) fail fast; retryable errors (provider 429/5xx, network, lease loss) go through the ADR-0006 retry/backoff path (`max_attempts=3`, exponential backoff `30s × 4^n` + jitter) before the step is finally `failed`.

**Cycles.** `create_campaign` performs a topological sort (Kahn's algorithm) over the planned graph before persisting. If a cycle is detected, raise → API maps to HTTP 400 `{"error": "campaign_plan_cycle", "message": "The campaign plan contains a dependency cycle"}` and no workflow/step rows are written.

### b. Quality-driven revision loop contract

**Who may trigger.** Only `agent_19` (Creative Quality Controller) or `agent_69` (Quality & Compliance Director) may call `request_revision`. Enforced in code by role check against the step's `role_id` / the authenticated Principal's role, not by convention.

**Trigger.** `request_revision(workflow_id, from_step_id, to_step_id, feedback)`:
- Validates `from_step_id` is `completed` and `to_step_id` exists in the same workflow/workspace (404 otherwise; cross-workspace → 404).
- Validates revision depth: walk the `revision_of` chain from `to_step_id`; if chain length >= 3, reject (HTTP 400 `revision_depth_exceeded`) to prevent infinite loops.
- Creates a new revision step node: `id=new_id('step')`, `role_id = to_step_id's role_id`, `objective = to_step_id's objective`, `depends_on = [from_step_id]`, `revision_of = from_step_id`, `revision_feedback = feedback`, `level = from_step.level + 1`, `status = queued`, `sequence_no = to_step_id.sequence_no` (preserves position), `task_id = NULL` until run.
- Increments `workflows.revision_count` (per ADR-0006 `revision_count`/`max_revisions`, default max 2 — see Open Questions for the interaction with per-chain depth 3).
- Inserts a revision edge: every step that directly depended on `to_step_id` now also depends on the new revision node (or the graph is recomputed so dependents re-run after the revision completes). Simplest consistent rule: dependents of `to_step_id` become `blocked` until the revision node completes; once the revision node completes, their in-degree is recomputed against the revision node's output.

**Re-run semantics.** When the revision node completes, its `result_json` becomes the upstream handoff for dependents. Dependent steps that were `blocked` awaiting `to_step_id` are re-queued with the revision output injected into `upstream_handoffs` (they re-run with the revised context). A step may be re-run multiple times across distinct revision chains (bounded by depth 3 per chain).

**Boundary.** Revision loops stop dead at the client-approval boundary: once a workflow reaches `awaiting_client_approval`, no further `request_revision` is accepted by the DAG engine (revision goes through the human approval/rejection flow instead — rejection → `revision_requested` → human re-enters the workflow with revision context, PRD §5.2).

### c. Durability contract

- **Persist-before-proceed.** Every step state change (`queued` → `running` → `completed`/`failed`/`blocked`) is written to `workflow_steps` (status, result_json, task_id, sequence_no) and the matching `tasks` row before the next step depending on it is started. This is the write-ahead that makes restart safe.
- **Resume on re-invocation.** `run_campaign` re-invocation loads existing step statuses; `completed` steps are skipped (not re-executed); `blocked`/`failed` steps resume from where they left off (blocked steps become runnable once dependencies complete; failed steps may be retried via `run_step`).
- **Task linkage.** Each step has `task_id` FK-ish link to `tasks.id` for the actual agent execution; the task row holds `workspace_id`, `client_id`, `role_id`, `objective`, `context_json`, `status`, `result_json`.
- **Cancellation.** `cancel_campaign(workflow_id)` sets `workflows.cancellation_requested_at` and status `cancelling`; workers check before starting each step and before each revision re-queue. In-flight provider calls finish (bounded by the 10-min per-step timeout) and their result is stored; their dependents do not start. Workflow transitions to `cancelled`. Cancellation never deletes data; decided approvals remain decided.

### d. API surface (exact names backend engineer will implement)

All methods are on `AgentMesh` (mesh.py). `workspace_id` is resolved from the authenticated session `Principal`, never accepted from the caller.

| Method | Signature | Purpose |
|---|---|---|
| `AgentMesh.create_campaign` | `async create_campaign(workspace_id, client_id, brief) -> workflow dict` | Unchanged signature; plan now includes DAG metadata (`level`, `revision_edges`) and cycle detection (HTTP 400 on cycle). |
| `AgentMesh.run_campaign` | `async run_campaign(workflow_id, provider_id, model) -> dict` | DAG execution per §a above. |
| `AgentMesh.run_step` | `async run_step(workflow_id, step_id, provider_id, model) -> dict` | Run a single step (used for revision re-run and retry). |
| `AgentMesh.get_ready_steps` | `async get_ready_steps(workflow_id) -> list[step]` | Steps whose dependencies are met and not yet run. |
| `AgentMesh.request_revision` | `async request_revision(workflow_id, from_step_id, to_step_id, feedback) -> dict` | Trigger a bounded revision loop (§b). |
| `AgentMesh.cancel_campaign` | `async cancel_campaign(workflow_id) -> dict` | Cancel remaining steps (§c). |

Return shapes (frozen for the contract; exact JSON keys to be pinned by the backend engineer against these names):
- `create_campaign`: `{'id','workspace_id','client_id','name','status','brief','plan':[{'id','role_id','role','objective','depends_on','level','revision_of','sequence_no'}],'client_context'}`
- `run_campaign`: `{'workflow_id','status','completed_steps','total_steps','results':[{'role_id','role','task_id','status','result'}],'blocked_steps':[...],'failed_steps':[...],'approval': {... or None}}`
- `run_step`: `{'step_id','status','task_id','result'}`
- `get_ready_steps`: `[{'id','role_id','role','objective','depends_on','level','sequence_no','status'}, ...]`
- `request_revision`: `{'workflow_id','revision_step_id','revision_of','revision_feedback','depth','status'}`
- `cancel_campaign`: `{'workflow_id','status','cancellation_requested_at'}`

### e. Data model additions (Alembic migration in the ADR-0003/0006 chain)

`workflow_steps`: add columns
- `level` INTEGER — DAG depth (0 = root).
- `revision_of` TEXT — FK-ish to another `workflow_steps.id` (NULL unless this is a revision node).
- `revision_feedback` TEXT — the feedback text that triggered this revision node.
- `retry_count` INTEGER DEFAULT 0.
- `max_retries` INTEGER DEFAULT 3.

`workflows`: add columns
- `dag_metadata` JSON — cached DAG metadata (levels, revision edges, critical-path flags).
- `cancellation_requested_at` TEXT — ISO timestamp when cancel was requested (complements ADR-0006's `cancel_requested BOOLEAN`).

(ADR-0006's `workflows.cancel_requested BOOLEAN DEFAULT false`, `revision_count INTEGER DEFAULT 0`, `max_revisions INTEGER DEFAULT 2`, `wall_timeout_at TIMESTAMPTZ`, and `workflow_steps.attempt INTEGER DEFAULT 0`, `lease_owner TEXT`, `lease_expires_at TIMESTAMPTZ` remain as decided there; ADR-0011's columns are additive and compatible.)

### f. Tenancy enforcement

- Every DAG method resolves `workspace_id` from the authenticated `Principal` (ADR-0007 `require_workspace` / session-derived membership), never from request body or query params.
- All reads/writes on `workflows`, `workflow_steps`, `tasks`, `agent_messages`, `audit_events` are scoped `WHERE workspace_id = :w` (application layer) in addition to RLS (ADR-0002 §4).
- Cross-workspace access (caller from workspace A acting on workflow/step/task in workspace B) returns HTTP 404, not 403, to avoid existence oracles (ADR-0002 T2/T4, ADR-0007 §Authorization).
- `agency_operator` break-glass cross-tenant access (ADR-0002 §6) uses the audited `agency_support` path with explicit `SET app.workspace_id` + dual audit events; it is not an ambient DAG API.

## Options considered and rejected

1. **Keep the linear sequential loop (`mesh.py` status quo).** Rejected — defeats parallel agent work (research fan-out, media/social/digital fan-out, creative steps 10/11 have no mutual ordering), contradicts PRD §6.2 async durable execution and ADR-0006 §3, and is the known architecture debt ADR-0006 exists to remove.
2. **Pure event-driven pub/sub (e.g., SNS/SQS or Redis streams) for step dispatch.** Rejected — adds operational complexity (broker, visibility-timeouts, DLQs, cross-service tracing) not needed at 1–10 tenants; Postgres `SKIP LOCKED` (ADR-0006 §2) gives transactional, crash-safe, restart-friendly queueing with zero new infra. Documented upgrade path.
3. **External DAG engine (Temporal / Airflow / Prefect / Step Functions).** Rejected — whole platform to learn/host/pay, SDK impedance with the Python stack, overkill for 23-step DAGs at pilot scale. Revisit if campaign complexity (branching, human SLAs per step) explodes (ADR-0006 §4).
4. **Schema-per-tenant / DB-per-tenant for isolation.** Rejected by ADR-0002 (shared schema + mandatory `workspace_id` + RLS); the DAG engine inherits that decision and adds no tenancy model of its own.

## Consequences

Positive:
- Parallel execution shortens a 23-step campaign (est. 30–50% wall-clock on provider-latency-bound work).
- Revision loops encode the PRD quality gate mechanically (`agent_19`/`agent_69` can push work back).
- One flaky provider 429 no longer kills the whole campaign; failed step blocks only its dependents.
- Resume-after-restart makes campaigns survivable across the single-host deployable (ADR-0001).
- Deterministic DAG algorithm is testable end-to-end (fault-injection, cycle rejection, revision depth).

Negative / costs:
- More complex state machine (queued/running/completed/failed/blocked/cancelled + revision edges) — harder to debug than a linear loop.
- More DB writes (persist-before-proceed per step transition) — negligible at pilot scale, note for Stage B.
- Revision loops can ping-pong (bounded by depth 3 per chain; `max_revisions` default 2 at workflow level per ADR-0006 — see Open Question).
- `needs_attention` can mask too many things if error classification is sloppy — mitigate with distinct statuses (`needs_internal_review` vs `needs_human_input` vs `failed_retryable`).

Risks:
- Lease-reaper bugs (ADR-0006) can double-execute steps — harmless for read-only research, not harmless for future external-side-effect steps; those must carry idempotency keys and be approval-gated per `docs/AGENT_MESH_AND_CONNECTORS.md`.
- RLS policies on `jobs`/`workflow_steps` must be right (tenant data); T1–T3 isolation tests (ADR-0002) are the gate.

## Open questions for the owner (materially block Phase 2)

1. **Revision depth vs workflow max_revisions interaction.** ADR-0006 sets `workflows.max_revisions INTEGER DEFAULT 2` (workflow-level revision budget); ADR-0011 sets per-chain depth 3. Confirm whether the workflow-level budget (2) and per-chain depth (3) are intended to coexist, and which takes precedence when both apply. Recommendation: workflow-level `max_revisions` gates total revision nodes across the workflow; per-chain depth 3 gates a single chain; halt at `revision_requested` when either is exhausted.
2. **Default `max_revisions=2`** — too strict or too loose? Each loop burns tenant provider tokens (BYO keys).
3. **Unattended runs:** may a workflow auto-continue through the QA gate without human touch when all revisions pass (as today), or must a human click "continue" at the QA step? (Recommend: auto-continue to client boundary; human decides only at client approval and on `needs_attention`.)
4. **Critical-step semantics:** should any step be workflow-fatal? (Recommend no — always `needs_attention` + blocked dependents; after 3 consecutive provider failures, pause as `needs_attention` per ADR-0006 §5.)

## Traceability matrix

| ADR-0006 / PRD requirement | Where satisfied in this ADR | Verifying gate |
|---|---|---|
| DAG engine replaces linear loop (ADR-0006 §1) | Decision 1; `run_campaign` algorithm §a | Backend implements executor/scheduler; tests: sequential vs DAG order preserved |
| Parallel ready steps (ADR-0006 §3; PRD §6.2) | Decision 2; §a execution loop | Concurrency test: independent steps complete together |
| Failed step blocks dependents, not silent skip (ADR-0006 §5; PRD §6.2) | Decision 3; §a failure semantics | Fault-injection test: one provider 429 → only dependents blocked |
| Revision loop, agent_19/agent_69 only (ADR-0006 §4; PRD §5.1/§5.2) | Decision 4; §b | Role-enforcement test: other roles get 403/404; depth-3 rejection test |
| Durable resume, skip completed (ADR-0006 §7; PRD §6.2) | Decision 5; §c | Restart test: re-invoke run_campaign, completed steps not re-executed |
| Cancellation (ADR-0006 §6; PRD §6.2) | Decision 6; §c | Cancel test: no new steps start; in-flight finish; status cancelled |
| Cycle rejection at creation (ADR-0006 §1; PRD §6.2) | Decision 7; §a cycles | Test: cyclic depends_on → HTTP 400, no rows written |
| Tenancy from session, 404 cross-workspace (ADR-0002; ADR-0007; ADR-0010 §1.3) | Decision 9; §f | T1/T2/T4 isolation matrix; cross-workspace workflow/step access → 404 |
| Approvals boundary unchanged (ADR-0006 §11; PRD §5.2) | Decision 12; §b boundary | Test: no agent marks client_approved; revision stops at approval boundary |
