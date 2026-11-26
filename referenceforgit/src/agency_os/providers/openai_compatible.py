import httpx

from .base import Completion, Provider


class OpenAICompatibleProvider(Provider):
    async def complete(self, *, api_key, model, system, user, base_url=None):
        if not base_url: raise ValueError("base_url is required for OpenAI-compatible provider")
        url=base_url.rstrip('/') + '/chat/completions'
        async with httpx.AsyncClient(timeout=120) as client:
            r=await client.post(url,headers={"Authorization":f"Bearer {api_key}","Content-Type":"application/json"},json={"model":model,"messages":[{"role":"system","content":system},{"role":"user","content":user}]})
            r.raise_for_status(); data=r.json()
        return Completion(text=data['choices'][0]['message']['content'],provider='openai_compatible',model=model,usage=data.get('usage'))

    async def generate_image(self, *, api_key, model, prompt, base_url=None, size=None, options=None, path='/images/generations'):
        if not base_url: raise ValueError('base_url is required for an OpenAI-compatible image provider')
        payload={'model':model,'prompt':prompt,**(options or {})}
        if size: payload['size']=size
        async with httpx.AsyncClient(timeout=180) as client:
            response=await client.post(base_url.rstrip('/')+path,headers={'Authorization':f'Bearer {api_key}','Content-Type':'application/json'},json=payload)
            response.raise_for_status(); data=response.json()
        asset=(data.get('data') or [{}])[0]
        return {'status':'completed','provider':'openai_compatible','model':model,'asset':asset,'raw':data}

    async def submit_video(self, *, api_key, model, prompt, base_url=None, duration_seconds=None, options=None, path='/videos'):
        if not base_url: raise ValueError('base_url is required for an OpenAI-compatible video provider')
        payload={'model':model,'prompt':prompt,**(options or {})}
        if duration_seconds: payload['duration']=duration_seconds
        async with httpx.AsyncClient(timeout=180) as client:
            response=await client.post(base_url.rstrip('/')+path,headers={'Authorization':f'Bearer {api_key}','Content-Type':'application/json'},json=payload)
            response.raise_for_status(); data=response.json()
        external_id=data.get('id') or (data.get('data') or [{}])[0].get('id')
        asset=(data.get('data') or [{}])[0]
        status='completed' if asset.get('url') or data.get('url') else 'submitted'
        return {'status':status,'provider':'openai_compatible','model':model,'external_job_id':external_id,'asset':asset,'raw':data}
