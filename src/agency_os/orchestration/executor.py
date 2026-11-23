from __future__ import annotations

import asyncio
import json
from datetime import datetime, timezone
from typing import Any

from ..models import new_id
from ..security import Principal, SecretVault, get_vault
from ..config import DEFAULT_PROVIDER, DEFAULT_MODEL
from ..providers.gateway import ProviderGateway

# Per-step hard timeout (ADR-0011 §a / ADR-0006 §4): 10 minutes.
STEP_TIMEOUT_SECONDS = 600


class StepExecutor:
    """Executes a single campaign step attempt.

    Responsibilities (per ADR-0011 executor contract):

      * resolve the workspace credential and decrypt the provider key
      * build the step payload (brief, client_context, upstream_handoffs)
      * create a `tasks` row and mark the step `running` (+ task_id)
      * call ``gateway.run``, parse the structured deliverable
      * mark the task and step `completed` with ``result_json``
      * fan out ``deliverable_handoff`` messages to direct downstream recipients

    A single attempt either completes (step marked ``completed``) or raises so the
    scheduler can apply the retry/backoff policy. The executor never silently swallows
    a failure.
    """

    def __init__(self, registry, store, gateway=None, principal: Optional[Principal] = None):
        self.registry = registry
        self.store = store
        self.gateway = gateway or ProviderGateway()
        self.principal = principal

    async def execute_step(self, step: dict, workflow: dict, principal: Optional[Principal], provider_id: str, model: str) -> dict:
        """Run one attempt of `step` within `workflow`.

        Returns a result dict on success. Raises on provider/transient failure so the
        scheduler can apply the retry/backoff policy (the step is left `running` and the
        scheduler decides when it is finally `failed`).
        """
        # Tenancy: verify the caller is a member of the step's workspace before
        # touching credentials or decrypting keys (Finding 1 / Finding 4).
        workspace = step.get('workspace_id') or workflow.get('workspace_id')
        if workspace is not None and principal is not None and principal.workspace_id != workspace:
            raise KeyError('Step not found')
        role_id = step['role_id']
        role = self.registry.get_agent(role_id)

        provider_id = provider_id or DEFAULT_PROVIDER
        credential = await self.store.get_provider(workspace, provider_id)
        if not credential:
            raise RuntimeError(f"Connect provider '{provider_id}' to workspace '{workspace}' first")
        vault = get_vault(self.store)
        api_key = vault.decrypt(credential['encrypted_key'])
        profile = await self.store.get_provider_profile(workspace, provider_id)
        kind = profile['provider_kind']
        chosen_model = model or credential.get('default_model') or DEFAULT_MODEL

        # Build upstream handoffs from already-completed dependency steps.
        completed = {
            s['role_id']: s['result']
            for s in workflow.get('steps', [])
            if s.get('status') == 'completed' and s.get('result')
        }
        upstream = {rid: completed.get(rid) for rid in step.get('depends_on', [])}

        payload = {
            'workflow_id': workflow['id'],
            'client_id': workflow['client_id'],
            'client_workspace': workflow.get('client_context', {}),
            'original_client_brief': workflow['brief'],
            'objective': step['objective'],
            'upstream_handoffs': upstream,
            'expected_deliverables': role.get('deliverables', []),
            'quality_criteria': role.get('quality_criteria', []),
            'guardrails': role.get('guardrails', []),
            'available_playbooks': self.registry.playbooks_for(role['id']),
            'instructions': (
                'Work as this department specialist. Do not invent market facts or sources. '
                'Label assumptions, unknowns and recommendations. Return a JSON object with '
                'deliverable, assumptions, evidence, risks, handoff_requirements and quality_checks. '
                'Evidence items must state source, date, confidence and methodology; if unavailable, say so. '
                'If channel playbooks are supplied, select the appropriate one and produce a draft only: '
                'publishing, DMs and external contact require approval.'
            ),
        }

        task_id = new_id('task')
        task = {
            'id': task_id,
            'workspace_id': workspace,
            'client_id': workflow['client_id'],
            'role_id': role_id,
            'objective': step['objective'],
            'context': payload,
        }
        await self.store.create_task(task)
        await self.store.update_step(step['id'], 'running', task_id=task_id)
        await self.store.send_message({
            'id': new_id('msg'),
            'workspace_id': workspace,
            'workflow_id': workflow['id'],
            'from_role': 'agent_01',
            'to_role': role_id,
            'message_type': 'assignment',
            'subject': step['objective'],
            'body': payload,
        })
        await self.store.event(workspace, 'agent_mesh', 'agent.handoff.sent', {
            'workflow_id': workflow['id'],
            'from': 'agent_01',
            'to': role_id,
            'task_id': task_id,
        })
        await self.store.update_task(task_id, 'running')

        try:
            response = await asyncio.wait_for(
                self.gateway.run(
                    kind,
                    api_key=api_key,
                    model=chosen_model,
                    system=role['system_prompt'],
                    user=json.dumps(payload, ensure_ascii=False),
                    base_url=credential.get('base_url'),
                    role_id=role_id,
                ),
                timeout=STEP_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            await self.store.update_task(task_id, 'failed', {'error': 'step timeout (10 min)'})
            raise
        except Exception as exc:
            await self.store.update_task(task_id, 'failed', {'error': str(exc)})
            raise

        output = {
            'text': response.text,
            'structured': self._structured_deliverable(response.text),
            'status': self._structured_deliverable(response.text)['status'],
            'provider': response.provider,
            'model': response.model,
            'usage': response.usage,
            'role_id': role_id,
            'role': role['role'],
        }
        await self.store.update_task(task_id, 'completed', output)
        await self.store.update_step(step['id'], 'completed', task_id=task_id, result=output)

        # Fan out deliverable handoffs to every direct downstream recipient.
        recipients = [s['role_id'] for s in workflow.get('steps', []) if role_id in s.get('depends_on', [])]
        for recipient in recipients:
            await self.store.send_message({
                'id': new_id('msg'),
                'workspace_id': workspace,
                'workflow_id': workflow['id'],
                'from_role': role_id,
                'to_role': recipient,
                'message_type': 'deliverable_handoff',
                'subject': f"Handoff: {role['role']}",
                'body': output,
            })
        await self.store.event(workspace, role_id, 'agent.deliverable.completed', {
            'workflow_id': workflow['id'],
            'task_id': task_id,
            'recipients': recipients,
        })

        return {
            'role_id': role_id,
            'role': role['role'],
            'task_id': task_id,
            'status': 'completed',
            'result': output,
        }

    @staticmethod
    def _structured_deliverable(text: str) -> dict[str, Any]:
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
        return {
            'status': 'ready_for_internal_review' if not missing else 'needs_internal_review',
            'data': data if isinstance(data, dict) else {},
            'issues': [] if not missing else [f'Missing required handoff fields: {", ".join(missing)}'],
        }
