# Phase 2 Orchestration Security Review

**Component:** `src/agency_os/orchestration/mesh.py`, `runtime.py`, `planner.py` + `src/agency_os/storage.py` workflow/task/step/approval methods  
**Review type:** Design review only — no code changes made  
**Status:** Phase 2 (DAG engine) gate review  
**Date:** 2026-11-22  
**Baseline:** `pytest -q` → 27 passed (2026-11-22)

---

## 1. Inspected files

| File | What was reviewed |
|---|---|
| `src/agency_os/orchestration/mesh.py` | Full file, esp. `run_campaign` lines 49-105, `create_campaign` lines 39-48 |
| `src/agency_os/orchestration/runtime.py` | Full file (`AgentRuntime.execute`, lines 15-36) |
| `src/agency_os/orchestration/planner.py` | Full file (dead code, unused `campaign_plan()`) |
| `src/agency_os/storage.py` | `get_workflow` (239-258), `get_task` (175-179), `update_task` (181-188), `create_approval` (190-196), `get_approval` (198-202), `pending_workflow_approval` (204-211), `decide_approval` (213-223), `create_workflow` (225-237), `send_message` (278-285), `list_messages` (287-301) |
| `src/agency_os/api.py` | Auth deps (lines 39-154), `/tasks/{task_id}/run` (471-482), `/workflows/{workflow_id}/run` (580-593), `/approvals/{approval_id}/decision` (508-528), `/messages` send (624-638) |
| `src/agency_os/security.py` | `Principal` (931-944), role model (235-252), `SecretVault` (761-847) |
| `docs/PRD_v1.md` §5 | User journeys (approval gate, BYO-key) |
| `docs/adr/0006-workflow-runtime.md` | Phase 2 DAG engine design |
| `docs/adr/0007-identity-authn-rbac.md` | Identity/authz design |

## 2. STRIDE-style threat table — orchestration component

| STRIDE | Threat | File:line | Current state | Residual risk |
|---|---|---|---|---|
| **S**poofing | Caller impersonates a workspace member to execute another tenant's task | `runtime.py:15-22`; `storage.py:175-179` | `execute` gets task by ID, credential by `task['workspace_id]`, never verifies caller membership | High — any valid session can execute any task by ID |
| **S**poofing | Caller re-runs another tenant's workflow via `run_campaign` | `mesh.py:49-57` | `run_campaign` derives `workspace` from stored `wf['workspace_id']` (line 54), no membership check inside mesh | Medium — api.py route guards it (lines 585-587), but mesh.py itself is unguarded and directly importable |
| **T**ampering | Re-run of a `failed`/`blocked`/`needs_attention` workflow without approval | `mesh.py:52` | Only `awaiting_client_approval`, `client_approved`, `revision_requested`, `completed` block re-run; `failed`, `blocked`, `needs_attention` are re-runnable | High — failed campaign can be re-run skipping the client-approval boundary |
| **T**ampering | Bypass human decision boundary via a direct `run_step` call | `mesh.py:52-53` (early return); `run_step` does not exist | `run_campaign` returns early at decision-boundary states; no `run_step` method exists in v1 | Medium — Phase 2 must not add `run_step` that bypasses the boundary |
| **I**nformation disclosure | Decrypted provider API key logged, returned, or stored in results | `mesh.py:57,80-83`; `runtime.py:22,28-30` | `output` dict (mesh.py:81-83) excludes key; no logging calls found in orchestration/ or storage.py (grep returned none) | Low-Medium — verified not exposed in output/results; UNVERIFIED whether `ProviderGateway.run` logs the key internally |
| **I**nformation disclosure | Task result (`context_json`/`result_json`) read across workspaces | `storage.py:175-179` (`get_task` no workspace filter); `api.py:474-476` (run route checks workspace) | `get_task` has no workspace predicate; `/tasks/{task_id}/run` route enforces workspace match; no GET `/tasks/{task_id}` route exists | Medium — `get_task` is unfiltered at the storage layer |
| **I**nformation disclosure | Cross-workspace agent-to-agent message injection | `mesh.py:76,86-88`; `storage.py:278-285` (`send_message` takes `workspace_id` from caller, no validation) | mesh.py derives `workspace` from the workflow for every message (scoped within a workflow); `send_message` itself enforces nothing | Medium — `send_message` accepts any `workspace_id` from caller |
| **E**levation of privilege | `decide_approval` called with spoofed `approved_by` | `storage.py:213-223`; `api.py:511` (`req.approved_by` client-supplied) | `decide_approval(approval_id, approved_by, ...)` takes `approved_by` as a parameter; api.py passes `req.approved_by` from the request body | High — `approved_by` is client-supplied and spoofable (noted in ADR-0007 §3) |
| **D**enial of service | One provider 429/5xx kills an entire 23-step campaign | `mesh.py:89-92` | Any provider exception → step `failed`, workflow `failed`, exception re-raised | Medium — addressed by Phase 2 retry/timeout design (ADR-0006 §4-5) |
| **D**enial of service | No per-workspace concurrency cap → noisy tenant starves others | `mesh.py:63-92` (sequential loop, no semaphore) | Sequential execution; no per-tenant concurrency limit | Low-Medium — Phase 2 adds per-workspace semaphore (ADR-0006 §3) |

## 3. Top 5 security findings (most-severe first)

### Finding 1 — Critical: `execute` runs any task by ID with no workspace membership check

**File:line:** `src/agency_os/orchestration/runtime.py:15-22` (and `storage.py:175-179` for `get_task`)

**Failure scenario:** An authenticated principal holding a valid session for workspace A calls `POST /tasks/{task_id}/run` (or invokes `AgentRuntime.execute` directly) with a `task_id` that belongs to workspace B. `runtime.execute` fetches the task by ID only (`storage.py:177: SELECT * FROM tasks WHERE id=:id`, no workspace predicate), then fetches the provider credential using `task['workspace_id']` (runtime.py:20-21) and decrypts that workspace's API key (runtime.py:22). The task executes under workspace B's credential. The api.py route at lines 474-476 *does* compare `task.get('workspace_id') != ws` and returns 404, so the HTTP path is currently defended — but `runtime.execute` itself contains no authorization check, so any non-HTTP caller (CLI, background job, future internal service) that imports `AgentRuntime` can execute any task in any workspace using that workspace's decrypted API key.

**Severity:** Critical

**Phase 2 control:** `AgentRuntime.execute` (or its Phase 2 executor replacement) must receive the caller `Principal` and verify membership in `task['workspace_id']` before fetching credentials or decrypting keys, following the `require_workspace` pattern in `api.py:104-135`. The storage-layer `get_task` should either accept a workspace filter or return 404-style "not found" when the caller's membership does not match (defense in depth per ADR-0007 §3 "object-level tenancy"). `planner.py` is dead code and must be deleted or explicitly archived so it cannot be resurrected as an unguarded execution path (ADR-0006 §9).

---

### Finding 2 — Critical: `decide_approval` accepts client-supplied `approved_by`, enabling approval spoofing

**File:line:** `src/agency_os/storage.py:213-223` (`decide_approval`); `src/agency_os/api.py:508-528` (`decide` route passes `req.approved_by`); ADR-0007 §3 flags this

**Failure scenario:** The `/approvals/{approval_id}/decision` route (api.py:509) accepts `ApprovalRequest` with a client-controlled `approved_by` field and passes it straight to `store.decide_approval(approval_id, req.approved_by, status, note)` (api.py:511). `decide_approval` (storage.py:215) writes `approved_by=:a` into the approval row with no check that `approved_by` equals the authenticated principal's `user_id`. A malicious client approver (or any workspace_member who can reach the route) can set `approved_by` to another user's ID and have approvals recorded as decided by that person, forging the audit trail and the consent record that gates connector execution (PRD §5.2).

**Severity:** Critical

**Phase 2 control:** `decide_approval` must set `approved_by` from the authenticated `Principal.user_id` (server-side identity, never a request field), exactly as ADR-0007 §3 mandates ("the decide endpoint writes `approved_by = user.id` (server-side identity, not a form field — today `req.approved_by` is client-supplied, spoofable)"). The `approved_by` parameter should be removed from the storage method signature or ignored in favor of the resolved principal. Every approval decision must emit an `audit_events` row with `actor_user_id`.

---

### Finding 3 — High: Failed/blocked/needs_attention workflows can be re-run without client approval

**File:line:** `src/agency_os/orchestration/mesh.py:52-53`

**Failure scenario:** `run_campaign` only refuses re-entry when status is in `('awaiting_client_approval', 'client_approved', 'revision_requested', 'completed')`. A workflow that ended in `failed` (mesh.py:91), `blocked` (mesh.py:69), or `needs_attention` (mesh.py:93) can be re-run by calling `run_campaign` again. The re-run (mesh.py:63-82) walks all steps, re-executing any non-completed step with the decrypted API key (mesh.py:57) and sends agent-to-agent handoff messages (mesh.py:86-88). This means a failed campaign can be retried — including steps that were already completed and steps whose output was never client-approved — bypassing the human decision boundary entirely. ADR-0006 §10 states the approval boundary "stays exactly where it is," but the current code does not enforce it for `failed`/`blocked`/`needs_attention` terminal states.

**Severity:** High

**Phase 2 control:** The Phase 2 state machine must treat `failed`, `blocked`, and `needs_attention` as non-re-runnable without an explicit, audited operator or client action (ADR-0006 §6 cancellation / §7 resumability distinguish resume-from-completed from re-run). `run_campaign` (or its executor successor) must extend the early-return guard at mesh.py:52 to include `failed`, `blocked`, and `needs_attention`, and must route those states through a human review queue (PRD §6.2) rather than silent re-execution. A separate, authorized "resume" path must be added that re-queues only incomplete steps and records the operator's intent in `audit_events`.

---

### Finding 4 — High: `run_campaign` derives workspace from the stored workflow, not from the authenticated session

**File:line:** `src/agency_os/orchestration/mesh.py:54` (`workspace=wf['workspace_id']`); caller `api.py:580-589` does enforce workspace match, but `mesh.py` itself does not

**Failure scenario:** `run_campaign(workflow_id, ...)` trusts `wf['workspace_id']` from the database (mesh.py:50-54) and uses it to fetch provider credentials (mesh.py:55), decrypt the API key (mesh.py:57), and scope all agent messages and events (mesh.py:76, 77, 87, 88, 101-102). The `mesh.py` method performs no check that the caller is a member of that workspace. The api.py route `/workflows/{workflow_id}/run` (api.py:580-587) *does* enforce `workflow.get('workspace_id') != ws → 404`, so the HTTP path is currently defended. However, `mesh.run_campaign` is directly importable and is called without a principal in tests (`tests/test_mesh_catalog.py:62`), and any future internal caller (CLI, worker, scheduled job) that invokes `mesh.run_campaign` directly would run under the workflow's stored workspace with no tenancy check — potentially executing and decrypting keys for a workspace the caller does not belong to.

**Severity:** High

**Phase 2 control:** `run_campaign` (and any Phase 2 executor/scheduler entry point) must accept a `Principal` and verify membership in `wf['workspace_id']` before touching credentials, messages, or events, mirroring `require_workspace` (api.py:104-135). Tenancy must be enforced at the orchestration layer, not assumed to be enforced only at the API route layer. All `store.event` and `store.send_message` calls must use the principal-verified workspace, not the workflow row's `workspace_id` alone.

---

### Finding 5 — Medium: `get_task` / `get_workflow` / `send_message` have no workspace filter at the storage layer

**File:line:** `src/agency_os/storage.py:175-179` (`get_task`); `storage.py:239-258` (`get_workflow`); `storage.py:278-285` (`send_message`)

**Failure scenario:** `Store.get_task(task_id)` (storage.py:177: `SELECT * FROM tasks WHERE id=:id`) returns the full task row including `context_json` and `result_json` with no workspace predicate. `Store.get_workflow(workflow_id)` (storage.py:242: `SELECT * FROM workflows WHERE id=:id`) likewise returns the full workflow including `plan_json`, `client_context_json`, `result_json` with no workspace predicate. `Store.send_message(message)` (storage.py:281-283) inserts `message['workspace_id']` as supplied by the caller with no validation that `from_role` belongs to that workspace. The API routes currently compensate (`/tasks/{task_id}/run` at api.py:474-476, `/workflows/{workflow_id}` at api.py:599-601, `/messages` send at api.py:625-638 using `principal.workspace_id`), but the storage methods themselves are unfiltered, so any code path that calls them directly (tests, CLI, background jobs, Phase 2 workers) can read or write cross-tenant data. UNVERIFIED whether any non-API caller currently bypasses the route-level checks.

**Severity:** Medium

**Phase 2 control:** Phase 2 must add workspace-scoped storage accessors (e.g. `get_task(task_id, workspace_id)`, `get_workflow(workflow_id, workspace_id)`) that append `AND workspace_id=:w` and return None on mismatch, following the "404 not 403" object-level tenancy pattern in ADR-0007 §3. `send_message` must validate that `from_role` and `to_role` are roles within `message['workspace_id']` (or reject cross-workspace handoffs). All internal callers, including Phase 2 queue workers, must use the scoped accessors.

---

## 4. Credential exposure (reviewed, not a Top 5 finding)

- `SecretVault().decrypt(credential['encrypted_key'])` is called at `mesh.py:57` and `runtime.py:22`.
- The decrypted `api_key` is passed only to `self.gateway.run(...)` (mesh.py:80, runtime.py:28).
- The `output` dict at mesh.py:81-83 (`text`, `structured`, `provider`, `model`, `usage`, `role_id`, `role`) and runtime.py:29 (`text`, `provider`, `model`, `usage`, `role_id`) **does not** include the key. Verified by reading both files.
- No `logging`/`logger`/`log.` calls exist anywhere in `src/agency_os/orchestration/` or `src/agency_os/storage.py` (grep returned no results). The key is not logged by the orchestration layer.
- **VERIFIED (2026-11-23):** `ProviderGateway.run` (`src/agency_os/providers/gateway.py:11-12`) delegates to `self.adapter(kind).complete(**kwargs)` with no logging. No provider file (`gateway.py`, `openai_compatible.py`, `anthropic.py`, `gemini.py`, `base.py`) contains any `logging`/`logger`/`log.`/`print`/`debug`/`info`/`warning`/`error` call. `api_key` is used only in HTTP headers (`Authorization: Bearer`, `x-api-key`) or the Gemini URL query param sent to the upstream provider — never logged. Request/response bodies are not logged. **Finding #6 is confirmed clean: no decrypted `api_key` logging internally.**

## 5. `run_step` bypass (reviewed, not a Top 5 finding)

- `run_step` does not exist anywhere in the repo (grep returned no results). `run_campaign` is the only execution entry point.
- The human-decision-boundary early return at mesh.py:52-53 is effective for `run_campaign` callers.
- **UNVERIFIED:** Whether Phase 2 will introduce a `run_step` method that could be called directly on an approval-blocked workflow. The Phase 2 design (ADR-0006) must explicitly prohibit any step-level execution path that bypasses the `awaiting_client_approval` / `client_approved` / `revision_requested` boundary.

## 6. Agent-to-agent message scoping (reviewed, not a Top 5 finding)

- Within `run_campaign`, all `send_message` calls use `workspace` derived from `wf['workspace_id']` (mesh.py:76, 87), so messages are scoped to the workflow's workspace.
- However, `store.send_message` (storage.py:278-285) accepts `message['workspace_id']` from the caller with no validation that `from_role` belongs to that workspace. A direct caller could fabricate a message with `from_role` from workspace A and `workspace_id` of workspace B.
- **UNVERIFIED:** Whether any caller other than mesh.py invokes `send_message` directly. The `/messages` POST route (api.py:624-638) overrides `workspace_id` with `principal.workspace_id` (api.py:635), so the HTTP path is scoped correctly.

---

## 7. Gate verdict

**"Gate verdict: Phase 2 DAG engine must not proceed until these controls are implemented."**

The orchestration layer currently enforces tenancy and the client-approval boundary only at the API route layer (`api.py`), not within the orchestration methods themselves (`mesh.py`, `runtime.py`) or the storage layer (`storage.py`). Since Phase 2 introduces queue workers, a scheduler, retry/reaper logic, and direct step execution (ADR-0006), execution paths will exist that do not pass through `api.py` route handlers. Without the controls below, Phase 2 workers could execute tasks, decrypt credentials, and send messages across tenant boundaries, and could re-run failed workflows past the client-approval gate.

---

## 8. Ordered remediation list (with owner roles)

| Order | Control | Owner role | File:line |
|---|---|---|---|
| 1 | `AgentRuntime.execute` / Phase 2 executor must verify caller membership in `task['workspace_id']` before credential fetch or decryption | backend-engineer | `runtime.py:15-22` |
| 2 | `decide_approval` must set `approved_by` from server-side principal, not client-supplied `req.approved_by` | backend-engineer | `storage.py:213-223`; `api.py:511` |
| 3 | Extend `run_campaign` early-return guard to block re-run of `failed`, `blocked`, `needs_attention`; add authorized resume path | backend-engineer | `mesh.py:52-53` |
| 4 | `run_campaign` / executor must accept `Principal` and verify membership in `wf['workspace_id']` before touching credentials, messages, events | backend-engineer | `mesh.py:49-57` |
| 5 | Add workspace-scoped storage accessors (`get_task`, `get_workflow` with `AND workspace_id=:w`); `send_message` must validate role-to-workspace membership | backend-engineer | `storage.py:175-179, 239-258, 278-285` |
| 6 | Confirm `ProviderGateway.run` does not log decrypted `api_key` | security-engineer | `providers/gateway.py` (VERIFIED clean 2026-11-23 — no logging calls in any provider file; `api_key` used only in upstream HTTP headers/URL) |
| 7 | Delete or archive dead `planner.py` so it cannot become an unguarded execution path | technical-lead | `planner.py` (full file) |
| 8 | Add cross-tenant isolation test suite covering task/workflow/message read/write across workspaces | qa-lead | tests (new) |
| 9 | Security-engineer sign-off on Phase 2 executor + storage changes before DAG engine merge | security-engineer | gate |

---

## 9. Items marked UNVERIFIED

1. Whether `ProviderGateway.run` logs the decrypted `api_key` internally — **VERIFIED clean (2026-11-23)**; see §4 credential exposure. `src/agency_os/providers/gateway.py` and all provider adapters contain no logging calls; `api_key` is only sent to upstream providers, never logged.
2. Whether any non-API caller currently invokes `mesh.run_campaign`, `AgentRuntime.execute`, `store.get_task`, `store.get_workflow`, or `store.send_message` directly and bypasses route-level workspace checks (only `tests/test_mesh_catalog.py` calls `mesh.run_campaign` directly, with workspace `'w'`).
3. Whether `store.get_session_by_hash`, `store.get_user_by_id`, `store.list_workspace_members_for_user`, `store.get_workspace_member`, `store.list_workflows`, `store.list_events`, `store.list_artifacts`, `store.save_provider`, `store.get_provider`, `store.get_provider_profile` enforce workspace scoping at the storage layer (not read in full for this review; only workflow/task/step/approval methods ~lines 141-227 were reviewed per the brief).

---

**Deliverable file created:** `/Volumes/MTNEW/mtaiagency/docs/security/phase2-orchestration-review.md` (NEW)  
**No source files modified. No commits made.**
