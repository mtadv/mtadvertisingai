"""Voice / speech adapters for Agency OS.

Supports text-to-speech (output), speech-to-text (input), emotion-aware voice
synthesis and voice cloning. Every call is logged with ``workspace_id`` for
multi-tenant auditability.

Provider-agnostic and BYO-key: provider credentials are supplied by the caller --
nothing is hardcoded here. When no ``api_key``/``base_url`` is provided the
adapter falls back to a deterministic local mode so the package stays importable
and testable without network or credentials.
"""

from __future__ import annotations

import base64
import logging
from typing import Any

import httpx

from ..models import new_id

logger = logging.getLogger("agency_os.providers.voice")


def _log(action: str, workspace_id: str, user_id: str | None = None, **extra: Any) -> None:
    logger.info(
        "voice.%s workspace_id=%s user_id=%s %s",
        action,
        workspace_id,
        user_id,
        extra,
    )


class VoiceAdapter:
    """Speech synthesis and recognition adapter.

    Voice communication supports both input (speech-to-text) and output
    (text-to-speech), plus emotion-aware synthesis and voice cloning.
    """

    provider = "voice"

    # --------------------------------------------------------------- TTS -----
    async def text_to_speech(
        self,
        text: str,
        voice_id: str,
        workspace_id: str,
        user_id: str | None = None,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Convert ``text`` to speech using ``voice_id``; return audio bytes."""
        audio_id = new_id("tts")
        _log("text_to_speech", workspace_id, user_id, voice_id=voice_id, audio_id=audio_id)

        if api_key and base_url:
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(
                    base_url.rstrip("/") + "/speech",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"text": text, "voice_id": voice_id},
                )
                response.raise_for_status()
                raw = response.json()
                audio_b64 = raw.get("audio") or raw.get("audio_base64") or ""
        else:
            audio_b64 = base64.b64encode(b"local-tts-placeholder").decode("ascii")
            raw = {"provider": "local", "voice_id": voice_id}

        return {
            "status": "synthesized",
            "provider": self.provider,
            "channel": "voice",
            "audio_id": audio_id,
            "audio_base64": audio_b64,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "raw": raw,
        }

    # ------------------------------------------------------------ STT -------
    async def speech_to_text(
        self,
        audio_data: bytes | str,
        workspace_id: str,
        user_id: str | None = None,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Convert ``audio_data`` (bytes or base64 str) to text."""
        audio_id = new_id("stt")
        _log("speech_to_text", workspace_id, user_id, audio_id=audio_id)

        if api_key and base_url:
            audio_b64 = audio_data if isinstance(audio_data, str) else base64.b64encode(audio_data).decode("ascii")
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(
                    base_url.rstrip("/") + "/transcribe",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"audio": audio_b64},
                )
                response.raise_for_status()
                raw = response.json()
                text = raw.get("text", "")
        else:
            text = "[local speech-to-text placeholder]"
            raw = {"provider": "local"}

        return {
            "status": "transcribed",
            "provider": self.provider,
            "channel": "voice",
            "audio_id": audio_id,
            "text": text,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "raw": raw,
        }

    # ------------------------------------------------------- synthesize ------
    async def synthesize_voice(
        self,
        text: str,
        voice_config: dict[str, Any],
        workspace_id: str,
        user_id: str | None = None,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Synthesize ``text`` with emotion-aware ``voice_config``.

        ``voice_config`` may carry keys such as ``voice_id``, ``emotion``,
        ``speed``, ``pitch`` and ``stability``.
        """
        audio_id = new_id("synth")
        voice_id = voice_config.get("voice_id", "default")
        emotion = voice_config.get("emotion", "neutral")
        _log(
            "synthesize_voice",
            workspace_id,
            user_id,
            voice_id=voice_id,
            emotion=emotion,
            audio_id=audio_id,
        )

        if api_key and base_url:
            async with httpx.AsyncClient(timeout=60) as client:
                response = await client.post(
                    base_url.rstrip("/") + "/synthesize",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"text": text, **voice_config},
                )
                response.raise_for_status()
                raw = response.json()
                audio_b64 = raw.get("audio") or raw.get("audio_base64") or ""
        else:
            audio_b64 = base64.b64encode(b"local-synth-placeholder").decode("ascii")
            raw = {"provider": "local", "voice_id": voice_id, "emotion": emotion}

        return {
            "status": "synthesized",
            "provider": self.provider,
            "channel": "voice",
            "audio_id": audio_id,
            "audio_base64": audio_b64,
            "voice_config": voice_config,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "raw": raw,
        }

    # ----------------------------------------------------------- clone -------
    async def clone_voice(
        self,
        sample_audio: bytes | str,
        workspace_id: str,
        user_id: str | None = None,
        *,
        api_key: str | None = None,
        base_url: str | None = None,
    ) -> dict[str, Any]:
        """Clone a user's voice from ``sample_audio``; return a ``voice_id``."""
        voice_id = new_id("voice")
        _log("clone_voice", workspace_id, user_id, voice_id=voice_id)

        if api_key and base_url:
            sample_b64 = sample_audio if isinstance(sample_audio, str) else base64.b64encode(sample_audio).decode("ascii")
            async with httpx.AsyncClient(timeout=120) as client:
                response = await client.post(
                    base_url.rstrip("/") + "/voices/clone",
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={"audio": sample_b64, "workspace_id": workspace_id},
                )
                response.raise_for_status()
                raw = response.json()
                voice_id = raw.get("voice_id", voice_id)
        else:
            raw = {"provider": "local", "voice_id": voice_id}

        return {
            "status": "cloned",
            "provider": self.provider,
            "channel": "voice",
            "voice_id": voice_id,
            "workspace_id": workspace_id,
            "user_id": user_id,
            "raw": raw,
        }
