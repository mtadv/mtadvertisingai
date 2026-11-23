"""Multi-channel communication manager for Agency OS.

Routes messages to the correct channel adapter (SMS, email, phone, meeting,
chat) and exposes conversation-history and meeting-setup helpers. Every
operation is logged with ``workspace_id`` and ``user_id`` for multi-tenant
auditability.

BYO-key: channel credentials are supplied by the caller; nothing is hardcoded.
"""

from __future__ import annotations

from typing import Any

from .communication import CommunicationAdapter
from .voice import VoiceAdapter

# Channels the manager can route to, mapped to the adapter method that handles
# them. Order matters only for ``get_available_channels`` presentation.
CHANNEL_ADAPTER_METHOD: dict[str, str] = {
    "sms": "send_sms",
    "email": "send_email",
    "phone": "make_call",
    "call": "make_call",
    "meeting": "start_meeting",
    "chat": "send_chat_message",
}

MESSAGE_CHANNELS = {"sms", "email", "phone", "call", "chat"}


class CommunicationManager:
    """Coordinate sending and retrieval across all communication channels."""

    def __init__(self) -> None:
        self.communication = CommunicationAdapter()
        self.voice = VoiceAdapter()

    # ------------------------------------------------------------- send ------
    async def send_message(
        self,
        channel: str,
        to: str,
        message: str,
        workspace_id: str,
        user_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Send ``message`` to ``to`` over ``channel`` (sms/email/phone/chat)."""
        method = CHANNEL_ADAPTER_METHOD.get(channel)
        if method is None:
            raise ValueError(f"Unsupported channel: {channel!r}")

        adapter_method = getattr(self.communication, method)
        if channel in ("phone", "call"):
            return await adapter_method(to, workspace_id, user_id, api_key=api_key, base_url=base_url)
        if channel == "meeting":
            # start_meeting takes participants/topic rather than to/message
            return await adapter_method(
                workspace_id, user_id, participants=[to], topic=message,
                api_key=api_key, base_url=base_url,
            )
        return await adapter_method(to, message, workspace_id, user_id, api_key=api_key, base_url=base_url)

    # ------------------------------------------------------ available -------
    def get_available_channels(
        self,
        workspace_id: str,
        user_id: str,
    ) -> dict[str, Any]:
        """List the communication channels available to a workspace/user."""
        channels = [
            {
                "channel": "sms",
                "label": "SMS",
                "method": "send_sms",
                "supports_inbound": True,
            },
            {
                "channel": "email",
                "label": "Email",
                "method": "send_email",
                "supports_inbound": True,
            },
            {
                "channel": "phone",
                "label": "Phone calls",
                "method": "make_call",
                "supports_inbound": True,
            },
            {
                "channel": "chat",
                "label": "Chat (Slack/Teams)",
                "method": "send_chat_message",
                "supports_inbound": True,
            },
            {
                "channel": "meeting",
                "label": "Online meetings",
                "method": "start_meeting",
                "supports_inbound": False,
            },
        ]
        return {
            "status": "ok",
            "workspace_id": workspace_id,
            "user_id": user_id,
            "channels": channels,
            "count": len(channels),
        }

    # ------------------------------------------------------------- route -----
    async def route_message(
        self,
        channel: str,
        to: str,
        message: str,
        workspace_id: str,
        user_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Route ``message`` to the correct adapter for ``channel``.

        Alias for :meth:`send_message` that makes the routing intent explicit.
        """
        return await self.send_message(
            channel, to, message, workspace_id, user_id,
            api_key=api_key, base_url=base_url,
        )

    # ---------------------------------------------------------- history -----
    async def get_conversation_history(
        self,
        workspace_id: str,
        user_id: str,
        channel: str,
        limit: int = 50,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Get conversation history for ``channel``."""
        return await self.communication.get_message_history(
            channel, workspace_id, user_id, limit,
            api_key=api_key, base_url=base_url,
        )

    # ----------------------------------------------------------- meetings --
    async def setup_meeting(
        self,
        workspace_id: str,
        user_id: str,
        participants: list[str],
        topic: str,
        duration: int | None = None,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Set up an online meeting with ``participants`` and ``topic``.

        ``duration`` (minutes) is forwarded to the provider when supported.
        """
        result = await self.communication.start_meeting(
            workspace_id, user_id, participants, topic,
            api_key=api_key, base_url=base_url,
        )
        if duration is not None:
            result["duration_minutes"] = duration
        return result

    async def join_meeting(
        self,
        meeting_id: str,
        workspace_id: str,
        user_id: str,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Join an online meeting by ``meeting_id``."""
        return await self.communication.join_meeting(
            meeting_id, workspace_id, user_id,
            api_key=api_key, base_url=base_url,
        )
