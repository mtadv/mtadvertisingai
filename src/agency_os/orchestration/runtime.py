"""Backward-compatible thin wrapper over the DAG scheduler.

Phase 2 consolidates the executor/scheduler into
:mod:`agency_os.orchestration.executor` and
:mod:`agency_os.orchestration.scheduler`. ``runtime.execute`` remains as a thin
delegation so existing callers (``api.py``'s ``/tasks/{task_id}/run``) keep
working. It does not drive the DAG; use
:class:`~agency_os.orchestration.scheduler.DAGScheduler.schedule` for full DAG
campaign execution.
"""

from __future__ import annotations

import json
from typing import Optional

from ..config import DEFAULT_PROVIDER, DEFAULT_MODEL
from ..registry import Registry
from ..security import Principal, SecretVault, get_vault
from ..storage import Store
from ..providers.gateway import ProviderGateway


class AgentRuntime:
    def __init__(self, registry=None, store=None, gateway=None):
        self.registry = registry or Registry()
        self.store = store or Store()
        self.gateway = gateway or ProviderGateway()

    async def execute(
        self,
        task_id: str,
        principal: Principal,
        provider_id: Optional[str] = None,
        model: Optional[str] = None,
    ):
        """Execute a single pre-existing task row (unchanged Phase 1 behaviour).

        The caller's ``Principal`` is verified against the task's workspace before
        any credential is fetched or decrypted (Finding 1). Cross-workspace access
        raises ``KeyError`` (404 at the API layer — no existence oracle).
        """
        task = await self.store.get_task(task_id)
        if not task:
            raise KeyError('Task not found')

        # Tenancy: verify the caller is a member of the task's workspace before
        # touching credentials or decrypting keys (Finding 1).
        task_ws = task.get('workspace_id')
        if task_ws is not None and principal.workspace_id != task_ws:
            raise KeyError('Task not found')

        role = self.registry.get_agent(task['role_id'])
        provider_id = provider_id or DEFAULT_PROVIDER
        credential = await self.store.get_provider(task['workspace_id'], provider_id)
        if not credential:
            raise RuntimeError(f"No API key configured for provider '{provider_id}' in workspace '{task['workspace_id']}'")
        vault = get_vault(self.store)
        api_key = vault.decrypt(credential['encrypted_key'])
        provider_kind = (await self.store.get_provider_profile(task['workspace_id'], provider_id))['provider_kind']
        chosen_model = model or credential.get('default_model') or DEFAULT_MODEL
        user_payload = {
            'objective': task['objective'],
            'context': json.loads(task['context_json']),
            'role': role['role'],
            'department': role.get('department'),
            'required_deliverables': role.get('deliverables', []),
            'quality_criteria': role.get('quality_criteria', []),
            'guardrails': role.get('guardrails', []),
            'available_playbooks': self.registry.playbooks_for(role['id']),
        }
        await self.store.update_task(task_id, 'running')
        try:
            result = await self.gateway.run(
                provider_kind, api_key=api_key, model=chosen_model,
                system=role['system_prompt'], user=json.dumps(user_payload, ensure_ascii=False),
                base_url=credential.get('base_url'),
            )
            output = {'text': result.text, 'provider': result.provider, 'model': result.model, 'usage': result.usage, 'role_id': role['id']}
            await self.store.update_task(task_id, 'completed', output)
            await self.store.event(task['workspace_id'], 'agent_runtime', 'agent.task.completed', {
                'task_id': task_id, 'role_id': role['id'], 'provider': result.provider, 'model': result.model,
            })
            return output
        except Exception as e:
            await self.store.update_task(task_id, 'failed', {'error': str(e)})
            await self.store.event(task['workspace_id'], 'agent_runtime', 'agent.task.failed', {'task_id': task_id, 'error': str(e)})
            raise
