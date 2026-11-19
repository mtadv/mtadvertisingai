from __future__ import annotations

import json
from typing import Optional
from fastapi import FastAPI, HTTPException, Depends
from .models import TaskRequest, ProviderKeyRequest, MediaGenerationRequest, ApprovalRequest, ClientRequest, ClientUpdateRequest, new_id
from .registry import Registry
from .storage import Store
from .security import SecretVault, AuthManager, get_current_user, workspace_isolation
from .orchestration.runtime import AgentRuntime
from .print_production.specs import PrintSpec, preflight_report, adapt_aspect_ratio
from .orchestration.mesh import AgentMesh
from fastapi.responses import HTMLResponse, FileResponse
from pathlib import Path

app=FastAPI(title='AI Advertising Agency OS',version='0.1.0',description='Starter API for a provider-independent full-service advertising agency.')
registry=Registry(); store=Store(); runtime=AgentRuntime(registry,store); mesh=AgentMesh(registry,store)

async def get_workspace(user: dict = Depends(get_current_user)):
    return workspace_isolation(user)

@app.get('/health')
def health(): return {'status':'ok','agents':len(registry.agents),'departments':len({a['department'] for a in registry.agents})}

@app.post('/auth/token')
def login(workspace_id: str = 'default', user_id: str = 'admin'):
    # Simplified for the current transition: in a real production state,
    # we would verify credentials against the DB.
    token = AuthManager.create_access_token({"sub": user_id, "workspace_id": workspace_id})
    return {"access_token": token, "token_type": "bearer"}

@app.get('/agents')
def agents(department: Optional[str]=None): return registry.list_agents(department)

@app.get('/agents/{role_id}')
def agent(role_id: str):
    try: return registry.get_agent(role_id)
    except KeyError as e: raise HTTPException(404,str(e))

@app.get('/skills')
def skills(): return registry.skills

@app.get('/clients')
async def clients(workspace_id: str = 'default', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    return await store.list_clients(ws)

@app.post('/clients/{client_id}')
async def create_client(client_id: str, req: ClientRequest, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, req.workspace_id)
    item = await store.save_client({'id':client_id, 'workspace_id':ws, 'name':req.name, 'brand_context':req.brand_context})
    await store.event(ws, 'user', 'client.context.created', {'client_id':client_id, 'version':item['version']})
    return item

@app.get('/clients/{client_id}')
async def get_client(client_id: str, workspace_id: str='default', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    item = await store.get_client(ws, client_id)
    if not item: raise HTTPException(404, 'Client not found in workspace')
    return item

@app.put('/clients/{client_id}')
async def update_client(client_id: str, req: ClientUpdateRequest, workspace_id: str='default', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    current = await store.get_client(ws, client_id)
    if not current: raise HTTPException(404, 'Client not found in workspace')
    item = await store.save_client({'id':client_id, 'workspace_id':ws, 'name':req.name or current['name'], 'brand_context':req.brand_context if req.brand_context is not None else current['brand_context']})
    await store.event(ws, 'user', 'client.context.updated', {'client_id':client_id, 'version':item['version']})
    return item

@app.get('/clients/{client_id}/versions')
async def client_versions(client_id: str, workspace_id: str='default', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    if not await store.get_client(ws, client_id): raise HTTPException(404, 'Client not found in workspace')
    return await store.list_client_versions(ws, client_id)

@app.post('/providers/credentials')
async def save_provider(req: ProviderKeyRequest, workspace_id: str='default', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    try: encrypted=SecretVault().encrypt(req.api_key)
    except Exception as e: raise HTTPException(500,str(e))
    await store.save_provider(ws,req.provider_id,encrypted,req.base_url,req.default_model)
    capabilities=sorted(set(req.capabilities) | {'text'})
    await store.save_provider_profile(ws,req.provider_id,req.provider_kind,capabilities,req.generation_config)
    await store.event(ws,'workspace_admin','provider.credential.saved',{'provider_id':req.provider_id,'provider_kind':req.provider_kind,'capabilities':capabilities,'base_url':req.base_url,'key_redacted':True})
    return {'saved':True,'provider_id':req.provider_id,'workspace_id':ws,'provider_kind':req.provider_kind,'capabilities':capabilities,'secret_returned':False}

@app.get('/providers')
async def providers(workspace_id: str='default', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    return await store.list_provider_profiles(ws)

async def _generation_context(req: MediaGenerationRequest, modality: str):
    credential=await store.get_provider(req.workspace_id,req.provider_id)
    if not credential: raise HTTPException(400, f"No API key is configured for '{req.provider_id}' in this workspace")
    profile=await store.get_provider_profile(req.workspace_id,req.provider_id)
    if modality not in profile['capabilities']:
        raise HTTPException(400, f"Provider '{req.provider_id}' is not configured for {modality}. Update its capabilities when saving the key.")
    try: api_key=SecretVault().decrypt(credential['encrypted_key'])
    except Exception as exc: raise HTTPException(500, str(exc))
    return credential, profile, api_key

def _configured_path(profile, key, default):
    path=profile['generation_config'].get(key,default)
    if not isinstance(path,str) or not path.startswith('/') or '://' in path:
        raise HTTPException(400, f"Invalid {key}; use an endpoint path beginning with '/'.")
    return path

@app.post('/media/images')
async def generate_image(req: MediaGenerationRequest, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, req.workspace_id)
    # Override req.workspace_id to use the isolated one
    req.workspace_id = ws
    credential,profile,api_key=await _generation_context(req,'image')
    model=req.model or credential.get('default_model')
    if not model: raise HTTPException(400,'A model is required for image generation')
    job={'id':new_id('media'),'workspace_id':ws,'client_id':req.client_id,'workflow_id':req.workflow_id,'task_id':req.task_id,'provider_id':req.provider_id,'modality':'image','prompt':req.prompt,'request':req.model_dump(exclude={'workflow_id','task_id','client_id','workspace_id'}),'status':'running'}
    await store.create_media_job(job); await store.event(ws,'media_studio','image.generation.started',{'job_id':job['id'],'provider_id':req.provider_id,'workflow_id':req.workflow_id})
    try:
        result=await runtime.gateway.generate_image(profile['provider_kind'],api_key=api_key,model=model,prompt=req.prompt,base_url=credential.get('base_url'),size=req.size,options=req.options,path=_configured_path(profile,'image_path','/images/generations'))
    except Exception as exc:
        await store.update_media_job(job['id'],'failed',{'error':str(exc)}); await store.event(ws,'media_studio','image.generation.failed',{'job_id':job['id'],'error':str(exc)}); raise HTTPException(502,str(exc))
    await store.update_media_job(job['id'],'completed',result)
    artifact={'id':new_id('asset'),'workspace_id':ws,'client_id':req.client_id,'workflow_id':req.workflow_id,'task_id':req.task_id,'kind':'generated_image','title':'Generated image','content':{'job_id':job['id'],'provider_id':req.provider_id,'model':model,'asset':result['asset'],'status':'generated_not_approved'}}
    await store.save_artifact(artifact); await store.event(ws,'media_studio','image.generation.completed',{'job_id':job['id'],'artifact_id':artifact['id'],'workflow_id':req.workflow_id})
    return {'job_id':job['id'],'artifact_id':artifact['id'],'status':'completed','result':result}

@app.post('/media/videos')
async def generate_video(req: MediaGenerationRequest, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, req.workspace_id)
    req.workspace_id = ws
    credential,profile,api_key=await _generation_context(req,'video')
    model=req.model or credential.get('default_model')
    if not model: raise HTTPException(400,'A model is required for video generation')
    job={'id':new_id('media'),'workspace_id':ws,'client_id':req.client_id,'workflow_id':req.workflow_id,'task_id':req.task_id,'provider_id':req.provider_id,'modality':'video','prompt':req.prompt,'request':req.model_dump(exclude={'workflow_id','task_id','client_id','workspace_id'}),'status':'running'}
    await store.create_media_job(job); await store.event(ws,'media_studio','video.generation.started',{'job_id':job['id'],'provider_id':req.provider_id,'workflow_id':req.workflow_id})
    try:
        result=await runtime.gateway.submit_video(profile['provider_kind'],api_key=api_key,model=model,prompt=req.prompt,base_url=credential.get('base_url'),duration_seconds=req.duration_seconds,options=req.options,path=_configured_path(profile,'video_submit_path','/videos'))
    except Exception as exc:
        await store.update_media_job(job['id'],'failed',{'error':str(exc)}); await store.event(ws,'media_studio','video.generation.failed',{'job_id':job['id'],'error':str(exc)}); raise HTTPException(502,str(exc))
    await store.update_media_job(job['id'],result['status'],result,result.get('external_job_id'))
    if result['status']=='completed':
        artifact={'id':new_id('asset'),'workspace_id':ws,'client_id':req.client_id,'workflow_id':req.workflow_id,'task_id':req.task_id,'kind':'generated_video','title':'Generated video','content':{'job_id':job['id'],'provider_id':req.provider_id,'model':model,'asset':result['asset'],'status':'generated_not_approved'}}
        await store.save_artifact(artifact)
    await store.event(ws,'media_studio','video.generation.submitted',{'job_id':job['id'],'status':result['status'],'workflow_id':req.workflow_id})
    return {'job_id':job['id'],'status':result['status'],'result':result}

@app.get('/media/jobs')
async def media_jobs(workspace_id: str='default', workflow_id: Optional[str]=None, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    return await store.list_media_jobs(ws,workflow_id)

@app.post('/tasks')
async def create_task(req: TaskRequest, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, req.workspace_id)
    try: role=registry.get_agent(req.role_id)
    except KeyError as e: raise HTTPException(404,str(e))
    task={'id':new_id('task'),'workspace_id':ws,'client_id':req.client_id,'role_id':req.role_id,'objective':req.objective,'context':{**req.context,'constraints':req.constraints,'deliverable_schema':req.deliverable_schema,'acceptance_criteria':req.acceptance_criteria,'dependencies':req.dependencies,'owner':req.owner or req.role_id,'deadline':req.deadline}}
    await store.create_task(task); await store.event(ws,'user','task.created',{'task_id':task['id'],'role_id':role['id']})
    return {'task_id':task['id'],'status':'queued','assigned_role':role['role']}

@app.post('/tasks/{task_id}/run')
async def run_task(task_id: str, provider_id: Optional[str]=None, model: Optional[str]=None, user: dict = Depends(get_current_user)):
    try: return await runtime.execute(task_id,provider_id,model)
    except KeyError as e: raise HTTPException(404,str(e))
    except Exception as e: raise HTTPException(502,str(e))

@app.post('/workflows/campaign')
async def plan_campaign(workspace_id: str='default',client_id: str='default',brief: str='', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    if not brief: raise HTTPException(400, 'brief is required')
    try: return await mesh.create_campaign(ws, client_id, brief)
    except ValueError as e: raise HTTPException(400, str(e))

@app.post('/tasks/{task_id}/request-approval')
async def request_approval(task_id: str, action: str, requested_by: str='agent', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user)
    if not await store.get_task(task_id): raise HTTPException(404,'Task not found')
    approval={'id':new_id('approval'),'task_id':task_id,'action':action,'requested_by':requested_by}
    await store.create_approval(approval); await store.event(ws,requested_by,'approval.requested',approval)
    return {'approval_id':approval['id'],'status':'pending','action':action}

@app.post('/approvals/{approval_id}/decision')
async def decide(approval_id: str, req: ApprovalRequest, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user)
    status='approved' if req.decision=='approve' else 'rejected'
    approval = await store.decide_approval(approval_id,req.approved_by,status,req.note)
    if not approval: raise HTTPException(409, 'Approval is missing or was already decided')

    workflow_id = approval.get('workflow_id')
    if workflow_id:
        workflow = await store.get_workflow(workflow_id)
        if workflow:
            actual_ws = workflow['workspace_id']
            await store.update_workflow(workflow_id, 'client_approved' if status=='approved' else 'revision_requested', {
                'approval_id':approval_id, 'decision':status, 'note':req.note,
                'next_step':'Prepare an authorized execution request; external execution remains unavailable until a live connector is implemented.' if status=='approved' else 'Revise the campaign or create a new revision workflow.'
            })
    await store.event(ws,req.approved_by,'approval.decided',{'approval_id':approval_id,'status':status,'note':req.note})
    return {'approval_id':approval_id,'status':status,'workflow_id':workflow_id}

@app.post('/print/preflight')
def print_preflight(payload: dict):
    try:
        spec=PrintSpec(**payload.get('spec',{}))
        return preflight_report(spec,**payload.get('checks',{}))
    except Exception as e: raise HTTPException(400,str(e))

@app.post('/print/adapt-ratio')
def print_adapt_ratio(payload: dict):
    try: return adapt_aspect_ratio(**payload)
    except Exception as e: raise HTTPException(400,str(e))


@app.get('/departments')
async def departments(user: dict = Depends(get_current_user)):
    # Departments are global in the current registry, but we restrict access to the API
    grouped={}
    for a in registry.agents: grouped.setdefault(a['department'],[]).append({'id':a['id'],'role':a['role']})
    return [{'department':k,'agent_count':len(v),'agents':v} for k,v in grouped.items()]

@app.get('/connectors/catalog')
async def connector_catalog(user: dict = Depends(get_current_user)):
    return json.loads((Path(__file__).resolve().parents[2]/'data'/'connectors.json').read_text())

@app.post('/connections')
async def save_connection(payload: dict, workspace_id: str='default', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    if not payload.get('connector_id'): raise HTTPException(400,'connector_id required')
    item={'id':new_id('conn'),'workspace_id':ws,'connector_id':payload['connector_id'],'display_name':payload.get('display_name',payload['connector_id']),'status':'configured_not_verified','config':payload.get('config',{})}
    await store.save_connection(item); await store.event(ws,'workspace_admin','connection.configured',{'connector_id':item['connector_id'],'status':item['status']})
    return {'connection_id':item['id'],'status':item['status'],'note':'Configuration saved only. This connector is not live until its adapter is implemented and a real account smoke test succeeds.'}

@app.get('/connections')
async def list_connections(workspace_id: str='default', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    return await store.list_connections(ws)

@app.post('/workflows/campaign/create')
async def create_full_campaign(payload: dict, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, payload.get('workspace_id','default'))
    if not payload.get('brief'): raise HTTPException(400,'brief is required')
    try: return await mesh.create_campaign(ws,payload.get('client_id','default'),payload['brief'])
    except ValueError as e: raise HTTPException(400,str(e))

@app.post('/workflows/{workflow_id}/run')
async def run_full_campaign(workflow_id: str, provider_id: Optional[str]=None, model: Optional[str]=None, user: dict = Depends(get_current_user)):
    # Runtime and Mesh are currently using the async store, we must ensure the user has access to the workflow's workspace
    workflow = await store.get_workflow(workflow_id)
    if not workflow: raise HTTPException(404, 'Workflow not found')
    workspace_isolation(user, workflow['workspace_id'])
    try: return await mesh.run_campaign(workflow_id,provider_id,model)
    except KeyError as e: raise HTTPException(404,str(e))
    except Exception as e: raise HTTPException(502,str(e))

@app.get('/workflows/{workflow_id}')
async def get_workflow(workflow_id: str, user: dict = Depends(get_current_user)):
    result=await store.get_workflow(workflow_id)
    if not result: raise HTTPException(404,'Workflow not found')
    workspace_isolation(user, result['workspace_id'])
    result['pending_approval']=await store.pending_workflow_approval(workflow_id)
    return result

@app.get('/workflows')
async def workflows(workspace_id: str='default', user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    return await store.list_workflows(ws)

@app.get('/events')
async def events(workspace_id: str='default', workflow_id: Optional[str]=None, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    return await store.list_events(ws,workflow_id)

@app.get('/messages')
async def messages(workspace_id: str='default', workflow_id: Optional[str]=None, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    return await store.list_messages(ws,workflow_id)

@app.post('/messages')
async def send_agent_message(payload: dict, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, payload.get('workspace_id','default'))
    required=['workspace_id','from_role','to_role','subject','body']
    if any(k not in payload for k in required): raise HTTPException(400,'Missing required message fields')
    for rid in (payload['from_role'],payload['to_role']):
        try: registry.get_agent(rid)
        except KeyError as e: raise HTTPException(404,str(e))
    item={'id':new_id('msg'),**payload, 'workspace_id': ws}; await store.send_message(item); await store.event(ws,payload['from_role'],'agent.message.sent',{'to_role':payload['to_role'],'subject':payload['subject']})
    return {'message_id':item['id'],'status':'delivered_to_internal_inbox'}

@app.get('/artifacts')
async def artifacts(workspace_id: str='default', workflow_id: Optional[str]=None, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, workspace_id)
    return await store.list_artifacts(ws,workflow_id)

@app.post('/artifacts')
async def create_artifact(payload: dict, user: dict = Depends(get_current_user)):
    ws = workspace_isolation(user, payload.get('workspace_id','default'))
    if not all(payload.get(k) for k in ('workspace_id','kind','title')) or 'content' not in payload: raise HTTPException(400,'workspace_id, kind, title and content required')
    item={'id':new_id('asset'),**payload, 'workspace_id': ws}; await store.save_artifact(item); await store.event(ws,'user','artifact.created',{'artifact_id':item['id'],'kind':item['kind']})
    return {'artifact_id':item['id'],'status':'saved'}

@app.get('/',response_class=HTMLResponse)
def dashboard():
    page=Path(__file__).resolve().parents[2]/'web'/'index.html'
    return page.read_text()

@app.get('/mtlogo.png', include_in_schema=False)
def logo():
    return FileResponse(Path(__file__).resolve().parents[2]/'mtlogo.png')
