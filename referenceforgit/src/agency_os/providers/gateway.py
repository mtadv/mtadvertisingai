from .anthropic import AnthropicProvider
from .gemini import GeminiProvider
from .image_adapter import ImageAdapter
from .openai_compatible import OpenAICompatibleProvider
from .video_adapter import VideoAdapter


class ProviderGateway:
    def __init__(self):
        self.adapters={
            'openai_compatible': OpenAICompatibleProvider(),
            'anthropic': AnthropicProvider(),
            'google': GeminiProvider(),
            'image': ImageAdapter(),
            'video': VideoAdapter(),
        }
    def adapter(self, kind: str):
        if kind not in self.adapters: raise ValueError(f"No adapter registered for provider kind: {kind}")
        return self.adapters[kind]
    async def run(self, kind, **kwargs):
        return await self.adapter(kind).complete(**kwargs)
    async def generate_image(self, kind, **kwargs):
        adapter=self.adapter(kind)
        if not hasattr(adapter,'generate_image'): raise ValueError(f"Provider type '{kind}' does not expose an image-generation adapter")
        return await adapter.generate_image(**kwargs)
    async def submit_video(self, kind, **kwargs):
        adapter=self.adapter(kind)
        if not hasattr(adapter,'submit_video'): raise ValueError(f"Provider type '{kind}' does not expose a video-generation adapter")
        return await adapter.submit_video(**kwargs)
