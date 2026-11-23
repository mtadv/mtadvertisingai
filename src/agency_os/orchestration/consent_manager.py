"""Consent management for computer access.

Consent is per-session, revocable at any time, and mandatory: no computer
access action may proceed without an active, unexpired consent grant.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text

from ..models import new_id
from ..storage import Store


# Consent scopes — what the agent may operate on.
CONSENT_SCOPES = frozenset({
    "screen", "keyboard", "mouse", "apps", "files", "all",
})


class ConsentManager:
    """Manage per-session consent grants for computer access.

    Every grant is scoped to (workspace_id, user_id) and carries an expiry.
    Revocation is instant and audited. Consent state drives whether
    ComputerAccess actions are permitted.
    """

    def __init__(self, store: Store | None = None, audit_logger: Any | None = None):
        self.store = store or Store()
        self.audit_logger = audit_logger
        self._ensure_tables()

    # ------------------------------------------------------------------ setup

    def _ensure_tables(self) -> None:
        with self.store.sync_engine.begin() as conn:
            conn.execute(
                text(
                    "CREATE TABLE IF NOT EXISTS consent_grants ("
                    "id TEXT PRIMARY KEY, "
                    "workspace_id TEXT NOT NULL, "
                    "user_id TEXT NOT NULL, "
                    "scope TEXT NOT NULL, "
                    "status TEXT NOT NULL DEFAULT 'active', "
                    "token TEXT NOT NULL UNIQUE, "
                    "granted_at TEXT NOT NULL, "
                    "expires_at TEXT NOT NULL, "
                    "revoked_at TEXT, "
                    "revoked_by TEXT, "
                    "PRIMARY KEY(id))"
                )
            )
            conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_consent_grants_ws_user "
                    "ON consent_grants(workspace_id, user_id)"
                )
            )

    # ------------------------------------------------------------------ helpers

    async def _active_grant(
        self,
        workspace_id: str,
        user_id: str,
        scope: str,
    ) -> dict[str, Any] | None:
        """Return the active (non-revoked, unexpired) grant for (ws, user, scope)."""
        async with self.store.async_session() as session:
            now = datetime.now(UTC).isoformat()
            result = await session.execute(
                text(
                    "SELECT id, scope, token, expires_at, status "
                    "FROM consent_grants "
                    "WHERE workspace_id=:w AND user_id=:u AND scope=:s "
                    "AND status='active' AND expires_at > :now "
                    "ORDER BY expires_at DESC LIMIT 1"
                ),
                {"w": workspace_id, "u": user_id, "s": scope, "now": now},
            )
            row = result.fetchone()
            if not row:
                return None
            return {
                "id": row[0],
                "scope": row[1],
                "token": row[2],
                "expires_at": row[3],
                "status": row[4],
            }

    async def _audit_consent_change(
        self,
        workspace_id: str,
        user_id: str,
        action: str,
        scope: str,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        if self.audit_logger is not None:
            await self.audit_logger.log_action(
                workspace_id=workspace_id,
                user_id=user_id,
                action=f"consent.{action}",
                target=scope,
                result="ok",
                metadata=metadata,
            )

    # ------------------------------------------------------------------ public API

    async def request_consent(
        self,
        workspace_id: str,
        user_id: str,
        scope: str,
        duration: str = "2h",
    ) -> dict[str, Any]:
        """Record that consent is being requested.

        Returns a request record. The client must call grant_consent
        (via the consent dialog / user action) before any access happens.
        """
        if scope not in CONSENT_SCOPES:
            raise ValueError(f"invalid consent scope: {scope}")
        now = datetime.now(UTC).isoformat()
        request_id = new_id("consent_req")
        await self._audit_consent_change(
            workspace_id, user_id, "requested", scope,
            {"duration": duration, "request_id": request_id},
        )
        return {
            "request_id": request_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "scope": scope,
            "status": "pending",
            "requested_at": now,
        }

    async def grant_consent(
        self,
        workspace_id: str,
        user_id: str,
        scope: str,
        duration: str = "2h",
        token: str | None = None,
    ) -> dict[str, Any]:
        """Grant consent for (workspace, user, scope).

        Creates an active grant with a TTL derived from ``duration``.
        Returns the grant including the consent token that ComputerAccess
        must present on every action.
        """
        if scope not in CONSENT_SCOPES:
            raise ValueError(f"invalid consent scope: {scope}")
        now = datetime.now(UTC)
        expires_at = now + self._parse_duration(duration)
        expires_at_iso = expires_at.isoformat()
        grant_id = new_id("consent")
        grant_token = token or new_id("ctok")

        async with self.store.async_session() as session:
            await session.execute(
                text(
                    "INSERT INTO consent_grants(id,workspace_id,user_id,scope,status,"
                    " token,granted_at,expires_at) "
                    "VALUES(:id,:w,:u,:s,'active',:t,:g,:e)"
                ),
                {
                    "id": grant_id, "w": workspace_id, "u": user_id, "s": scope,
                    "t": grant_token, "g": now.isoformat(), "e": expires_at_iso,
                },
            )
            await session.commit()

        await self._audit_consent_change(
            workspace_id, user_id, "granted", scope,
            {"grant_id": grant_id, "expires_at": expires_at_iso},
        )
        return {
            "grant_id": grant_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "scope": scope,
            "token": grant_token,
            "status": "active",
            "granted_at": now.isoformat(),
            "expires_at": expires_at_iso,
        }

    async def revoke_consent(
        self,
        workspace_id: str,
        user_id: str,
        scope: str | None = None,
    ) -> dict[str, Any]:
        """Revoke active consent grants.

        Revokes all active grants for (workspace, user), optionally limited
        to ``scope``. Instant — ComputerAccess actions will be refused
        on the next consent check.
        """
        now = datetime.now(UTC).isoformat()
        conditions = ["workspace_id=:w AND user_id=:u AND status='active'"]
        params: dict[str, Any] = {"w": workspace_id, "u": user_id}
        scopes = [scope] if scope else list(CONSENT_SCOPES)

        async with self.store.async_session() as session:
            for s in scopes:
                params["s"] = s
                conditions_sql = " AND ".join(conditions + [f"scope=:s{k}" for k in range(1)]) if False else None
                # Build the update dynamically per scope.
                await session.execute(
                    text(
                        "UPDATE consent_grants SET status='revoked', revoked_at=:r "
                        "WHERE workspace_id=:w AND user_id=:u AND scope=:s AND status='active'"
                    ),
                    {"w": workspace_id, "u": user_id, "s": s, "r": now},
                )
            await session.commit()

        for s in scopes:
            await self._audit_consent_change(
                workspace_id, user_id, "revoked", s,
                {"revoked_at": now},
            )
        return {
            "workspace_id": workspace_id,
            "user_id": user_id,
            "scopes": scopes,
            "status": "revoked",
            "revoked_at": now,
        }

    async def check_consent(
        self,
        workspace_id: str,
        user_id: str,
        scope: str,
    ) -> bool:
        """Return True if an active, unexpired consent grant exists."""
        grant = await self._active_grant(workspace_id, user_id, scope)
        return grant is not None

    async def list_active_consents(
        self,
        workspace_id: str,
        user_id: str,
    ) -> list[dict[str, Any]]:
        """List all active (non-revoked, unexpired) grants for a user."""
        now = datetime.now(UTC).isoformat()
        async with self.store.async_session() as session:
            result = await session.execute(
                text(
                    "SELECT id, scope, token, granted_at, expires_at, status "
                    "FROM consent_grants "
                    "WHERE workspace_id=:w AND user_id=:u AND status='active' "
                    "AND expires_at > :now "
                    "ORDER BY expires_at ASC"
                ),
                {"w": workspace_id, "u": user_id, "now": now},
            )
            rows = result.fetchall()
        return [
            {
                "grant_id": row[0],
                "scope": row[1],
                "token": row[2],
                "granted_at": row[3],
                "expires_at": row[4],
                "status": row[5],
            }
            for row in rows
        ]

    async def audit_consent_change(
        self,
        workspace_id: str,
        user_id: str,
        action: str,
        scope: str,
    ) -> None:
        """Emit an audit event for a consent change."""
        await self._audit_consent_change(workspace_id, user_id, action, scope)

    # ------------------------------------------------------------------ internal

    @staticmethod
    def _parse_duration(duration: str) -> timedelta:
        """Parse a duration string like '2h', '30m', '1d' into a timedelta."""
        duration = duration.strip().lower()
        if duration.endswith("h"):
            return timedelta(hours=int(duration[:-1]))
        if duration.endswith("m"):
            return timedelta(minutes=int(duration[:-1]))
        if duration.endswith("d"):
            return timedelta(days=int(duration[:-1]))
        if duration.endswith("s"):
            return timedelta(seconds=int(duration[:-1]))
        raise ValueError(f"invalid duration: {duration}")
