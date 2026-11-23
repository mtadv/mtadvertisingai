"""Video generation adapter for the BYO-key gateway.

Provider-agnostic: works with *any* OpenAI-compatible video endpoint
(OpenAI, OpenRouter, NVIDIA NIM, local LLMs, ...). The provider key and base
URL are supplied by the caller (BYO-key model) -- no secrets are hardcoded here.

Video submission is asynchronous: the adapter submits the request and returns
``status='submitted'`` plus an ``external_job_id`` when the provider acknowledges
the job. If the provider immediately returns an asset URL, status is upgraded to
``'completed'``.

The adapter returns a plain dict (``status``/``provider``/``model``/
``external_job_id``/``asset``/``raw``) so that ``api.py``'s ``/media/videos``
handler can consume it without change.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

from .base import Completion


class VideoAdapter:
    """OpenAI-compatible video submission adapter.

    POSTs to ``{base_url}/videos`` (configurable via ``path``) and returns an
    external job reference for downstream polling/webhook handling.
    """

    provider = "openai_compatible"

    async def submit_video(
        self,
        *,
        api_key: str,
        model: str,
        prompt: str,
        base_url: Optional[str] = None,
        duration_seconds: Optional[int] = None,
        options: Optional[dict[str, Any]] = None,
        path: str = "/videos",
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Submit a video generation job and return a media result dict.

        Returns
        -------
        dict with ``status`` ('submitted' or 'completed'), ``provider``,
        ``model``, ``external_job_id``, ``asset`` and ``raw`` provider response.
        """
        if not base_url:
            raise ValueError("base_url is required for an OpenAI-compatible video provider")

        payload: dict[str, Any] = {"model": model, "prompt": prompt, **(options or {})}
        if duration_seconds:
            payload["duration"] = duration_seconds

        url = base_url.rstrip("/") + path
        async with httpx.AsyncClient(timeout=180) as client:
            response = await client.post(
                url,
                headers={
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            response.raise_for_status()
            data = response.json()

        asset = (data.get("data") or [{}])[0]
        external_id = data.get("id") or asset.get("id")
        image_url = asset.get("url") or data.get("url")
        status = "completed" if image_url else "submitted"

        return {
            "status": status,
            "provider": self.provider,
            "model": model,
            "external_job_id": external_id,
            "asset": asset,
            "raw": data,
        }
