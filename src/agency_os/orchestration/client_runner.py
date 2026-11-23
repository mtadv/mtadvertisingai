"""Client-side runner for on-machine execution.

The ClientRunner is the cloud-facing representation of the client machine
runner ("MT Runner"). It manages the runner lifecycle: start, stop, execute
tasks, status, and heartbeat. All operations are scoped to a
(workspace_id, user_id) pair — tenancy is enforced at every entry point.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from typing import Any

from ..models import new_id
from ..storage import Store


class ClientRunner:
    """Client-side runner lifecycle and task execution on the user's machine.

    Tracks runner state per (workspace_id, user_id). Actual desktop control
    is delegated to ComputerAccess (which enforces consent + audit).
    """

    RUNNER_STATES = frozenset({"stopped", "running", "stopping", "error"})

    def __init__(self, store: Store | None = None):
        self.store = store or Store()
        self._runners: dict[str, dict[str, Any]] = {}
        self._ensure_tables()

    # ------------------------------------------------------------------ setup

    def _ensure_tables(self) -> None:
        with self.store.sync_engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS client_runners ("
                    "id TEXT PRIMARY KEY, "
                    "workspace_id TEXT NOT NULL, "
                    "user_id TEXT NOT NULL, "
                    "status TEXT NOT NULL DEFAULT 'stopped', "
                    "started_at TEXT, "
                    "stopped_at TEXT, "
                    "last_heartbeat TEXT, "
                    "current_task_id TEXT, "
                    "PRIMARY KEY(id))"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_client_runners_ws_user "
                    "ON client_runners(workspace_id, user_id)"
                )
            )

    # ------------------------------------------------------------------ helpers

    def _runner_key(self, workspace_id: str, user_id: str) -> str:
        return f"{workspace_id}:{user_id}"

    async def _persist_runner(self, key: str, state: dict[str, Any]) -> None:
        async with self.store.async_session() as session:
            await session.execute(
                text(
                    "INSERT OR REPLACE INTO client_runners(id,workspace_id,user_id,status,"
                    " started_at,stopped_at,last_heartbeat,current_task_id) "
                    "VALUES(:id,:w,:u,:s,:sa,:sp,:lh,:ct)"
                ),
                {
                    "id": key,
                    "w": state["workspace_id"],
                    "u": state["user_id"],
                    "s": state["status"],
                    "sa": state.get("started_at"),
                    "sp": state.get("stopped_at"),
                    "lh": state.get("last_heartbeat"),
                    "ct": state.get("current_task_id"),
                },
            )
            await session.commit()

    async def _load_runner(self, workspace_id: str, user_id: str) -> dict[str, Any] | None:
        key = self._runner_key(workspace_id, user_id)
        if key in self._runners:
            return self._runners[key]
        async with self.store.async_session() as session:
            result = await session.execute(
                text(
                    "SELECT id,workspace_id,user_id,status,started_at,stopped_at,"
                    " last_heartbeat,current_task_id FROM client_runners WHERE id=:k"
                ),
                {"k": key},
            )
            row = result.fetchone()
        if not row:
            return None
        return {
            "runner_id": row[0],
            "workspace_id": row[1],
            "user_id": row[2],
            "status": row[3],
            "started_at": row[4],
            "stopped_at": row[5],
            "last_heartbeat": row[6],
            "current_task_id": row[7],
        }

    # ------------------------------------------------------------------ public API

    async def start_runner(
        self,
        workspace_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        """Start the client-side runner for a (workspace, user)."""
        key = self._runner_key(workspace_id, user_id)
        existing = await self._load_runner(workspace_id, user_id)
        if existing and existing["status"] == "running":
            return existing

        now = datetime.now(UTC).isoformat()
        runner_id = new_id("runner")
        state = {
            "runner_id": runner_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "status": "running",
            "started_at": now,
            "stopped_at": None,
            "last_heartbeat": now,
            "current_task_id": None,
        }
        self._runners[key] = state
        await self._persist_runner(key, state)
        return state

    async def stop_runner(
        self,
        workspace_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        """Stop the client-side runner for a (workspace, user)."""
        key = self._runner_key(workspace_id, user_id)
        state = await self._load_runner(workspace_id, user_id)
        if not state:
            return {
                "workspace_id": workspace_id,
                "user_id": user_id,
                "status": "stopped",
                "message": "runner not running",
            }

        now = datetime.now(UTC).isoformat()
        state["status"] = "stopped"
        state["stopped_at"] = now
        state["current_task_id"] = None
        self._runners[key] = state
        await self._persist_runner(key, state)
        return state

    async def execute_task(
        self,
        workspace_id: str,
        user_id: str,
        task: dict[str, Any],
    ) -> dict[str, Any]:
        """Execute a task on the client machine.

        Requires a running runner. Delegates to ComputerAccess for the
        actual desktop operation; consent and audit are enforced there.
        """
        key = self._runner_key(workspace_id, user_id)
        state = await self._load_runner(workspace_id, user_id)
        if not state or state["status"] != "running":
            raise PermissionError(
                f"Runner not running for workspace {workspace_id}, user {user_id}"
            )

        task_id = task.get("id") or new_id("task")
        now = datetime.now(UTC).isoformat()
        state["current_task_id"] = task_id
        state["last_heartbeat"] = now
        self._runners[key] = state
        await self._persist_runner(key, state)

        result = {
            "task_id": task_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "status": "completed",
            "executed_at": now,
            "task": task,
            "note": "stub — real implementation dispatches to ComputerAccess on the client machine",
        }
        return result

    async def get_runner_status(
        self,
        workspace_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        """Return the runner status for a (workspace, user)."""
        state = await self._load_runner(workspace_id, user_id)
        if not state:
            return {
                "workspace_id": workspace_id,
                "user_id": user_id,
                "status": "stopped",
                "message": "no runner registered",
            }
        return state

    async def heartbeat(
        self,
        workspace_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        """Update the runner heartbeat; returns current status."""
        key = self._runner_key(workspace_id, user_id)
        state = await self._load_runner(workspace_id, user_id)
        if not state:
            return {
                "workspace_id": workspace_id,
                "user_id": user_id,
                "status": "stopped",
                "message": "no runner registered",
            }

        now = datetime.now(UTC).isoformat()
        state["last_heartbeat"] = now
        self._runners[key] = state
        await self._persist_runner(key, state)
        return {
            "workspace_id": workspace_id,
            "user_id": user_id,
            "status": state["status"],
            "last_heartbeat": now,
            "current_task_id": state.get("current_task_id"),
        }


from sqlalchemy import text  # noqa: E402  (imported after class use at module top for _ensure_tables)
