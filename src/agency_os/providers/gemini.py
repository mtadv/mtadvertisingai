import httpx

from .base import Completion, Provider


class GeminiProvider(Provider):
    async def complete(self, *, api_key, model, system, user, base_url=None):
        root=(base_url or 'https://generativelanguage.googleapis.com').rstrip('/')
        url=f"{root}/v1beta/models/{model}:generateContent?key={api_key}"
        async with httpx.AsyncClient(timeout=120) as client:
            r=await client.post(url,json={'systemInstruction':{'parts':[{'text':system}]},'contents':[{'role':'user','parts':[{'text':user}]}]})
            r.raise_for_status(); data=r.json()
        parts=data.get('candidates',[{}])[0].get('content',{}).get('parts',[])
        return Completion(text='\n'.join(p.get('text','') for p in parts),provider='google',model=model,usage=data.get('usageMetadata'))
