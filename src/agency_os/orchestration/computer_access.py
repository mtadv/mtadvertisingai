"""Computer access control — screen, keyboard, mouse, apps, files.

Every action requires an active, unexpired consent grant from ConsentManager.
Every action is audited via AuditLogger. All access is scoped to a
workspace_id / user_id pair (tenancy enforcement).
"""

from __future__ import annotations

import base64
import json
import os
from datetime import UTC, datetime
from typing import Any

from ..models import new_id
from ..storage import Store
from .audit_logger import AuditLogger
from .consent_manager import ConsentManager


class ComputerAccess:
    """Controls computer access on behalf of an agent session.

    Consent is mandatory and per-session. Tenancy is enforced by scoping
    every operation to (workspace_id, user_id).
    """

    def __init__(
        self,
        store: Store | None = None,
        consent_manager: ConsentManager | None = None,
        audit_logger: AuditLogger | None = None,
    ):
        self.store = store or Store()
        self.consent_manager = consent_manager or ConsentManager(store=self.store)
        self.audit_logger = audit_logger or AuditLogger(store=self.store)

    # ------------------------------------------------------------------ consent gate

    async def _require_consent(
        self,
        workspace_id: str,
        user_id: str,
        scope: str,
    ) -> None:
        """Raise unless an active consent grant covers the requested scope."""
        if not await self.consent_manager.check_consent(workspace_id, user_id, scope):
            await self.audit_log_access(
                workspace_id, user_id, "denied", scope,
                {"reason": "consent_required", "requested_scope": scope},
            )
            raise PermissionError(
                f"No active consent for workspace {workspace_id}, user {user_id}, scope {scope}"
            )

    async def audit_log_access(
        self,
        workspace_id: str,
        user_id: str,
        action: str,
        target: str,
        result: str,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Log a computer access action (audit trail)."""
        return await self.audit_logger.log_action(
            workspace_id=workspace_id,
            user_id=user_id,
            action=action,
            target=target,
            result=result,
            metadata=metadata,
        )

    def consent_required(
        self,
        workspace_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        """Check whether consent is needed (i.e. no active grant covers any scope).

        Returns a dict describing the consent state.
        """
        try:
            import asyncio

            active = asyncio.get_event_loop().run_until_complete(
                self.consent_manager.list_active_consents(workspace_id, user_id)
            )
        except RuntimeError:
            active = []
        return {
            "workspace_id": workspace_id,
            "user_id": user_id,
            "consent_required": len(active) == 0,
            "active_scopes": [g["scope"] for g in active],
        }

    async def grant_consent(
        self,
        workspace_id: str,
        user_id: str,
        scope: str,
        duration: str = "2h",
    ) -> dict[str, Any]:
        """Grant per-session consent (delegates to ConsentManager)."""
        return await self.consent_manager.grant_consent(
            workspace_id, user_id, scope, duration
        )

    async def revoke_consent(
        self,
        workspace_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        """Revoke all consent for a user in a workspace."""
        return await self.consent_manager.revoke_consent(workspace_id, user_id)

    # ------------------------------------------------------------------ screen

    async def capture_screen(
        self,
        workspace_id: str,
        user_id: str,
        consent_token: str,
    ) -> dict[str, Any]:
        """Capture the screen image (requires 'screen' consent)."""
        await self._verify_token(workspace_id, user_id, "screen", consent_token)
        result = self._capture_screen_local()
        await self.audit_log_access(
            workspace_id, user_id, "screen.capture", "screen",
            "ok", {"size": len(result.get("image_data", ""))},
        )
        return result

    # ------------------------------------------------------------------ keyboard

    async def control_keyboard(
        self,
        workspace_id: str,
        user_id: str,
        consent_token: str,
        keys: str | list[str],
    ) -> dict[str, Any]:
        """Send keyboard input (requires 'keyboard' consent)."""
        await self._verify_token(workspace_id, user_id, "keyboard", consent_token)
        key_list = [keys] if isinstance(keys, str) else list(keys)
        result = self._control_keyboard_local(key_list)
        await self.audit_log_access(
            workspace_id, user_id, "keyboard.control", "keyboard",
            "ok", {"keys": key_list},
        )
        return result

    # ------------------------------------------------------------------ mouse

    async def control_mouse(
        self,
        workspace_id: str,
        user_id: str,
        consent_token: str,
        x: int,
        y: int,
        action: str,
    ) -> dict[str, Any]:
        """Mouse click/move/scroll (requires 'mouse' consent)."""
        await self._verify_token(workspace_id, user_id, "mouse", consent_token)
        result = self._control_mouse_local(x, y, action)
        await self.audit_log_access(
            workspace_id, user_id, "mouse.control", "mouse",
            "ok", {"x": x, "y": y, "action": action},
        )
        return result

    # ------------------------------------------------------------------ apps

    async def open_app(
        self,
        workspace_id: str,
        user_id: str,
        consent_token: str,
        app_name: str,
    ) -> dict[str, Any]:
        """Launch an application (requires 'apps' consent)."""
        await self._verify_token(workspace_id, user_id, "apps", consent_token)
        result = self._open_app_local(app_name)
        await self.audit_log_access(
            workspace_id, user_id, "apps.open", f"app:{app_name}",
            "ok", {"app_name": app_name},
        )
        return result

    async def close_app(
        self,
        workspace_id: str,
        user_id: str,
        consent_token: str,
        app_name: str,
    ) -> dict[str, Any]:
        """Close an application (requires 'apps' consent)."""
        await self._verify_token(workspace_id, user_id, "apps", consent_token)
        result = self._close_app_local(app_name)
        await self.audit_log_access(
            workspace_id, user_id, "apps.close", f"app:{app_name}",
            "ok", {"app_name": app_name},
        )
        return result

    # ------------------------------------------------------------------ files

    async def read_file(
        self,
        workspace_id: str,
        user_id: str,
        consent_token: str,
        path: str,
    ) -> dict[str, Any]:
        """Read file content (requires 'files' consent)."""
        await self._verify_token(workspace_id, user_id, "files", consent_token)
        content = self._read_file_local(path)
        await self.audit_log_access(
            workspace_id, user_id, "files.read", path,
            "ok", {"path": path, "bytes": len(content.encode("utf-8"))},
        )
        return {"path": path, "content": content, "read_at": datetime.now(UTC).isoformat()}

    async def write_file(
        self,
        workspace_id: str,
        user_id: str,
        consent_token: str,
        path: str,
        content: str,
    ) -> dict[str, Any]:
        """Write file content (requires 'files' consent)."""
        await self._verify_token(workspace_id, user_id, "files", consent_token)
        result = self._write_file_local(path, content)
        await self.audit_log_access(
            workspace_id, user_id, "files.write", path,
            "ok", {"path": path, "bytes": len(content.encode("utf-8"))},
        )
        return {"path": path, "written": True, "written_at": datetime.now(UTC).isoformat()}

    async def list_files(
        self,
        workspace_id: str,
        user_id: str,
        consent_token: str,
        path: str,
    ) -> dict[str, Any]:
        """List directory contents (requires 'files' consent)."""
        await self._verify_token(workspace_id, user_id, "files", consent_token)
        entries = self._list_files_local(path)
        await self.audit_log_access(
            workspace_id, user_id, "files.list", path,
            "ok", {"path": path, "count": len(entries)},
        )
        return {"path": path, "entries": entries, "listed_at": datetime.now(UTC).isoformat()}

    # ------------------------------------------------------------------ token verification

    async def _verify_token(
        self,
        workspace_id: str,
        user_id: str,
        scope: str,
        consent_token: str,
    ) -> None:
        """Verify that consent_token matches an active grant for the scope."""
        grants = await self.consent_manager.list_active_consents(workspace_id, user_id)
        matching = [
            g for g in grants
            if g["token"] == consent_token and g["scope"] in (scope, "all")
        ]
        if not matching:
            await self.audit_log_access(
                workspace_id, user_id, "denied", scope,
                {"reason": "invalid_or_expired_consent_token", "requested_scope": scope},
            )
            raise PermissionError(
                f"Invalid or expired consent token for scope {scope}"
            )

    # ------------------------------------------------------------------ local execution stubs

    # These are intentional stubs: on a real client machine they would call
    # OS automation APIs (ScreenCaptureKit, pyautogui, AppleScript, etc.).
    # Here they return deterministic results so the module is importable and
    # testable without a display or accessibility permissions.

    def _capture_screen_local(self) -> dict[str, Any]:
        return {
            "captured_at": datetime.now(UTC).isoformat(),
            "image_data": base64.b64encode(b"stub-screen-frame").decode("ascii"),
            "format": "png",
            "note": "stub — real implementation captures the client screen",
        }

    def _control_keyboard_local(self, keys: list[str]) -> dict[str, Any]:
        return {
            "sent_at": datetime.now(UTC).isoformat(),
            "keys": keys,
            "note": "stub — real implementation synthesizes keyboard input",
        }

    def _control_mouse_local(self, x: int, y: int, action: str) -> dict[str, Any]:
        return {
            "performed_at": datetime.now(UTC).isoformat(),
            "x": x,
            "y": y,
            "action": action,
            "note": "stub — real implementation moves/clicks the mouse",
        }

    def _open_app_local(self, app_name: str) -> dict[str, Any]:
        return {
            "launched_at": datetime.now(UTC).isoformat(),
            "app_name": app_name,
            "status": "launched",
            "note": "stub — real implementation launches the app",
        }

    def _close_app_local(self, app_name: str) -> dict[str, Any]:
        return {
            "closed_at": datetime.now(UTC).isoformat(),
            "app_name": app_name,
            "status": "closed",
            "note": "stub — real implementation closes the app",
        }

    def _read_file_local(self, path: str) -> str:
        if not os.path.exists(path):
            raise FileNotFoundError(f"no such file: {path}")
        with open(path, "r", encoding="utf-8") as fh:
            return fh.read()

    def _write_file_local(self, path: str, content: str) -> dict[str, Any]:
        directory = os.path.dirname(path)
        if directory and not os.path.exists(directory):
            os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(content)
        return {"path": path, "bytes": len(content.encode("utf-8"))}

    def _list_files_local(self, path: str) -> list[dict[str, Any]]:
        if not os.path.isdir(path):
            raise NotADirectoryError(f"not a directory: {path}")
        entries: list[dict[str, Any]] = []
        for name in sorted(os.listdir(path)):
            full = os.path.join(path, name)
            entries.append({
                "name": name,
                "path": full,
                "is_dir": os.path.isdir(full),
                "size": os.path.getsize(full) if os.path.isfile(full) else None,
            })
        return entries
