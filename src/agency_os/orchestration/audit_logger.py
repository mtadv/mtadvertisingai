"""Audit logging for computer access actions.

Append-only, hash-chained audit log. Every action is attributable to a
specific user and workspace. No secrets or passwords are logged in
plaintext.
"""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import text

from ..models import new_id
from ..storage import Store


# Metadata keys that must never be persisted in plaintext.
_SENSITIVE_KEYS = frozenset({
    "password", "passwd", "pwd", "secret", "api_key", "apikey",
    "access_token", "refresh_token", "session_token", "private_key",
    "credentials", "authorization", "cookie", "token",
    "client_secret", "signing_key", "encryption_key",
})


class AuditLogger:
    """Append-only, hash-chained audit log for computer access actions.

    Every action record captures who (user_id), what (action/target),
    when (created_at) and where (workspace_id). Metadata is sanitized
    so secrets never appear in plaintext.
    """

    def __init__(self, store: Store | None = None):
        self.store = store or Store()
        self._ensure_tables()

    # ------------------------------------------------------------------ setup

    def _ensure_tables(self) -> None:
        """Create the hash-chain linkage table.

        ``audit_events`` already exists via Store.init_db(); this adds
        ``audit_chain`` used by verify_integrity().
        """
        with self.store.sync_engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS audit_chain ("
                    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                    "workspace_id TEXT NOT NULL, "
                    "event_id INTEGER NOT NULL, "
                    "prev_hash TEXT NOT NULL, "
                    "chain_hash TEXT NOT NULL, "
                    "created_at TEXT NOT NULL)"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_audit_chain_ws "
                    "ON audit_chain(workspace_id, id)"
                )
            )

    # ------------------------------------------------------------------ helpers

    @staticmethod
    def _sanitize_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
        """Redact secret-like keys from audit metadata (recursive)."""
        if not metadata:
            return {}
        clean: dict[str, Any] = {}
        for key, value in metadata.items():
            if key.lower() in _SENSITIVE_KEYS:
                clean[key] = "[REDACTED]"
            elif isinstance(value, dict):
                clean[key] = AuditLogger._sanitize_metadata(value)
            elif isinstance(value, list):
                clean[key] = [
                    AuditLogger._sanitize_metadata(v) if isinstance(v, dict) else v
                    for v in value
                ]
            else:
                clean[key] = value
        return clean

    @staticmethod
    def _chain_hash(prev_hash: str, event_id: int, created_at: str) -> str:
        material = f"{prev_hash}|{event_id}|{created_at}".encode("utf-8")
        return hashlib.sha256(material).hexdigest()

    # ------------------------------------------------------------------ public API

    async def log_action(
        self,
        workspace_id: str,
        user_id: str,
        action: str,
        target: str,
        result: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Log a computer access action.

        Returns the stored record. Metadata is sanitized so no secrets
        or passwords are persisted in plaintext. All writes are scoped
        to ``workspace_id`` (tenancy enforcement).
        """
        clean_metadata = self._sanitize_metadata(metadata)
        now = datetime.now(UTC).isoformat()

        payload = {
            "target": target,
            "result": result,
            "metadata": clean_metadata,
            "logged_at": now,
        }

        async with self.store.async_session() as session:
            # Insert into audit_events and capture the new row id.
            insert_result = await session.execute(
                text(
                    "INSERT INTO audit_events(workspace_id, actor, event_type, payload_json, created_at) "
                    "VALUES(:w, :a, :e, :p, :t) RETURNING id"
                ),
                {
                    "w": workspace_id,
                    "a": user_id,
                    "e": action,
                    "p": json.dumps(payload, ensure_ascii=False),
                    "t": now,
                },
            )
            event_id = insert_result.scalar()

            # Append to the hash chain.
            prev_result = await session.execute(
                text(
                    "SELECT chain_hash FROM audit_chain "
                    "WHERE workspace_id=:w ORDER BY id DESC LIMIT 1"
                ),
                {"w": workspace_id},
            )
            prev_row = prev_result.fetchone()
            prev_hash = prev_row[0] if prev_row else "genesis"
            chain_hash = self._chain_hash(prev_hash, event_id, now)

            await session.execute(
                text(
                    "INSERT INTO audit_chain(workspace_id, event_id, prev_hash, chain_hash, created_at) "
                    "VALUES(:w, :e, :ph, :ch, :t)"
                ),
                {
                    "w": workspace_id,
                    "e": event_id,
                    "ph": prev_hash,
                    "ch": chain_hash,
                    "t": now,
                },
            )
            await session.commit()

        return {
            "workspace_id": workspace_id,
            "user_id": user_id,
            "action": action,
            "target": target,
            "result": result,
            "metadata": clean_metadata,
            "logged_at": now,
            "event_id": event_id,
        }

    async def get_audit_log(
        self,
        workspace_id: str,
        user_id: str | None = None,
        start_time: str | None = None,
        end_time: str | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve audit log entries for a workspace.

        Results are scoped to ``workspace_id`` (tenancy enforcement).
        Optional filters: user_id, start_time, end_time (ISO timestamps).
        """
        async with self.store.async_session() as session:
            conditions = ["workspace_id = :w"]
            params: dict[str, Any] = {"w": workspace_id}
            if user_id is not None:
                conditions.append("actor = :u")
                params["u"] = user_id
            if start_time is not None:
                conditions.append("created_at >= :st")
                params["st"] = start_time
            if end_time is not None:
                conditions.append("created_at <= :et")
                params["et"] = end_time

            where = " AND ".join(conditions)
            result = await session.execute(
                text(
                    f"SELECT id, actor, event_type, payload_json, created_at "
                    f"FROM audit_events WHERE {where} ORDER BY id ASC"
                ),
                params,
            )
            rows = result.fetchall()
            out: list[dict[str, Any]] = []
            for row in rows:
                payload = json.loads(row[3]) if row[3] else {}
                out.append({
                    "event_id": row[0],
                    "user_id": row[1],
                    "action": row[2],
                    "target": payload.get("target"),
                    "result": payload.get("result"),
                    "metadata": payload.get("metadata", {}),
                    "created_at": row[4],
                })
            return out

    async def export_audit_log(
        self,
        workspace_id: str,
        user_id: str | None = None,
        format: str = "json",
    ) -> str:
        """Export the audit log for a workspace.

        Supported formats: ``json`` (default) and ``csv``.
        """
        entries = await self.get_audit_log(workspace_id, user_id)
        if format == "csv":
            lines = ["event_id,user_id,action,target,result,logged_at"]
            for entry in entries:
                lines.append(
                    f"{entry['event_id']},{entry['user_id']},"
                    f"{entry['action']},{entry.get('target') or ''},"
                    f"{entry.get('result') or ''},{entry['created_at']}"
                )
            return "\n".join(lines)
        return json.dumps(
            {"workspace_id": workspace_id, "entries": entries},
            ensure_ascii=False,
            indent=2,
        )

    async def verify_integrity(
        self,
        workspace_id: str,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Verify hash-chain integrity of the audit log.

        Walks the chain for ``workspace_id`` (optionally filtered by
        ``user_id``) and recomputes each hash to detect tampering.
        """
        async with self.store.async_session() as session:
            conditions = ["workspace_id = :w"]
            params: dict[str, Any] = {"w": workspace_id}
            if user_id is not None:
                conditions.append("actor = :u")
                params["u"] = user_id
            where = " AND ".join(conditions)

            result = await session.execute(
                text(
                    f"SELECT id, event_id, prev_hash, chain_hash, created_at "
                    f"FROM audit_chain WHERE {where} ORDER BY id ASC"
                ),
                params,
            )
            rows = result.fetchall()

        prev_hash = "genesis"
        valid = True
        details: list[dict[str, Any]] = []
        for row in rows:
            chain_id, event_id, stored_prev, stored_hash, created_at = row
            expected_hash = self._chain_hash(stored_prev, event_id, created_at)
            chain_ok = stored_prev == prev_hash
            hash_ok = stored_hash == expected_hash
            if not (chain_ok and hash_ok):
                valid = False
            details.append({
                "chain_id": chain_id,
                "event_id": event_id,
                "chain_valid": bool(chain_ok and hash_ok),
                "created_at": created_at,
            })
            prev_hash = stored_hash

        return {
            "valid": valid,
            "workspace_id": workspace_id,
            "entries_checked": len(details),
            "details": details,
        }
