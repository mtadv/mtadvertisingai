from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class Completion:
    text: str
    provider: str
    model: str
    usage: dict | None = None

class Provider(ABC):
    @abstractmethod
    async def complete(self, *, api_key: str, model: str, system: str, user: str, base_url: str | None=None) -> Completion: ...
