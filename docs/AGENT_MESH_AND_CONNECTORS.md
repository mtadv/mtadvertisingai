# Agent mesh and connector contract

## Agent-to-agent protocol
Every handoff contains workspace_id, workflow_id, client_id, from_role, to_role, message_type, subject, body, created_at. Messages are persisted. Deliverables from upstream agents are injected into downstream context together with the immutable client-context snapshot selected when the workflow was created. The workflow runner enforces predecessor completion and records each transition.

## Client truth and review boundary

Create the client before its first workflow. Its brand context is versioned on every material update, and a workflow records the exact version it used. Campaign runs end at `awaiting_client_approval`, which creates a workflow-bound approval record. An approval moves the workflow to `client_approved`; a rejection moves it to `revision_requested`. Neither decision executes an external action.

Each model is asked for a structured handoff with `deliverable`, `assumptions`, `evidence`, `risks`, `handoff_requirements`, and `quality_checks`. The raw response is retained, and a malformed handoff is explicitly marked `needs_internal_review` instead of being silently presented as validated work.

## Extending the workflow
Edit `src/agency_os/orchestration/mesh.py` and add a tuple to `CAMPAIGN_STEPS`: `(role_id, display_name, objective, [zero-based dependency indexes])`. Keep dependencies acyclic. The runner resolves dependency role IDs, stores assignments, invokes the role prompt and sends output handoffs.

## Connector contract
A real connector must implement: OAuth/API-key authentication; least-privilege scopes; account/workspace binding; capability declaration; `validate_connection`; `execute(action, payload)`; idempotency keys; rate-limit handling; retry/backoff; webhook verification; normalized errors; audit events; and dry-run mode. Never mark a connector live until credentials, account access and a real read/write smoke test pass.

## Approval boundary
Require human approval for publishing, sending DMs/email, changing budgets/bids, launching ads, deleting or overwriting customer data, external spend, crisis statements and final print-house release. Read-only research and draft creation may run automatically.
