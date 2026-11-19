from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Optional

@dataclass
class Completion:
    text: str
    provider: str
    model: str
    usage: Optional[dict] = None

class Provider(ABC):
    @abstractmethod
    async def complete(self, *, api_key: str, model: str, system: str, user: str, base_url: Optional[str]=None) -> Completion: ...
