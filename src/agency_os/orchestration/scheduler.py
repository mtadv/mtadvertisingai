from __future__ import annotations

import asyncio
import json
import os
import random
from collections import deque
from datetime import datetime, timezone

from ..models import new_id
from ..security import Principal, SecretVault
from ..config import DEFAULT_PROVIDER, DEFAULT_MODEL
from ..providers.gateway import ProviderGateway
from .executor import StepExecutor, STEP_TIMEOUT_SECONDS

# Concurrency cap for ready steps executed in parallel within a single workspace.
# Override with AGENCY_MAX_PARALLEL_STEPS (ADR-0011 §a / Decision 2).
DEFAULT_MAX_PARALLEL_STEPS = 4

# Retry/backoff policy (ADR-0011 §a / ADR-0006 §4).
# Retryable failures are retried up to `max_retries` times with backoff
# 30s × 4^n + jitter before the step is finally marked `failed`.
BACKOFF_BASE_SECONDS = 30.0
BACKOFF_FACTOR = 4.0


class DAGScheduler:
    """Dynamic Agent Graph execution loop (ADR-0011 §a).

    Drives a workflow's steps as a DAG: steps whose dependencies are all
    ``completed`` become runnable and are executed concurrently (bounded by a
    per-workspace semaphore). A failed step fails only itself and blocks its
    transitively dependent steps; the workflow ends ``needs_attention`` or
    ``awaiting_client_approval``.
    """

    def __init__(self, mesh, store, registry, gateway=None, principal: Principal | None = None):
        self.mesh = mesh
        self.store = store
        self.registry = registry
        self.gateway = gateway or ProviderGateway()
        self.executor = StepExecutor(registry, store, gateway)
        self._semaphores: dict[str, asyncio.Semaphore] = {}
        self._max_parallel_values: dict[str, int] = {}
        self.principal = principal
        self.workspace_id: str | None = principal.workspace_id if principal else None

    # ------------------------------------------------------------------ setup
    def _max_parallel(self, workspace_id: str) -> int:
        try:
            value = max(1, int(os.getenv("AGENCY_MAX_PARALLEL_STEPS", str(DEFAULT_MAX_PARALLEL_STEPS))))
        except (TypeError, ValueError):
            value = DEFAULT_MAX_PARALLEL_STEPS
        self._max_parallel_values[workspace_id] = value
        return value

    def _semaphore_for(self, workspace_id: str) -> asyncio.Semaphore:
        sem = self._semaphores.get(workspace_id)
        if sem is None:
            sem = asyncio.Semaphore(self._max_parallel(workspace_id))
            self._semaphores[workspace_id] = sem
        return sem

    def _is_retryable(self, exc: BaseException) -> bool:
        """Classify failures: auth/config problems fail fast; provider/transient
        errors (429/5xx, network, timeout) are retried with backoff."""
        msg = str(exc).lower()
        non_retryable = (
            "connect provider" in msg,
            "no api key" in msg,
            "unauthorized" in msg,
            "invalid" in msg and "credential" in msg,
        )
        return not any(non_retryable)

    def _backoff(self, attempt: int) -> float:
        """30s × 4^n + full jitter (ADR-0011 §a)."""
        base = BACKOFF_BASE_SECONDS * (BACKOFF_FACTOR ** attempt)
        return base + random.uniform(0.0, base)

    # ---------------------------------------------------------- dependency graph
    def _build_graph(self, steps: list[dict]):
        """Return (step_by_id, deps, dependents, indeg).

        ``depends_on`` entries may be role IDs (base plan) or step IDs
        (revision nodes). Resolve each to a dependency step id.
        """
        step_by_id = {s['id']: s for s in steps}
        role_to_step = {s['role_id']: s['id'] for s in steps}
        step_ids = set(step_by_id)

        def resolve(dep):
            if dep in step_ids:
                return dep
            if dep in role_to_step:
                return role_to_step[dep]
            return None

        deps: dict[str, list[str]] = {}
        dependents: dict[str, list[str]] = {sid: [] for sid in step_by_id}
        indeg: dict[str, int] = {}
        for s in steps:
            sid = s['id']
            raw = s.get('depends_on') or []
            dep_ids = [d for d in (resolve(r) for r in raw) if d is not None]
            deps[sid] = dep_ids
            for d in dep_ids:
                dependents.setdefault(d, []).append(sid)
            indeg[sid] = len(dep_ids)
        return step_by_id, deps, dependents, indeg

    # ----------------------------------------------------------- status helpers
    async def _workflow(self, workflow_id: str) -> dict | None:
        return await self.store.get_workflow(workflow_id, self.workspace_id)

    async def _cancelled(self, workflow_id: str) -> bool:
        wf = await self._workflow(workflow_id)
        return bool(wf and wf.get('cancellation_requested_at'))

    async def _mark_blocked(self, workspace_id: str, step_id: str, failed_step_id: str):
        await self.store.update_step(
            step_id,
            'blocked',
            result={'blocked_reason': 'dependency_failed', 'failed_step': failed_step_id},
        )
        await self.store.event(
            workspace_id, 'agent_mesh', 'agent.step.blocked',
            {'step_id': step_id, 'failed_step': failed_step_id},
        )

    async def _block_dependents(self, workspace_id: str, step_id: str,
                                dependents: dict[str, list[str]],
                                step_by_id: dict[str, dict]):
        """Mark every transitively dependent step still ``queued`` as ``blocked``."""
        seen = set()
        stack = [step_id]
        blocked = []
        while stack:
            current = stack.pop()
            for dep in dependents.get(current, []):
                if dep in seen:
                    continue
                seen.add(dep)
                step = step_by_id.get(dep)
                if not step:
                    continue
                if step.get('status') == 'queued':
                    await self._mark_blocked(workspace_id, dep, step_id)
                    blocked.append(dep)
                # Only propagate through steps that were queued; a completed or
                # already-blocked branch stops here.
                if step.get('status') in ('queued', 'blocked'):
                    stack.append(dep)
        return blocked

    # --------------------------------------------------------------- single step
    async def _run_one(self, step: dict, workflow: dict, provider_id: str, model: str):
        """Run one step attempt with retries; returns the executor result or raises."""
        max_retries = int(step.get('max_retries') or 3)
        last_exc = None
        for attempt in range(max_retries):
            try:
                return await self.executor.execute_step(
                    step, workflow, self.principal, provider_id, model
                )
            except Exception as exc:
                last_exc = exc
                retry_count = attempt + 1
                await self.store.update_step(
                    step['id'], step.get('status') or 'running',
                    task_id=step.get('task_id'),
                    result={'error': str(exc), 'retry_count': retry_count},
                )
                if attempt >= max_retries - 1 or not self._is_retryable(exc):
                    break
                await asyncio.sleep(self._backoff(attempt))
        raise last_exc if last_exc else RuntimeError('step failed')

    # ------------------------------------------------------------ main DAG loop
    async def schedule(self, workflow_id: str, provider_id=None, model=None) -> dict:
        wf = await self._workflow(workflow_id)
        if not wf:
            raise KeyError('Workflow not found')

        # Tenancy: verify the caller is a member of the workflow's workspace
        # before touching credentials, messages, or events (Finding 4).
        workspace = wf['workspace_id']
        if self.workspace_id is not None and workspace != self.workspace_id:
            raise KeyError('Workflow not found')

        provider_id = provider_id or DEFAULT_PROVIDER

        # Re-load fresh steps so revision nodes added out-of-band are visible.
        steps = list(wf.get('steps', []))
        step_by_id, deps, dependents, indeg = self._build_graph(steps)

        sem = self._semaphore_for(workspace)

        results: list[dict] = []
        failed_steps: list[str] = []
        blocked_steps: list[str] = []

        # Initialize in-degree against already-completed steps (resume support).
        ready: deque[str] = deque()
        for s in steps:
            sid = s['id']
            if s.get('status') == 'completed':
                indeg[sid] = 0
                continue
            remaining = [d for d in deps[sid] if step_by_id[d].get('status') != 'completed']
            indeg[sid] = len(remaining)
            if s.get('status') == 'queued' and indeg[sid] == 0:
                ready.append(sid)

        running: dict[asyncio.Task, str] = {}

        async def _start(sid: str):
            step = step_by_id[sid]
            async with sem:
                if await self._cancelled(workflow_id):
                    return None
                return await self._run_one(step, wf, provider_id, model)

        try:
            while ready or running:
                if await self._cancelled(workflow_id):
                    break

                # Seed the concurrency window with ready work.
                while ready and len(running) < self._max_parallel(workspace):
                    sid = ready.popleft()
                    if step_by_id[sid].get('status') != 'queued':
                        continue
                    task = asyncio.create_task(_start(sid))
                    running[task] = sid

                if not running:
                    break

                done, _ = await asyncio.wait(
                    list(running), return_when=asyncio.FIRST_COMPLETED
                )
                for task in done:
                    sid = running.pop(task)
                    step = step_by_id[sid]
                    try:
                        result = await task
                    except Exception as exc:
                        # Step finally failed: mark failed + block dependents.
                        await self.store.update_step(
                            sid, 'failed', task_id=step.get('task_id'),
                            result={'error': str(exc), 'failed_at': datetime.now(timezone.utc).isoformat()},
                        )
                        await self.store.update_task(
                            step.get('task_id'), 'failed', {'error': str(exc)}
                        )
                        await self.store.event(
                            workspace, step['role_id'], 'agent.step.failed',
                            {'workflow_id': workflow_id, 'step_id': sid, 'role_id': step['role_id'],
                             'error': str(exc)},
                        )
                        failed_steps.append(sid)
                        newly_blocked = await self._block_dependents(
                            workspace, sid, dependents, step_by_id)
                        blocked_steps.extend(newly_blocked)
                        continue

                    # Step completed.
                    role_id = step['role_id']
                    results.append(result)
                    await self.store.event(
                        workspace, role_id, 'agent.step.completed',
                        {'workflow_id': workflow_id, 'step_id': sid, 'role_id': role_id},
                    )
                    # Decrement dependents' in-degree; newly ready enter the window.
                    for d in dependents.get(sid, []):
                        if step_by_id[d].get('status') != 'queued':
                            continue
                        indeg[d] -= 1
                        if indeg[d] == 0:
                            ready.append(d)

        finally:
            # Cancel any still-running tasks on cancellation / early exit so we
            # don't leak coroutines; their in-flight provider calls are bounded by
            # the per-step timeout in the executor.
            for task in running:
                task.cancel()

        # ------------------------------------------------------------------ termination
        final_wf = await self._workflow(workflow_id)
        statuses = {s['id']: s.get('status') for s in final_wf.get('steps', [])}
        total = len(statuses)
        completed_count = sum(1 for v in statuses.values() if v == 'completed')

        if await self._cancelled(workflow_id):
            await self.store.update_workflow(workflow_id, 'cancelled', {
                'completed_steps': completed_count, 'total_steps': total,
                'failed_steps': failed_steps, 'blocked_steps': blocked_steps,
            })
            final_status = 'cancelled'
            approval = None
        elif completed_count == total and total > 0:
            final_status = 'awaiting_client_approval'
            approval = None
            try:
                approval = {'id': new_id('approval'), 'workflow_id': workflow_id,
                            'action': 'client_approval.final_campaign_package',
                            'requested_by': 'agent_01'}
                await self.store.create_approval(approval)
                await self.store.event(workspace, 'agent_01', 'approval.requested', {
                    'workflow_id': workflow_id, 'approval_id': approval['id'],
                    'action': approval['action'],
                })
            except Exception:
                approval = None
            await self.store.update_workflow(workflow_id, final_status, {
                'completed_steps': completed_count, 'total_steps': total,
                'results': results, 'failed_steps': failed_steps, 'blocked_steps': blocked_steps,
            })
        else:
            final_status = 'needs_attention'
            approval = None
            await self.store.update_workflow(workflow_id, final_status, {
                'completed_steps': completed_count, 'total_steps': total,
                'failed_steps': failed_steps, 'blocked_steps': blocked_steps,
            })

        await self.store.event(workspace, 'agent_mesh', 'workflow.finished', {
            'workflow_id': workflow_id, 'status': final_status,
            'completed_steps': completed_count, 'total_steps': total,
        })

        return {
            'workflow_id': workflow_id,
            'status': final_status,
            'completed_steps': completed_count,
            'total_steps': total,
            'results': results,
            'blocked_steps': blocked_steps,
            'failed_steps': failed_steps,
            'approval': approval,
        }
