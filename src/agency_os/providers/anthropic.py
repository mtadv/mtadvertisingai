import httpx

from .base import Completion, Provider


class AnthropicProvider(Provider):
    async def complete(self, *, api_key, model, system, user, base_url=None):
        root=(base_url or 'https://api.anthropic.com').rstrip('/')
        async with httpx.AsyncClient(timeout=120) as client:
            r=await client.post(root+'/v1/messages',headers={'x-api-key':api_key,'anthropic-version':'2023-06-01','content-type':'application/json'},json={'model':model,'max_tokens':4096,'system':system,'messages':[{'role':'user','content':user}]})
            r.raise_for_status(); data=r.json()
        text='\n'.join(x.get('text','') for x in data.get('content',[]) if x.get('type')=='text')
        return Completion(text=text,provider='anthropic',model=model,usage=data.get('usage'))
