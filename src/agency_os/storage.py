from __future__ import annotations

import os
from pathlib import Path
from typing import Optional
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from .config import DB_PATH

class Store:
    def __init__(self, path: Optional[str] = None):
        self.path = path or DB_PATH
        # Determine if we use SQLite or PostgreSQL based on the connection string format
        if self.path.startswith("postgresql+asyncpg://"):
            self.engine = create_async_engine(self.path, echo=False)
        else:
            # Local SQLite path
            db_url = f"sqlite+aiosqlite:///{os.path.abspath(self.path)}"
            self.engine = create_async_engine(db_url, echo=False)

        self.async_session = async_sessionmaker(self.engine, expire_on_commit=False)

        # For initialization (which is typically sync/one-time), we use a sync engine
        sync_url = self.path.replace("postgresql+asyncpg://", "postgresql://") if "postgresql" in self.path else f"sqlite:///{os.path.abspath(self.path)}"
        self.sync_engine = create_engine(sync_url)
        self.init_db()

    def init_db(self):
        statements = [
            "CREATE TABLE IF NOT EXISTS provider_credentials (workspace_id TEXT, provider_id TEXT, encrypted_key TEXT, base_url TEXT, default_model TEXT, PRIMARY KEY(workspace_id,provider_id))",
            "CREATE TABLE IF NOT EXISTS provider_profiles (workspace_id TEXT, provider_id TEXT, provider_kind TEXT, capabilities_json TEXT, generation_config_json TEXT, PRIMARY KEY(workspace_id,provider_id))",
            "CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, workspace_id TEXT, client_id TEXT, role_id TEXT, objective TEXT, context_json TEXT, status TEXT, result_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS approvals (id TEXT PRIMARY KEY, task_id TEXT, workflow_id TEXT, action TEXT, status TEXT, requested_by TEXT, approved_by TEXT, note TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS audit_events (id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id TEXT, actor TEXT, event_type TEXT, payload_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS agent_messages (id TEXT PRIMARY KEY, workspace_id TEXT, workflow_id TEXT, from_role TEXT, to_role TEXT, message_type TEXT, subject TEXT, body_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS workflows (id TEXT PRIMARY KEY, workspace_id TEXT, client_id TEXT, name TEXT, status TEXT, brief TEXT, plan_json TEXT, client_context_json TEXT, result_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS workflow_steps (id TEXT PRIMARY KEY, workflow_id TEXT, role_id TEXT, objective TEXT, depends_on_json TEXT, status TEXT, task_id TEXT, result_json TEXT, sequence_no INTEGER)",
            "CREATE TABLE IF NOT EXISTS connections (id TEXT PRIMARY KEY, workspace_id TEXT, connector_id TEXT, display_name TEXT, status TEXT, config_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS artifacts (id TEXT PRIMARY KEY, workspace_id TEXT, client_id TEXT, workflow_id TEXT, task_id TEXT, kind TEXT, title TEXT, content_json TEXT, version INTEGER DEFAULT 1, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS clients (id TEXT PRIMARY KEY, workspace_id TEXT, name TEXT, brand_context_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS client_context_versions (id INTEGER PRIMARY KEY AUTOINCREMENT, client_id TEXT, workspace_id TEXT, version INTEGER, name TEXT, brand_context_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(client_id, workspace_id, version))",
            "CREATE TABLE IF NOT EXISTS media_jobs (id TEXT PRIMARY KEY, workspace_id TEXT, client_id TEXT, workflow_id TEXT, task_id TEXT, provider_id TEXT, modality TEXT, prompt TEXT, request_json TEXT, status TEXT, external_job_id TEXT, result_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)"
        ]
        with self.sync_engine.begin() as conn:
            for stmt in statements:
                conn.execute(text(stmt))

    async def event(self, workspace_id, actor, event_type, payload):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO audit_events(workspace_id,actor,event_type,payload_json) VALUES(:w,:a,:e,:p)"),
                {"w": workspace_id, "a": actor, "e": event_type, "p": json.dumps(payload, ensure_ascii=False)}
            )
            await session.commit()

    async def save_provider(self, workspace_id, provider_id, encrypted_key, base_url, default_model):
        async with self.async_session() as session:
            await session.execute(
                text("INSERT OR REPLACE INTO provider_credentials VALUES(:w,:p,:k,:b,:m)"),
                {"w": workspace_id, "p": provider_id, "k": encrypted_key, "b": base_url, "m": default_model}
            )
            await session.commit()

    async def get_provider(self, workspace_id, provider_id):
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM provider_credentials WHERE workspace_id=:w AND provider_id=:p"),
                {"w": workspace_id, "p": provider_id}
            )
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def save_provider_profile(self, workspace_id, provider_id, provider_kind, capabilities, generation_config):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("INSERT OR REPLACE INTO provider_profiles VALUES(:w,:p,:k,:c,:g)"),
                {"w": workspace_id, "p": provider_id, "k": provider_kind, "c": json.dumps(capabilities), "g": json.dumps(generation_config)}
            )
            await session.commit()

    async def get_provider_profile(self, workspace_id, provider_id):
        import json
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM provider_profiles WHERE workspace_id=:w AND provider_id=:p"),
                {"w": workspace_id, "p": provider_id}
            )
            row = result.fetchone()
            if not row:
                return {'provider_kind': 'openai_compatible', 'capabilities': ['text'], 'generation_config': {}}
            res = dict(row._mapping)
            res['capabilities'] = json.loads(res.pop('capabilities_json'))
            res['generation_config'] = json.loads(res.pop('generation_config_json'))
            return res

    async def list_provider_profiles(self, workspace_id):
        import json
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT c.workspace_id, c.provider_id, c.base_url, c.default_model, p.provider_kind, p.capabilities_json, p.generation_config_json "
                     "FROM provider_credentials c LEFT JOIN provider_profiles p ON c.workspace_id=p.workspace_id AND c.provider_id=p.provider_id "
                     "WHERE c.workspace_id=:w ORDER BY c.provider_id"),
                {"w": workspace_id}
            )
            rows = result.fetchall()
            output = []
            for row in rows:
                item = dict(row._mapping)
                item['provider_kind'] = item['provider_kind'] or 'openai_compatible'
                item['capabilities'] = json.loads(item.pop('capabilities_json')) if item['capabilities_json'] else ['text']
                item.pop('generation_config_json', None)
                output.append(item)
            return output

    async def create_task(self, task):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO tasks(id,workspace_id,client_id,role_id,objective,context_json,status) VALUES(:id,:w,:c,:r,:o,:ctx,:s)"),
                {"id": task['id'], "w": task['workspace_id'], "c": task['client_id'], "r": task['role_id'], "o": task['objective'], "ctx": json.dumps(task['context'], ensure_ascii=False), "s": 'queued'}
            )
            await session.commit()

    async def get_task(self, task_id):
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM tasks WHERE id=:id"), {"id": task_id})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def update_task(self, task_id, status, result=None):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("UPDATE tasks SET status=:s, result_json=:r WHERE id=:id"),
                {"s": status, "r": json.dumps(result, ensure_ascii=False) if result is not None else None, "id": task_id}
            )
            await session.commit()

    async def create_approval(self, approval):
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO approvals(id,task_id,workflow_id,action,status,requested_by) VALUES(:id,:t,:w,:a,:s,:r)"),
                {"id": approval['id'], "t": approval.get('task_id'), "w": approval.get('workflow_id'), "a": approval['action'], "s": 'pending', "r": approval['requested_by']}
            )
            await session.commit()

    async def get_approval(self, approval_id):
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM approvals WHERE id=:id"), {"id": approval_id})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def pending_workflow_approval(self, workflow_id):
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM approvals WHERE workflow_id=:w AND status='pending' ORDER BY created_at DESC LIMIT 1"),
                {"w": workflow_id}
            )
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def decide_approval(self, approval_id, approved_by, status, note):
        async with self.async_session() as session:
            res = await session.execute(
                text("UPDATE approvals SET approved_by=:a, status=:s, note=:n WHERE id=:id AND status='pending'"),
                {"a": approved_by, "s": status, "n": note, "id": approval_id}
            )
            if res.rowcount != 1:
                return None
            result = await session.execute(text("SELECT * FROM approvals WHERE id=:id"), {"id": approval_id})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def create_workflow(self, workflow):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO workflows(id,workspace_id,client_id,name,status,brief,plan_json,client_context_json) VALUES(:id,:w,:c,:n,:s,:b,:p,:ctx)"),
                {"id": workflow['id'], "w": workflow['workspace_id'], "c": workflow['client_id'], "n": workflow['name'], "s": 'queued', "b": workflow['brief'], "p": json.dumps(workflow['plan'], ensure_ascii=False), "ctx": json.dumps(workflow.get('client_context', {}), ensure_ascii=False)}
            )
            for i, step in enumerate(workflow['plan']):
                await session.execute(
                    text("INSERT INTO workflow_steps(id,workflow_id,role_id,objective,depends_on_json,status,sequence_no) VALUES(:id,:w,:r,:o,:d,:s,:n)"),
                    {"id": step['id'], "w": workflow['id'], "r": step['role_id'], "o": step['objective'], "d": json.dumps(step.get('depends_on', [])), "s": 'queued', "n": i}
                )
            await session.commit()

    async def get_workflow(self, workflow_id):
        import json
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM workflows WHERE id=:id"), {"id": workflow_id})
            row = result.fetchone()
            if not row: return None
            w = dict(row._mapping)
            w['plan'] = json.loads(w.pop('plan_json'))
            w['client_context'] = json.loads(w.pop('client_context_json')) if w.get('client_context_json') else {}
            w['result'] = json.loads(w.pop('result_json')) if w.get('result_json') else None

            steps_res = await session.execute(text("SELECT * FROM workflow_steps WHERE workflow_id=:id ORDER BY sequence_no"), {"id": workflow_id})
            steps = []
            for s_row in steps_res.fetchall():
                s = dict(s_row._mapping)
                s['depends_on'] = json.loads(s.pop('depends_on_json'))
                s['result'] = json.loads(s.pop('result_json')) if s.get('result_json') else None
                steps.append(s)
            w['steps'] = steps
            return w

    async def update_step(self, step_id, status, task_id=None, result=None):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("UPDATE workflow_steps SET status=:s, task_id=COALESCE(:t, task_id), result_json=:r WHERE id=:id"),
                {"s": status, "t": task_id, "r": json.dumps(result, ensure_ascii=False) if result is not None else None, "id": step_id}
            )
            await session.commit()

    async def update_workflow(self, workflow_id, status, result=None):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("UPDATE workflows SET status=:s, result_json=:r WHERE id=:id"),
                {"s": status, "r": json.dumps(result, ensure_ascii=False) if result is not None else None, "id": workflow_id}
            )
            await session.commit()

    async def send_message(self, message):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO agent_messages(id,workspace_id,workflow_id,from_role,to_role,message_type,subject,body_json) VALUES(:id,:w,:wf,:f,:t,:m,:s,:b)"),
                {"id": message['id'], "w": message['workspace_id'], "wf": message.get('workflow_id'), "f": message['from_role'], "t": message['to_role'], "m": message.get('message_type', 'handoff'), "s": message['subject'], "b": json.dumps(message['body'], ensure_ascii=False)}
            )
            await session.commit()

    async def list_messages(self, workspace_id, workflow_id=None):
        import json
        async with self.async_session() as session:
            if workflow_id:
                result = await session.execute(text("SELECT * FROM agent_messages WHERE workspace_id=:w AND workflow_id=:wf ORDER BY created_at"), {"w": workspace_id, "wf": workflow_id})
            else:
                result = await session.execute(text("SELECT * FROM agent_messages WHERE workspace_id=:w ORDER BY created_at DESC LIMIT 200"), {"w": workspace_id})

            rows = result.fetchall()
            out = []
            for row in rows:
                d = dict(row._mapping)
                d['body'] = json.loads(d.pop('body_json'))
                out.append(d)
            return out

    async def save_connection(self, item):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("INSERT OR REPLACE INTO connections(id,workspace_id,connector_id,display_name,status,config_json) VALUES(:id,:w,:c,:d,:s,:cfg)"),
                {"id": item['id'], "w": item['workspace_id'], "c": item['connector_id'], "d": item['display_name'], "s": item.get('status', 'configured'), "cfg": json.dumps(item.get('config', {}), ensure_ascii=False)}
            )
            await session.commit()

    async def list_connections(self, workspace_id):
        import json
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM connections WHERE workspace_id=:w"), {"w": workspace_id})
            rows = result.fetchall()
            return [{**dict(row._mapping), 'config': json.loads(row._mapping['config_json'])} for row in rows]

    async def save_artifact(self, item):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO artifacts(id,workspace_id,client_id,workflow_id,task_id,kind,title,content_json,version) VALUES(:id,:w,:c,:wf,:t,:k,:ti,:cnt,:v)"),
                {"id": item['id'], "w": item['workspace_id'], "c": item.get('client_id'), "wf": item.get('workflow_id'), "t": item.get('task_id'), "k": item['kind'], "ti": item['title'], "cnt": json.dumps(item['content'], ensure_ascii=False), "v": item.get('version', 1)}
            )
            await session.commit()

    async def list_artifacts(self, workspace_id, workflow_id=None):
        import json
        async with self.async_session() as session:
            query = "SELECT * FROM artifacts WHERE workspace_id=:w"
            params = {"w": workspace_id}
            if workflow_id:
                query += " AND workflow_id=:wf"
                params["wf"] = workflow_id
            query += " ORDER BY created_at DESC"

            result = await session.execute(text(query), params)
            rows = result.fetchall()
            return [{**dict(row._mapping), 'content': json.loads(row._mapping['content_json'])} for row in rows]

    async def create_media_job(self, job):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO media_jobs(id,workspace_id,client_id,workflow_id,task_id,provider_id,modality,prompt,request_json,status,external_job_id,result_json) VALUES(:id,:w,:c,:wf,:t,:p,:m,:pr,:r,:s,:e,:res)"),
                {"id": job['id'], "w": job['workspace_id'], "c": job['client_id'], "wf": job.get('workflow_id'), "t": job.get('task_id'), "p": job['provider_id'], "m": job['modality'], "pr": job['prompt'], "r": json.dumps(job.get('request', {})), "s": job['status'], "e": job.get('external_job_id'), "res": json.dumps(job.get('result')) if job.get('result') is not None else None}
            )
            await session.commit()

    async def update_media_job(self, job_id, status, result=None, external_job_id=None):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("UPDATE media_jobs SET status=:s, result_json=COALESCE(:r, result_json), external_job_id=COALESCE(:e, external_job_id), updated_at=CURRENT_TIMESTAMP WHERE id=:id"),
                {"s": status, "r": json.dumps(result) if result is not None else None, "e": external_job_id, "id": job_id}
            )
            await session.commit()

    async def list_media_jobs(self, workspace_id, workflow_id=None):
        import json
        async with self.async_session() as session:
            query = "SELECT * FROM media_jobs WHERE workspace_id=:w"
            params = {"w": workspace_id}
            if workflow_id:
                query += " AND workflow_id=:wf"
                params["wf"] = workflow_id
            query += " ORDER BY created_at DESC"

            result = await session.execute(text(query), params)
            rows = result.fetchall()
            return [{**dict(row._mapping), 'request': json.loads(row._mapping['request_json']), 'result': json.loads(row._mapping['result_json']) if row._mapping['result_json'] else None} for row in rows]

    async def list_events(self, workspace_id, workflow_id=None, limit=200):
        import json
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM audit_events WHERE workspace_id=:w ORDER BY id DESC LIMIT :l"),
                {"w": workspace_id, "l": limit}
            )
            rows = result.fetchall()
            events = []
            for row in rows:
                item = dict(row._mapping)
                item['payload'] = json.loads(item.pop('payload_json'))
                if not workflow_id or item['payload'].get('workflow_id') == workflow_id:
                    events.append(item)
            return events

    async def list_workflows(self, workspace_id, limit=50):
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT id, client_id, name, status, created_at FROM workflows WHERE workspace_id=:w ORDER BY created_at DESC LIMIT :l"),
                {"w": workspace_id, "l": limit}
            )
            rows = result.fetchall()
            return [dict(row._mapping) for row in rows]

    async def save_client(self, client):
        import json
        async with self.async_session() as session:
            res = await session.execute(
                text("SELECT * FROM clients WHERE id=:id AND workspace_id=:w"),
                {"id": client['id'], "w": client['workspace_id']}
            )
            existing = res.fetchone()
            if existing:
                existing_dict = dict(existing._mapping)
                name = client.get('name') or existing_dict['name']
                context = client.get('brand_context') if client.get('brand_context') is not None else json.loads(existing_dict['brand_context_json'])
                if name == existing_dict['name'] and context == json.loads(existing_dict['brand_context_json']):
                    return await self.get_client(client['workspace_id'], client['id'])
                await session.execute(
                    text("UPDATE clients SET name=:n, brand_context_json=:ctx WHERE id=:id AND workspace_id=:w"),
                    {"n": name, "ctx": json.dumps(context, ensure_ascii=False), "id": client['id'], "w": client['workspace_id']}
                )
            else:
                name = client['name']
                context = client.get('brand_context', {})
                await session.execute(
                    text("INSERT INTO clients(id,workspace_id,name,brand_context_json) VALUES(:id,:w,:n,:ctx)"),
                    {"id": client['id'], "w": client['workspace_id'], "n": name, "ctx": json.dumps(context, ensure_ascii=False)}
                )

            res_v = await session.execute(
                text("SELECT COALESCE(MAX(version),0)+1 AS next_version FROM client_context_versions WHERE client_id=:cid AND workspace_id=:w"),
                {"cid": client['id'], "w": client['workspace_id']}
            )
            version = res_v.scalar()
            await session.execute(
                text("INSERT INTO client_context_versions(client_id,workspace_id,version,name,brand_context_json) VALUES(:cid,:w,:v,:n,:ctx)"),
                {"cid": client['id'], "w": client['workspace_id'], "v": version, "n": name, "ctx": json.dumps(context, ensure_ascii=False)}
            )
            await session.commit()
        return await self.get_client(client['workspace_id'], client['id'])

    async def get_client(self, workspace_id, client_id):
        import json
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM clients WHERE id=:cid AND workspace_id=:w"),
                {"cid": client_id, "w": workspace_id}
            )
            row = result.fetchone()
            if not row: return None
            res = dict(row._mapping)
            res['brand_context'] = json.loads(res.pop('brand_context_json'))

            res_v = await session.execute(
                text("SELECT COALESCE(MAX(version),0) AS version FROM client_context_versions WHERE client_id=:cid AND workspace_id=:w"),
                {"cid": client_id, "w": workspace_id}
            )
            res['version'] = res_v.scalar()
            return res

    async def list_clients(self, workspace_id):
        import json
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM clients WHERE workspace_id=:w ORDER BY name"),
                {"w": workspace_id}
            )
            rows = result.fetchall()
            res = []
            for row in rows:
                item = dict(row._mapping)
                item['brand_context'] = json.loads(item.pop('brand_context_json'))
                res.append(item)
            return res

    async def list_client_versions(self, workspace_id, client_id):
        import json
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM client_context_versions WHERE workspace_id=:w AND client_id=:cid ORDER BY version DESC"),
                {"w": workspace_id, "cid": client_id}
            )
            rows = result.fetchall()
            return [{**dict(row._mapping), 'brand_context': json.loads(row._mapping['brand_context_json'])} for row in rows]
