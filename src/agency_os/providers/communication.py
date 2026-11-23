"""Multi-channel communication adapters for Agency OS.

Supports SMS, email, phone calls, online meetings and chat. Every call is logged
with ``workspace_id`` and ``user_id`` for multi-tenant auditability.

Provider-agnostic and BYO-key: channel credentials (API keys, base URLs, webhook
URLs) are supplied by the caller -- nothing is hardcoded here. Adapters that
reach out to a real provider accept optional ``api_key``/``base_url`` keyword
arguments; when those are absent they fall back to a deterministic local mode so
the package stays importable and testable without network or credentials.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

import httpx

from ..models import new_id

logger = logging.getLogger("agency_os.providers.communication")


def _log(action: str, workspace_id: str, user_id: str, **extra: Any) -> None:
    logger.info(
        "communication.%s workspace_id=%s user_id=%s %s",
        action,
        workspace_id,
        user_id,
        extra,
    )


class CommunicationAdapter:
    """Send and retrieve messages across phone, SMS, email, chat and meetings.

    Each method returns a result dict with at least ``status``, ``provider``,
    ``channel``, ``workspace_id``, ``user_id`` and ``raw`` keys.
    """

    provider = "communication"

    # ------------------------------------------------------------------ SMS --
    async def send_sms(
        self,
        to: str,
        message: str,
        workspace_id: str,
        user_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Send an SMS message to ``to``."""
        message_id = new_id("sms")
        _log("send_sms", workspace_id, user_id, to=to, message_id=message_id)

        if api_key and base_url:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    base_url.rstrip("/") + "/messages",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"to": to, "body": message, "channel": "sms"},
                )
                response.raise_for_status()
                raw = response.json()
        else:
            raw = {"provider": "local", "sid": message_id, "to": to, "body": message}

        return {
            "status": "sent",
            "provider": self.provider,
            "channel": "sms",
            "message_id": message_id,
            "to": to,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "raw": raw,
        }

    # ----------------------------------------------------------------- email --
    async def send_email(
        self,
        to: str,
        subject: str,
        body: str,
        workspace_id: str,
        user_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Send an email to ``to`` with ``subject`` and ``body``."""
        message_id = new_id("email")
        _log(
            "send_email",
            workspace_id,
            user_id,
            to=to,
            subject=subject,
            message_id=message_id,
        )

        if api_key and base_url:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    base_url.rstrip("/") + "/messages",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"to": to, "subject": subject, "body": body, "channel": "email"},
                )
                response.raise_for_status()
                raw = response.json()
        else:
            raw = {"provider": "local", "id": message_id, "to": to, "subject": subject}

        return {
            "status": "sent",
            "provider": self.provider,
            "channel": "email",
            "message_id": message_id,
            "to": to,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "raw": raw,
        }

    # ----------------------------------------------------------------- calls --
    async def make_call(
        self,
        to: str,
        workspace_id: str,
        user_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Initiate an outbound phone call to ``to``."""
        call_id = new_id("call")
        _log("make_call", workspace_id, user_id, to=to, call_id=call_id)

        if api_key and base_url:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    base_url.rstrip("/") + "/calls",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"to": to, "channel": "voice"},
                )
                response.raise_for_status()
                raw = response.json()
        else:
            raw = {"provider": "local", "sid": call_id, "to": to, "direction": "outbound"}

        return {
            "status": "initiated",
            "provider": self.provider,
            "channel": "phone",
            "call_id": call_id,
            "to": to,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "raw": raw,
        }

    # ------------------------------------------------------------- meetings --
    async def start_meeting(
        self,
        workspace_id: str,
        user_id: str,
        participants: list[str],
        topic: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Start an online meeting and return a meeting ID / join URL."""
        meeting_id = new_id("mtg")
        _log(
            "start_meeting",
            workspace_id,
            user_id,
            topic=topic,
            participants=len(participants),
            meeting_id=meeting_id,
        )

        if api_key and base_url:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    base_url.rstrip("/") + "/meetings",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"participants": participants, "topic": topic, "workspace_id": workspace_id},
                )
                response.raise_for_status()
                raw = response.json()
        else:
            raw = {
                "provider": "local",
                "meeting_id": meeting_id,
                "join_url": f"https://meet.local/{meeting_id}",
                "participants": participants,
            }

        return {
            "status": "started",
            "provider": self.provider,
            "channel": "meeting",
            "meeting_id": meeting_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "topic": topic,
            "raw": raw,
        }

    async def join_meeting(
        self,
        meeting_id: str,
        workspace_id: str,
        user_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Join an existing online meeting by ``meeting_id``."""
        _log("join_meeting", workspace_id, user_id, meeting_id=meeting_id)

        if api_key and base_url:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    base_url.rstrip("/") + f"/meetings/{meeting_id}/join",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"workspace_id": workspace_id},
                )
                response.raise_for_status()
                raw = response.json()
        else:
            raw = {
                "provider": "local",
                "meeting_id": meeting_id,
                "join_url": f"https://meet.local/{meeting_id}",
                "status": "joined",
            }

        return {
            "status": "joined",
            "provider": self.provider,
            "channel": "meeting",
            "meeting_id": meeting_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "raw": raw,
        }

    # ----------------------------------------------------------------- chat --
    async def send_chat_message(
        self,
        channel: str,
        message: str,
        workspace_id: str,
        user_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Send a chat message to a Slack/Teams/etc ``channel``."""
        message_id = new_id("chat")
        _log(
            "send_chat_message",
            workspace_id,
            user_id,
            channel=channel,
            message_id=message_id,
        )

        if api_key and base_url:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.post(
                    base_url.rstrip("/") + f"/channels/{channel}/messages",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"message": message, "workspace_id": workspace_id},
                )
                response.raise_for_status()
                raw = response.json()
        else:
            raw = {"provider": "local", "id": message_id, "channel": channel, "message": message}

        return {
            "status": "sent",
            "provider": self.provider,
            "channel": channel,
            "message_id": message_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "raw": raw,
        }

    async def get_message_history(
        self,
        channel: str,
        workspace_id: str,
        user_id: str,
        limit: int = 50,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Retrieve recent message history for ``channel``."""
        _log(
            "get_message_history",
            workspace_id,
            user_id,
            channel=channel,
            limit=limit,
        )

        if api_key and base_url:
            async with httpx.AsyncClient(timeout=30) as client:
                response = await client.get(
                    base_url.rstrip("/") + f"/channels/{channel}/messages",
                    headers={"Authorization": f"Bearer {api_key}"},
                    params={"limit": limit, "workspace_id": workspace_id},
                )
                response.raise_for_status()
                raw = response.json()
                messages = raw.get("messages", [])
        else:
            messages = []
            raw = {"provider": "local", "channel": channel}

        return {
            "status": "ok",
            "provider": self.provider,
            "channel": channel,
            "messages": messages,
            "count": len(messages),
            "workspace_id": workspace_id,
            "user_id": user_id,
            "raw": raw,
        }
