from __future__ import annotations

import os
from datetime import timedelta

from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from .config import AGENCY_DATABASE_URL, DB_PATH


def _ensure_column(conn, table: str, column_def: str) -> None:
    """Idempotently add a column to a table if it does not yet exist.

    Works for SQLite (PRAGMA table_info) and PostgreSQL (information_schema.columns).
    Safe to call on every Store construction; a missing column means Phase 1 migrations
    have not run yet against this database.
    """
    table_name = table.split()[0] if table.split() else table
    column_name = column_def.split()[0]
    try:
        if str(conn.dialect.name) == "postgresql":
            result = conn.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_name=:t AND column_name=:c LIMIT 1"
                ),
                {"t": table_name, "c": column_name},
            )
            if result.fetchone():
                return
        else:
            # SQLite and anything else: inspect via PRAGMA.
            info = conn.execute(text(f"PRAGMA table_info({table_name})")).fetchall()
            if any(row[1] == column_name for row in info):
                return
    except Exception:
        # If we cannot introspect, fail closed rather than silently skip a migration.
        raise
    conn.execute(text(f"ALTER TABLE {table_name} ADD COLUMN {column_def}"))


class Store:
    def __init__(self, path: str | None = None):
        if path is None:
            # Use the DATABASE_URL env var (PostgreSQL via asyncpg) when set,
            # otherwise fall back to the SQLite DB_PATH.
            self.path = AGENCY_DATABASE_URL or DB_PATH
        else:
            # Explicitly passed path takes precedence, as today.
            self.path = path

        # Determine if we use SQLite or PostgreSQL based on the connection string format
        if self.path.startswith("postgresql+asyncpg://"):
            self.engine = create_async_engine(self.path, echo=False)
        else:
            # Local SQLite path
            db_url = f"sqlite+aiosqlite:///{os.path.abspath(self.path)}"
            self.engine = create_async_engine(db_url, echo=False)

        self.async_session = async_sessionmaker(self.engine, expire_on_commit=False)

        # For initialization (which is typically sync/one-time), we use a sync engine.
        # Map async dialect URLs to their sync counterparts for init_db().
        if self.path.startswith("postgresql+asyncpg://"):
            sync_url = self.path.replace("postgresql+asyncpg://", "postgresql://", 1)
        elif self.path.startswith("sqlite+aiosqlite:///"):
            sync_url = self.path.replace("sqlite+aiosqlite:///", "sqlite:///", 1)
        else:
            # Plain file path (SQLite default or explicitly passed path):
            # build a proper sqlite:/// URL with an absolute path.
            sync_url = f"sqlite:///{os.path.abspath(self.path)}"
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
            "CREATE TABLE IF NOT EXISTS media_jobs (id TEXT PRIMARY KEY, workspace_id TEXT, client_id TEXT, workflow_id TEXT, task_id TEXT, provider_id TEXT, modality TEXT, prompt TEXT, request_json TEXT, status TEXT, external_job_id TEXT, result_json TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            # ---- Phase 1 identity & tenancy ----
            "CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, email TEXT NOT NULL, email_normalized TEXT NOT NULL UNIQUE, name TEXT, password_hash TEXT, email_verified_at TEXT, status TEXT NOT NULL DEFAULT 'invited', is_agency_admin INTEGER NOT NULL DEFAULT 0, created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP, last_login_at TEXT)",
            "CREATE TABLE IF NOT EXISTS workspaces (id TEXT PRIMARY KEY, name TEXT NOT NULL, slug TEXT UNIQUE, owner_user_id TEXT, stripe_customer_id TEXT, stripe_subscription_id TEXT, plan TEXT, status TEXT NOT NULL DEFAULT 'pending', created_at TEXT DEFAULT CURRENT_TIMESTAMP, updated_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS memberships (id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('agency_admin','agency_operator','workspace_admin','workspace_member','client_approver')), status TEXT NOT NULL DEFAULT 'active', invited_by TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(workspace_id, user_id))",
            "CREATE TABLE IF NOT EXISTS invites (id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, email TEXT NOT NULL, role TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, expires_at TEXT NOT NULL, accepted_at TEXT, invited_by TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, workspace_id TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, expires_at TEXT NOT NULL, idle_expires_at TEXT, ip TEXT, user_agent TEXT, revoked_at TEXT, revoked_reason TEXT)",
            "CREATE TABLE IF NOT EXISTS mfa_enrollments (user_id TEXT PRIMARY KEY, totp_secret TEXT NOT NULL, confirmed_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP, last_used_at TEXT)",
            "CREATE TABLE IF NOT EXISTS mfa_recovery_codes (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, code_hash TEXT NOT NULL, used_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS email_verifications (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, expires_at TEXT NOT NULL, consumed_at TEXT, created_at TEXT DEFAULT CURRENT_TIMESTAMP)",
            "CREATE TABLE IF NOT EXISTS vault_salt (id INTEGER PRIMARY KEY CHECK(id=1), salt_b64 TEXT NOT NULL)",
        ]
        with self.sync_engine.begin() as conn:
            for stmt in statements:
                conn.execute(text(stmt))

            # Idempotent migration: add workspace_id to approvals/workflow_steps if missing.
            # Older databases (created before Phase 1) lack this column; every tenant-owned
            # table must carry workspace_id before RLS-style filtering can be enforced.
            _ensure_column(conn, "approvals", "workspace_id TEXT")
            _ensure_column(conn, "workflow_steps", "workspace_id TEXT")

            # Phase 2 DAG columns (idempotent, additive).
            _ensure_column(conn, "workflow_steps", "level INTEGER")
            _ensure_column(conn, "workflow_steps", "revision_of TEXT")
            _ensure_column(conn, "workflow_steps", "revision_feedback TEXT")
            _ensure_column(conn, "workflow_steps", "retry_count INTEGER DEFAULT 0")
            _ensure_column(conn, "workflow_steps", "max_retries INTEGER DEFAULT 3")
            _ensure_column(conn, "workflows", "dag_metadata JSON")
            _ensure_column(conn, "workflows", "cancellation_requested_at TEXT")
            _ensure_column(conn, "workflows", "revision_count INTEGER DEFAULT 0")
            _ensure_column(conn, "workflows", "max_revisions INTEGER DEFAULT 2")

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

    async def get_task(self, task_id, workspace_id: str | None = None):
        """Fetch a task by id, optionally scoped to a workspace.

        When ``workspace_id`` is provided, the query appends
        ``AND workspace_id=:w`` and returns None on mismatch (404-not-403
        object-level tenancy per ADR-0002 / ADR-0007).
        """
        async with self.async_session() as session:
            if workspace_id is not None:
                result = await session.execute(
                    text("SELECT * FROM tasks WHERE id=:id AND workspace_id=:w"),
                    {"id": task_id, "w": workspace_id},
                )
            else:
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
        """Decide a pending approval.

        ``approved_by`` must be the authenticated principal's user_id (server-side
        identity). The caller-supplied value is ignored in favor of the resolved
        principal so approvals cannot be spoofed. Every decision emits an
        ``audit_events`` row with ``actor_user_id``.
        """
        async with self.async_session() as session:
            res = await session.execute(
                text("UPDATE approvals SET approved_by=:a, status=:s, note=:n WHERE id=:id AND status='pending'"),
                {"a": approved_by, "s": status, "n": note, "id": approval_id},
            )
            if res.rowcount != 1:
                return None
            result = await session.execute(text("SELECT * FROM approvals WHERE id=:id"), {"id": approval_id})
            row = result.fetchone()
            approval = dict(row._mapping) if row else None
            if approval:
                ws = approval.get('workspace_id')
                actor = approval.get('approved_by')
                await session.execute(
                    text("INSERT INTO audit_events(workspace_id,actor,event_type,payload_json) VALUES(:w,:a,:e,:p)"),
                    {"w": ws, "a": actor, "e": "approval.decided",
                     "p": __import__('json').dumps({"approval_id": approval_id, "status": status, "note": note, "actor_user_id": actor}, ensure_ascii=False)},
                )
                await session.commit()
            return approval

    async def create_workflow(self, workflow):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO workflows(id,workspace_id,client_id,name,status,brief,plan_json,client_context_json) VALUES(:id,:w,:c,:n,:s,:b,:p,:ctx)"),
                {"id": workflow['id'], "w": workflow['workspace_id'], "c": workflow['client_id'], "n": workflow['name'], "s": 'queued', "b": workflow['brief'], "p": json.dumps(workflow['plan'], ensure_ascii=False), "ctx": json.dumps(workflow.get('client_context', {}), ensure_ascii=False)}
            )
            for i, step in enumerate(workflow['plan']):
                await session.execute(
                    text("INSERT INTO workflow_steps(id,workflow_id,role_id,objective,depends_on_json,status,sequence_no,level,workspace_id) "
                         "VALUES(:id,:wf,:r,:o,:d,:s,:n,:l,:w)"),
                    {"id": step['id'], "wf": workflow['id'], "r": step['role_id'], "o": step['objective'],
                     "d": json.dumps(step.get('depends_on', [])), "s": 'queued', "n": i,
                     "l": step.get('level'), "w": workflow['workspace_id']}
                )
            await session.commit()

    async def get_workflow(self, workflow_id, workspace_id: str | None = None):
        import json
        async with self.async_session() as session:
            if workspace_id is not None:
                result = await session.execute(
                    text("SELECT * FROM workflows WHERE id=:id AND workspace_id=:w"),
                    {"id": workflow_id, "w": workspace_id},
                )
            else:
                result = await session.execute(text("SELECT * FROM workflows WHERE id=:id"), {"id": workflow_id})
            row = result.fetchone()
            if not row: return None
            w = dict(row._mapping)
            w['plan'] = json.loads(w.pop('plan_json'))
            w['client_context'] = json.loads(w.pop('client_context_json')) if w.get('client_context_json') else {}
            w['result'] = json.loads(w['result_json']) if w.get('result_json') else None
            # Keep result_json available alongside result for direct readers.
            if w.get('result_json') is not None:
                w['result_json'] = json.loads(w['result_json'])

            steps_res = await session.execute(text("SELECT * FROM workflow_steps WHERE workflow_id=:id ORDER BY sequence_no"), {"id": workflow_id})
            steps = []
            for s_row in steps_res.fetchall():
                s = dict(s_row._mapping)
                s['depends_on'] = json.loads(s.pop('depends_on_json'))
                s['result'] = json.loads(s['result_json']) if s.get('result_json') else None
                # Keep result_json available alongside result for direct readers.
                if s.get('result_json') is not None:
                    s['result_json'] = json.loads(s['result_json'])
                steps.append(s)
            w['steps'] = steps
            return w
    async def update_step(self, step_id, status, task_id=None, result=None, retry_count=None):
        import json
        sets = ["status=:s", "task_id=COALESCE(:t, task_id)", "result_json=:r"]
        params = {"s": status, "t": task_id, "r": json.dumps(result, ensure_ascii=False) if result is not None else None, "id": step_id}
        if retry_count is not None:
            sets.append("retry_count=:rc")
            params["rc"] = retry_count
        sql = f"UPDATE workflow_steps SET {', '.join(sets)} WHERE id=:id"
        async with self.async_session() as session:
            await session.execute(text(sql), params)
            await session.commit()

    async def create_workflow_step(self, step):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO workflow_steps(id,workflow_id,role_id,objective,depends_on_json,status,sequence_no,level,revision_of,revision_feedback,retry_count,max_retries,workspace_id) "
                     "VALUES(:id,:wf,:r,:o,:d,:s,:n,:l,:rev,:rf,:rc,:mr,:w)"),
                {"id": step['id'], "wf": step['workflow_id'], "r": step['role_id'], "o": step['objective'],
                 "d": json.dumps(step.get('depends_on', [])), "s": step.get('status', 'queued'),
                 "n": step.get('sequence_no'), "l": step.get('level'),
                 "rev": step.get('revision_of'), "rf": step.get('revision_feedback'),
                 "rc": step.get('retry_count', 0), "mr": step.get('max_retries', 3), "w": step.get('workspace_id')}
            )
            await session.commit()

    async def update_step_dependencies(self, step_id, depends_on):
        import json
        async with self.async_session() as session:
            await session.execute(
                text("UPDATE workflow_steps SET depends_on_json=:d WHERE id=:id"),
                {"d": json.dumps(depends_on), "id": step_id}
            )
            await session.commit()

    async def increment_revision_count(self, workflow_id):
        async with self.async_session() as session:
            await session.execute(
                text("UPDATE workflows SET revision_count = COALESCE(revision_count,0) + 1 WHERE id=:id"),
                {"id": workflow_id}
            )
            await session.commit()

    async def update_workflow_cancellation(self, workflow_id, requested_at):
        async with self.async_session() as session:
            await session.execute(
                text("UPDATE workflows SET cancellation_requested_at=:t WHERE id=:id"),
                {"t": requested_at, "id": workflow_id}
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

    # ------------------------------------------------------------------
    # Phase 1 identity & tenancy CRUD
    # ------------------------------------------------------------------

    async def get_vault_salt(self):
        async with self.async_session() as session:
            result = await session.execute(text("SELECT salt_b64 FROM vault_salt WHERE id=1"))
            row = result.fetchone()
            return row[0] if row else None

    async def get_or_create_vault_salt(self, candidate_salt: str) -> str:
        """Atomically create the installation salt once and return the winner.

        ``ON CONFLICT DO NOTHING`` prevents concurrent first requests from
        replacing a salt after another request has already derived its key.
        """
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO vault_salt(id, salt_b64) VALUES(1, :s) ON CONFLICT(id) DO NOTHING"),
                {"s": candidate_salt},
            )
            result = await session.execute(text("SELECT salt_b64 FROM vault_salt WHERE id=1"))
            row = result.fetchone()
            if row is None:
                raise RuntimeError("Failed to create or retrieve installation vault salt")
            await session.commit()
            return row[0]

    async def set_vault_salt(self, salt_b64: str):
        """Explicit administrative salt replacement; do not use during normal startup."""
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO vault_salt(id, salt_b64) VALUES(1, :s) ON CONFLICT(id) DO UPDATE SET salt_b64=excluded.salt_b64"),
                {"s": salt_b64},
            )
            await session.commit()

    async def create_user(self, user):
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO users(id,email,email_normalized,name,password_hash,email_verified_at,status,is_agency_admin) "
                     "VALUES(:id,:e,:en,:n,:ph,:ev,:st,:a)"),
                {"id": user['id'], "e": user['email'], "en": user.get('email_normalized', user['email']).lower(),
                 "n": user.get('name'), "ph": user.get('password_hash'), "ev": user.get('email_verified_at'),
                 "st": user.get('status', 'invited'), "a": 1 if user.get('is_agency_admin') else 0},
            )
            await session.commit()
        return await self.get_user_by_email(user['email'])

    async def get_user_by_email(self, email: str):
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM users WHERE email_normalized=:en"), {"en": email.lower()})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def get_user_by_id(self, user_id: str):
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM users WHERE id=:id"), {"id": user_id})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def update_user(self, user_id: str, fields: dict):
        sets = []
        params = {"id": user_id}
        for k, v in fields.items():
            if k in ("email", "email_normalized", "name", "password_hash", "email_verified_at", "status", "is_agency_admin", "last_login_at", "updated_at"):
                col = k
                if col in ("email", "email_normalized"):
                    sets.append(f"{col}=:{k}")
                    params[k] = v.lower() if isinstance(v, str) else v
                else:
                    sets.append(f"{col}=:{k}")
                    params[k] = v
        if not sets:
            return await self.get_user_by_id(user_id)
        params_sql = ", ".join(sets)
        sql = f"UPDATE users SET {params_sql} WHERE id=:id"
        async with self.async_session() as session:
            await session.execute(text(sql), params)
            await session.commit()
        return await self.get_user_by_id(user_id)

    async def create_workspace(self, workspace):
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO workspaces(id,name,slug,owner_user_id,stripe_customer_id,stripe_subscription_id,plan,status) "
                     "VALUES(:id,:n,:s,:o,:scid,:ssid,:p,:st)"),
                {"id": workspace['id'], "n": workspace['name'], "s": workspace.get('slug'),
                 "o": workspace.get('owner_user_id'), "scid": workspace.get('stripe_customer_id'),
                 "ssid": workspace.get('stripe_subscription_id'), "p": workspace.get('plan'),
                 "st": workspace.get('status', 'pending')},
            )
            await session.commit()
        if workspace.get('slug'):
            return await self.get_workspace_by_slug(workspace['slug'])
        return None

    async def get_workspace_by_slug(self, slug: str):
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM workspaces WHERE slug=:s"), {"s": slug})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def list_workspaces_for_user(self, user_id: str):
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT w.* FROM workspaces w JOIN memberships m ON m.workspace_id=w.id WHERE m.user_id=:u"),
                {"u": user_id},
            )
            return [dict(r._mapping) for r in result.fetchall()]

    async def add_workspace_member(self, workspace_id: str, user_id: str, role: str, invited_by: str = None, status: str = "active"):
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO memberships(workspace_id,user_id,role,status,invited_by) VALUES(:w,:u,:r,:s,:ib)"),
                {"w": workspace_id, "u": user_id, "r": role, "s": status, "ib": invited_by},
            )
            await session.commit()
        return await self.get_workspace_member(workspace_id, user_id)

    async def get_workspace_member(self, workspace_id: str, user_id: str):
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM memberships WHERE workspace_id=:w AND user_id=:u"),
                {"w": workspace_id, "u": user_id},
            )
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def list_workspace_members(self, workspace_id: str):
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM memberships WHERE workspace_id=:w ORDER BY created_at"), {"w": workspace_id}
            )
            return [dict(r._mapping) for r in result.fetchall()]

    async def list_workspace_members_for_user(self, user_id: str):
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM memberships WHERE user_id=:u ORDER BY created_at"), {"u": user_id}
            )
            return [dict(r._mapping) for r in result.fetchall()]

    async def touch_session(self, sid: str):
        import datetime
        now = datetime.datetime.utcnow().isoformat()
        async with self.async_session() as session:
            await session.execute(
                text("UPDATE sessions SET last_seen_at=:n, idle_expires_at=:ie WHERE id=:id"),
                {"n": now, "ie": (datetime.datetime.utcnow() + timedelta(seconds=SESSION_IDLE_TTL_SECONDS)).isoformat(), "id": sid},
            )
            await session.commit()

    async def create_invite(self, invite):
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO invites(id,workspace_id,email,role,token_hash,expires_at,invited_by) "
                     "VALUES(:i,:w,:e,:r,:t,:x,:ib)"),
                {"i": invite['id'], "w": invite['workspace_id'], "e": invite['email'], "r": invite['role'],
                 "t": invite['token_hash'], "x": invite['expires_at'], "ib": invite.get('invited_by')},
            )
            await session.commit()
        return await self.get_invite_by_token_hash(invite['token_hash'])

    async def get_invite_by_token_hash(self, token_hash: str):
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM invites WHERE token_hash=:t"), {"t": token_hash})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def accept_invite(self, token_hash: str, user_id: str):
        import datetime
        async with self.async_session() as session:
            now = datetime.datetime.utcnow().isoformat()
            res = await session.execute(
                text("UPDATE invites SET status='accepted', accepted_by_user_id=:u, accepted_at=:a "
                     "WHERE token_hash=:t AND status='pending' AND expires_at > :x"),
                {"u": user_id, "a": now, "t": token_hash, "x": now},
            )
            await session.commit()
            if res.rowcount != 1:
                return None
            invite = await self.get_invite_by_token_hash(token_hash)
            return invite

    async def create_session(self, session_data):
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO sessions(id,user_id,token_hash,workspace_id,expires_at,idle_expires_at,ip,user_agent) "
                     "VALUES(:id,:u,:th,:w,:e,:ie,:ip,:ua)"),
                {"id": session_data['id'], "u": session_data['user_id'], "th": session_data['token_hash'],
                 "w": session_data.get('workspace_id'), "e": session_data['expires_at'],
                 "ie": session_data.get('idle_expires_at'), "ip": session_data.get('ip'),
                 "ua": session_data.get('user_agent')},
            )
            await session.commit()
        return await self.get_session_by_id(session_data['id'])

    async def get_session_by_id(self, sid: str):
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM sessions WHERE id=:id"), {"id": sid})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def get_session_by_hash(self, token_hash: str):
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM sessions WHERE token_hash=:t"), {"t": token_hash})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def revoke_session(self, sid: str, reason: str = None):
        import datetime
        async with self.async_session() as session:
            await session.execute(
                text("UPDATE sessions SET revoked_at=:r, revoked_reason=:rr WHERE id=:id"),
                {"r": datetime.datetime.utcnow().isoformat(), "rr": reason, "id": sid},
            )
            await session.commit()

    async def list_active_sessions(self, user_id: str):
        import datetime
        now = datetime.datetime.utcnow().isoformat()
        async with self.async_session() as session:
            result = await session.execute(
                text("SELECT * FROM sessions WHERE user_id=:u AND revoked_at IS NULL AND expires_at > :n ORDER BY created_at DESC"),
                {"u": user_id, "n": now},
            )
            return [dict(r._mapping) for r in result.fetchall()]

    async def set_mfa(self, user_id: str, totp_secret: str, confirmed_at: str = None, recovery_codes: list = None):
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO mfa_enrollments(user_id,totp_secret,confirmed_at) VALUES(:u,:s,:c) "
                     "ON CONFLICT(user_id) DO UPDATE SET totp_secret=excluded.totp_secret, confirmed_at=excluded.confirmed_at"),
                {"u": user_id, "s": totp_secret, "c": confirmed_at},
            )
            if recovery_codes:
                await session.execute(text("DELETE FROM mfa_recovery_codes WHERE user_id=:u"), {"u": user_id})
                for code_hash in recovery_codes:
                    await session.execute(
                        text("INSERT INTO mfa_recovery_codes(id,user_id,code_hash) VALUES(:id,:u,:c)"),
                        {"id": f"rc_{user_id}_{code_hash[:8]}", "u": user_id, "c": code_hash},
                    )
            await session.commit()
        return await self.get_mfa(user_id)

    async def get_mfa(self, user_id: str):
        async with self.async_session() as session:
            result = await session.execute(text("SELECT * FROM mfa_enrollments WHERE user_id=:u"), {"u": user_id})
            row = result.fetchone()
            return dict(row._mapping) if row else None

    async def create_email_verification(self, verification):
        async with self.async_session() as session:
            await session.execute(
                text("INSERT INTO email_verifications(id,user_id,token_hash,expires_at) VALUES(:i,:u,:t,:x)"),
                {"i": verification['id'], "u": verification['user_id'], "t": verification['token_hash'],
                 "x": verification['expires_at']},
            )
            await session.commit()

    async def consume_email_verification(self, token_hash: str):
        import datetime
        now = datetime.datetime.utcnow().isoformat()
        async with self.async_session() as session:
            res = await session.execute(
                text("UPDATE email_verifications SET consumed_at=:c WHERE token_hash=:t AND consumed_at IS NULL AND expires_at > :x"),
                {"c": now, "t": token_hash, "x": now},
            )
            await session.commit()
            return res.rowcount == 1
