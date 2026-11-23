"""Image generation adapter for the BYO-key gateway.

Provider-agnostic: works with *any* OpenAI-compatible image endpoint
(OpenAI, OpenRouter, NVIDIA NIM, local LLMs, ...). The provider key and base
URL are supplied by the caller (BYO-key model) -- no secrets are hardcoded here.

The adapter returns a plain dict (``status``/``provider``/``model``/``asset``/
``raw``) so that ``api.py``'s ``/media/images`` handler can consume it without
change. ``Completion``-style metadata (provider, model, usage) is carried inside
the dict.
"""

from __future__ import annotations

from typing import Any, Optional

import httpx

from .base import Completion


class ImageAdapter:
    """OpenAI-compatible image generation adapter.

    POSTs to ``{base_url}/images/generations`` (configurable via ``path``) and
    extracts the first generated image URL from the response.
    """

    provider = "openai_compatible"

    async def generate_image(
        self,
        *,
        api_key: str,
        model: str,
        prompt: str,
        base_url: Optional[str] = None,
        size: Optional[str] = None,
        options: Optional[dict[str, Any]] = None,
        path: str = "/images/generations",
        **kwargs: Any,
    ) -> dict[str, Any]:
        """Generate an image and return a media result dict.

        Returns
        -------
        dict with ``status``, ``provider``, ``model``, ``asset`` (the image
        URL/b64), ``usage`` and ``raw`` provider response.
        """
        if not base_url:
            raise ValueError("base_url is required for an OpenAI-compatible image provider")

        payload: dict[str, Any] = {"model": model, "prompt": prompt, **(options or {})}
        if size:
            payload["size"] = size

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
        image_url = asset.get("url") or asset.get("b64_json")
        if not image_url:
            raise ValueError("Image provider returned no image URL or b64_json")

        return {
            "status": "completed",
            "provider": self.provider,
            "model": model,
            "asset": image_url,
            "usage": data.get("usage"),
            "raw": data,
        }
