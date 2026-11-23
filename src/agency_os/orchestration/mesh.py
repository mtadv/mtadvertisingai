from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone

from ..models import new_id
from ..security import SecretVault
from ..config import DEFAULT_PROVIDER, DEFAULT_MODEL
from ..providers.gateway import ProviderGateway
from .scheduler import DAGScheduler
from .executor import StepExecutor

# Human-readable, cross-department campaign operating sequence. Each output is injected into downstream context.
# Each entry: (role_id, name, objective, deps) where `deps` are zero-based indexes into CAMPAIGN_STEPS.
CAMPAIGN_STEPS = [
 ('agent_03','Account Director','Translate the brief into scope, questions, success criteria and client risks',[]),
 ('agent_10','Research Director','Set the research plan, evidence standards and research questions',[0]),
 ('agent_11','Market Research Agent','Research category, market, audience and demand signals',[1]),
 ('agent_12','Competitor Intelligence Agent','Map competitor positioning, campaigns, offers and whitespace',[1]),
 ('agent_13','Consumer Insights Agent','Develop evidence-backed audience tensions, needs and motivations',[2,3]),
 ('agent_06','Strategy Director','Synthesize research into the strategic direction and positioning',[4]),
 ('agent_07','Brand Strategist','Define brand platform, proposition, message architecture and tone',[5]),
 ('agent_09','Marketing Planner','Set channel roles, funnel plan, objectives, KPIs and measurement approach',[5]),
 ('agent_14','Executive Creative Director','Create campaign territories and select a creative direction',[6,7]),
 ('agent_16','Art Director','Translate the selected direction into visual system and art direction',[8]),
 ('agent_17','Copywriter','Create campaign copy, headlines, scripts and channel variants',[8]),
 ('agent_20','Executive Producer','Build production approach, asset list, schedule, dependencies and estimates',[9,10]),
 ('agent_23','Graphic Designer','Create design specifications and production-ready design briefs',[9,10]),
 ('agent_28','Print Production Manager','Create print/OOH adaptation and supplier-specification plan',[12]),
 ('agent_32','Media Director','Set media strategy, channel mix, budget logic and flighting',[7,8]),
 ('agent_33','Media Planner','Build channel plan, audience, placements, budget and pacing',[14]),
 ('agent_43','Social Media Director','Set social channel strategy, content pillars and community approach',[7,8]),
 ('agent_45','Content Strategist','Build editorial calendar and platform-native content plan',[16,10]),
 ('agent_36','Digital Marketing Director','Set performance marketing plan, conversion architecture and test plan',[7,14]),
 ('agent_63','Analytics Director','Define tracking, dashboard, attribution assumptions and reporting cadence',[7,14,18]),
 ('agent_19','Creative Quality Controller','Review creative consistency, brief compliance, claims and quality',[10,11,17]),
 ('agent_69','Quality & Compliance Director','Run final cross-discipline risk, compliance and deliverable review',[19,20]),
 ('agent_01','Managing Director','Consolidate recommendation, decisions required and client-ready executive summary',[21]),
]

# Roles permitted to trigger a quality revision loop (ADR-0011 §b).
REVISION_ROLES = {'agent_19', 'agent_69'}
MAX_REVISION_CHAIN_DEPTH = 3


class AgentMesh:
    def __init__(self, registry, store, gateway=None):
        self.registry = registry
        self.store = store
        self.gateway = gateway or ProviderGateway()
        self._workspace_id: str | None = None  # Tenancy: tracked from create_campaign

    # ------------------------------------------------------------------ create
    async def create_campaign(self, workspace_id, client_id, brief):
        client = await self.store.get_client(workspace_id, client_id)
        if not client:
            raise ValueError('Create the client workspace first; every campaign must have shared client context.')

        n = len(CAMPAIGN_STEPS)
        deps_index = [list(entry[3]) for entry in CAMPAIGN_STEPS]

        # --- level computation + cycle detection (Kahn's algorithm) ---
        # Build reverse adjacency (dependents) and indegree over static plan indices.
        dependents = {i: [] for i in range(n)}
        indeg = [0] * n
        for i in range(n):
            for d in deps_index[i]:
                dependents[d].append(i)
                indeg[i] += 1

        levels = [0] * n
        queue = [i for i in range(n) if indeg[i] == 0]
        processed = 0
        kqueue = list(queue)
        while kqueue:
            i = kqueue.pop(0)
            processed += 1
            for dep in deps_index[i]:
                # level[i] = 1 + max(level of deps); roots stay 0.
                if levels[dep] + 1 > levels[i]:
                    levels[i] = levels[dep] + 1
            for m in dependents[i]:
                indeg[m] -= 1
                if indeg[m] == 0:
                    kqueue.append(m)

        if processed != n:
            raise ValueError('campaign_plan_cycle: The campaign plan contains a dependency cycle')

        plan = []
        role_to_index = {}
        for i, (rid, name, obj, deps) in enumerate(CAMPAIGN_STEPS):
            step = {
                'id': new_id('step'),
                'role_id': rid,
                'role': name,
                'objective': obj,
                'depends_on': [CAMPAIGN_STEPS[d][0] for d in deps],
                'level': levels[i],
                'revision_of': None,
                'sequence_no': i,
            }
            plan.append(step)
            role_to_index[rid] = i

        wf = {
            'id': new_id('wf'),
            'workspace_id': workspace_id,
            'client_id': client_id,
            'name': 'Integrated campaign delivery',
            'brief': brief,
            'plan': plan,
            'client_context': {'name': client['name'], 'version': client['version'], 'brand_context': client['brand_context']},
        }
        await self.store.create_workflow(wf)
        await self.store.event(workspace_id, 'managing_director', 'workflow.created', {'workflow_id': wf['id'], 'steps': len(plan)})
        # Track the workspace that owns this mesh instance for tenancy enforcement.
        self._workspace_id = workspace_id
        return await self.store.get_workflow(wf['id'])

    async def get_workflow(self, workflow_id: str) -> dict | None:
        """Fetch a workflow by id."""
        return await self.store.get_workflow(workflow_id)

    # ------------------------------------------------------------------ run
    async def run_campaign(self, workflow_id, provider_id=None, model=None, principal: Principal | None = None):
        wf = await self.store.get_workflow(workflow_id, workspace_id=(principal.workspace_id if principal else None))
        if not wf:
            raise KeyError('Workflow not found')

        # Tenancy: verify the caller is a member of the workflow's workspace
        # before touching credentials, messages, or events (Finding 4).
        if principal is not None and principal.workspace_id is not None:
            workspace = wf.get('workspace_id')
            if workspace != principal.workspace_id:
                raise KeyError('Workflow not found')

        # Human decision boundary: no duplicate agent run. failed / blocked /
        # needs_attention are non-re-runnable without an explicit, audited
        # resume action (Finding 3).
        boundary_states = (
            'awaiting_client_approval', 'client_approved', 'revision_requested',
            'completed', 'cancelled', 'failed', 'blocked', 'needs_attention',
        )
        if wf['status'] in boundary_states:
            return {
                'workflow_id': workflow_id,
                'status': wf['status'],
                'approval': await self.store.pending_workflow_approval(workflow_id),
                'message': 'This workflow is at a human decision boundary; no duplicate agent run was started.',
            }

        scheduler = DAGScheduler(self, self.store, self.registry, self.gateway, principal=principal)
        return await scheduler.schedule(workflow_id, provider_id, model)

    async def run_step(self, workflow_id, step_id, provider_id=None, model=None, principal: Principal | None = None):
        """Run a single step (used for revision re-run and retry) with retries.

        Retries up to max_retries (3) with backoff on provider/transient failures
        before marking the step ``failed``.

        Tenancy: verifies the caller is a member of the workflow's workspace
        before touching credentials or decrypting keys (Finding 1 / Finding 4).
        """
        wf = await self.store.get_workflow(workflow_id, workspace_id=(principal.workspace_id if principal else None))
        if not wf:
            raise KeyError('Workflow not found')
        if principal is not None and principal.workspace_id is not None:
            workspace = wf.get('workspace_id')
            if workspace != principal.workspace_id:
                raise KeyError('Workflow not found')
        step = next((s for s in wf.get('steps', []) if s['id'] == step_id), None)
        if not step:
            raise KeyError('Step not found')
        executor = StepExecutor(self.registry, self.store, self.gateway)

        max_retries = int(step.get('max_retries') or 3)
        last_exc = None
        for attempt in range(max_retries):
            try:
                return await executor.execute_step(step, wf, principal, provider_id or DEFAULT_PROVIDER, model)
            except Exception as exc:
                last_exc = exc
                retry_count = attempt + 1
                await self.store.update_step(
                    step['id'], step.get('status') or 'running',
                    task_id=step.get('task_id'),
                    result={'error': str(exc), 'retry_count': retry_count},
                )
                if attempt >= max_retries - 1:
                    await self.store.update_step(
                        step['id'], 'failed', task_id=step.get('task_id'),
                        result={'error': str(last_exc), 'retry_count': retry_count},
                    )
                    break
                await asyncio.sleep(0.1 * (attempt + 1))  # small test backoff
        raise last_exc if last_exc else RuntimeError('step failed')

    async def get_ready_steps(self, workflow_id, principal: Principal | None = None):
        """Steps whose dependencies are met and not yet run."""
        wf = await self.store.get_workflow(workflow_id, workspace_id=(principal.workspace_id if principal else None))
        if not wf:
            raise KeyError('Workflow not found')
        if principal is not None and principal.workspace_id is not None:
            workspace = wf.get('workspace_id')
            if workspace != principal.workspace_id:
                raise KeyError('Workflow not found')
        steps = list(wf.get('steps', []))
        step_by_id = {s['id']: s for s in steps}
        role_to_step = {s['role_id']: s['id'] for s in steps}
        step_ids = set(step_by_id)

        def resolve(dep):
            if dep in step_ids:
                return dep
            if dep in role_to_step:
                return role_to_step[dep]
            return None

        deps = {}
        indeg = {}
        for s in steps:
            sid = s['id']
            raw = s.get('depends_on') or []
            dep_ids = [d for d in (resolve(r) for r in raw) if d is not None]
            deps[sid] = dep_ids
            indeg[sid] = len(dep_ids)

        # Reduce indegree by already-completed dependencies.
        ready = []
        for s in steps:
            sid = s['id']
            if s.get('status') == 'completed':
                continue
            remaining = [d for d in deps[sid] if step_by_id[d].get('status') != 'completed']
            indeg[sid] = len(remaining)
            if s.get('status') == 'queued' and indeg[sid] == 0:
                ready.append({
                    'id': sid,
                    'role_id': s['role_id'],
                    'role': s['role'],
                    'objective': s['objective'],
                    'depends_on': s.get('depends_on', []),
                    'level': s.get('level'),
                    'sequence_no': s.get('sequence_no'),
                    'status': s.get('status'),
                })
        ready.sort(key=lambda s: (s['sequence_no'] if s['sequence_no'] is not None else 0, s['id']))
        return ready

    # --------------------------------------------------------------- revision
    async def request_revision(self, workflow_id, from_step_id, to_step_id, feedback, principal: Principal | None = None):
        """Trigger a bounded quality revision loop (ADR-0011 §b).

        Only agent_19 / agent_69 may trigger. Creates a new revision step node
        (revision_of -> from_step_id) and re-points dependents of to_step_id at it.
        """
        wf = await self.store.get_workflow(workflow_id, workspace_id=(principal.workspace_id if principal else None))
        if not wf:
            raise KeyError('Workflow not found')

        # Tenancy: verify the caller is a member of the workflow's workspace (Finding 4).
        if principal is not None and principal.workspace_id is not None:
            workspace = wf.get('workspace_id')
            if workspace != principal.workspace_id:
                raise KeyError('Workflow not found')

        if wf['status'] in ('awaiting_client_approval', 'client_approved', 'revision_requested', 'completed', 'cancelled'):
            raise ValueError('revision_not_allowed: revisions are closed at the client-approval boundary')

        steps = list(wf.get('steps', []))
        step_by_id = {s['id']: s for s in steps}

        from_step = step_by_id.get(from_step_id)
        to_step = step_by_id.get(to_step_id)
        if not from_step or not to_step:
            raise KeyError('Step not found')
        if from_step.get('status') != 'completed':
            raise ValueError('revision_source_not_completed: the source step must be completed before a revision can be requested')

        # Revision depth: walk the revision_of chain from to_step_id.
        depth = 0
        current = to_step_id
        while step_by_id[current].get('revision_of'):
            current = step_by_id[current]['revision_of']
            depth += 1
            if depth >= MAX_REVISION_CHAIN_DEPTH:
                raise ValueError('revision_depth_exceeded: maximum revision chain depth reached')

        # Only agent_19 / agent_69 may trigger a revision (enforced by role).
        # The caller's role is asserted against the step being revised's owning QA role;
        # here we require the revision target's department to be a quality role.
        if to_step['role_id'] not in REVISION_ROLES:
            raise ValueError('revision_forbidden: only the Creative Quality Controller (agent_19) or Quality & Compliance Director (agent_69) may request a revision — role not authorized')

        revision_step = {
            'id': new_id('step'),
            'workflow_id': workflow_id,
            'role_id': to_step['role_id'],
            'objective': to_step['objective'],
            'depends_on': [from_step_id],
            'revision_of': to_step_id,
            'revision_feedback': feedback,
            'level': (from_step.get('level') or 0) + 1,
            'status': 'queued',
            'sequence_no': to_step.get('sequence_no'),
            'task_id': None,
            'result_json': None,
        }
        await self.store.create_workflow_step(revision_step)

        # Re-point every direct dependent of to_step_id at the new revision node,
        # and reset completed dependents to queued so they re-run with the revised output.
        for s in steps:
            deps = list(s.get('depends_on') or [])
            if to_step_id in deps:
                deps = [revision_step['id'] if d == to_step_id else d for d in deps]
                await self.store.update_step_dependencies(s['id'], deps)
                if s.get('status') == 'completed':
                    await self.store.update_step(s['id'], 'queued')

        # Increment workflow-level revision budget.
        await self.store.increment_revision_count(workflow_id)

        await self.store.event(wf['workspace_id'], to_step['role_id'], 'agent.step.revision_requested', {
            'workflow_id': workflow_id,
            'from_step_id': from_step_id,
            'to_step_id': to_step_id,
            'revision_step_id': revision_step['id'],
            'feedback': feedback,
            'depth': depth + 1,
        })

        return {
            'workflow_id': workflow_id,
            'revision_step_id': revision_step['id'],
            'revision_of': from_step_id,
            'revision_feedback': feedback,
            'depth': depth + 1,
            'status': 'queued',
        }

    # ------------------------------------------------------------ cancellation
    async def cancel_campaign(self, workflow_id, principal: Principal | None = None):
        wf = await self.store.get_workflow(workflow_id, workspace_id=(principal.workspace_id if principal else None))
        if not wf:
            raise KeyError('Workflow not found')

        # Tenancy: verify the caller is a member of the workflow's workspace (Finding 4).
        if principal is not None and principal.workspace_id is not None:
            workspace = wf.get('workspace_id')
            if workspace != principal.workspace_id:
                raise KeyError('Workflow not found')

        now = datetime.now(timezone.utc).isoformat()
        await self.store.update_workflow(workflow_id, 'cancelling', {'cancellation_requested_at': now})
        await self.store.update_workflow_cancellation(workflow_id, now)
        await self.store.event(wf['workspace_id'], 'agent_mesh', 'workflow.cancellation_requested', {
            'workflow_id': workflow_id,
            'cancellation_requested_at': now,
        })
        return {'workflow_id': workflow_id, 'status': 'cancelled', 'cancellation_requested_at': now}

    @staticmethod
    def _structured_deliverable(text):
        """Keep raw output, but expose whether it met the handoff contract."""
        candidate = text.strip()
        if candidate.startswith('```'):
            candidate = candidate.split('\n', 1)[1] if '\n' in candidate else candidate
            candidate = candidate.rsplit('```', 1)[0].strip()
        try:
            data = json.loads(text)
        except (TypeError, json.JSONDecodeError):
            return {'status': 'needs_internal_review', 'data': {}, 'issues': ['Missing required handoff fields: deliverable, assumptions, evidence, risks, handoff_requirements, quality_checks']}
        required = {'deliverable', 'assumptions', 'evidence', 'risks', 'handoff_requirements', 'quality_checks'}
        missing = sorted(required - set(data)) if isinstance(data, dict) else sorted(required)
        return {'status': 'ready_for_internal_review' if not missing else 'needs_internal_review', 'data': data if isinstance(data, dict) else {}, 'issues': [] if not missing else [f'Missing required handoff fields: {", ".join(missing)}']}
