from __future__ import annotations

import json
from ..models import new_id
from ..security import SecretVault
from ..config import DEFAULT_PROVIDER, DEFAULT_MODEL
from ..providers.gateway import ProviderGateway

# Human-readable, cross-department campaign operating sequence. Each output is injected into downstream context.
CAMPAIGN_STEPS = [
 ('agent_03','Account Director','Translate the brief into scope, questions, success criteria and client risks',[]),
 ('agent_10','Research Director','Set the research plan, evidence standards and research questions',[0]),
 ('agent_11','Market Research Agent','Research category, market, audience and demand signals',[1]),
 ('agent_12','Competitor Intelligence Agent','Map competitor positioning, campaigns, offers and whitespace',[1]),
 ('agent_13','Consumer Insights Agent','Develop evidence-backed audience tensions, needs and motivations',[2,3]),
 ('agent_06','Strategy Director','Synthesize research into the strategic direction and positioning',[4]),
 ('agent_07','Brand Strategist','Define brand platform, proposition, message architecture and tone',[5]),
 ('agent_09','Marketing Planner','Set channel roles, funnel plan, objectives, KPIs and measurement approach',[5]),
 ('agent_14','Executive Creative Director','Create campaign territories and select a creative direction',[6,7]),
 ('agent_16','Art Director','Translate the selected direction into visual system and art direction',[8]),
 ('agent_17','Copywriter','Create campaign copy, headlines, scripts and channel variants',[8]),
 ('agent_20','Executive Producer','Build production approach, asset list, schedule, dependencies and estimates',[9,10]),
 ('agent_23','Graphic Designer','Create design specifications and production-ready design briefs',[9,10]),
 ('agent_28','Print Production Manager','Create print/OOH adaptation and supplier-specification plan',[12]),
 ('agent_32','Media Director','Set media strategy, channel mix, budget logic and flighting',[7,8]),
 ('agent_33','Media Planner','Build channel plan, audience, placements, budget and pacing',[14]),
 ('agent_43','Social Media Director','Set social channel strategy, content pillars and community approach',[7,8]),
 ('agent_45','Content Strategist','Build editorial calendar and platform-native content plan',[16,10]),
 ('agent_36','Digital Marketing Director','Set performance marketing plan, conversion architecture and test plan',[7,14]),
 ('agent_63','Analytics Director','Define tracking, dashboard, attribution assumptions and reporting cadence',[7,14,18]),
 ('agent_19','Creative Quality Controller','Review creative consistency, brief compliance, claims and quality',[10,11,17]),
 ('agent_69','Quality & Compliance Director','Run final cross-discipline risk, compliance and deliverable review',[19,20]),
 ('agent_01','Managing Director','Consolidate recommendation, decisions required and client-ready executive summary',[21]),
]

class AgentMesh:
    def __init__(self, registry, store, gateway=None):
        self.registry=registry; self.store=store; self.gateway=gateway or ProviderGateway()
    async def create_campaign(self, workspace_id, client_id, brief):
        client = await self.store.get_client(workspace_id, client_id)
        if not client:
            raise ValueError('Create the client workspace first; every campaign must have shared client context.')
        plan=[]
        for i,(rid,name,obj,deps) in enumerate(CAMPAIGN_STEPS):
            plan.append({'id':new_id('step'),'role_id':rid,'role':name,'objective':obj,'depends_on':[CAMPAIGN_STEPS[d][0] for d in deps]})
        wf={'id':new_id('wf'),'workspace_id':workspace_id,'client_id':client_id,'name':'Integrated campaign delivery','brief':brief,'plan':plan,'client_context':{'name':client['name'],'version':client['version'],'brand_context':client['brand_context']}}
        await self.store.create_workflow(wf); await self.store.event(workspace_id,'managing_director','workflow.created',{'workflow_id':wf['id'],'steps':len(plan)})
        return await self.store.get_workflow(wf['id'])
    async def run_campaign(self, workflow_id, provider_id=None, model=None, stop_on_review=True):
        wf=await self.store.get_workflow(workflow_id)
        if not wf: raise KeyError('Workflow not found')
        if wf['status'] in ('awaiting_client_approval', 'client_approved', 'revision_requested', 'completed'):
            return {'workflow_id':workflow_id, 'status':wf['status'], 'approval':await self.store.pending_workflow_approval(workflow_id), 'message':'This workflow is at a human decision boundary; no duplicate agent run was started.'}
        workspace=wf['workspace_id']; provider_id=provider_id or DEFAULT_PROVIDER
        credential=await self.store.get_provider(workspace,provider_id)
        if not credential: raise RuntimeError(f"Connect provider '{provider_id}' to workspace '{workspace}' first")
        api_key=SecretVault().decrypt(credential['encrypted_key'])
        kind=(await self.store.get_provider_profile(workspace,provider_id))['provider_kind']
        chosen_model=model or credential.get('default_model') or DEFAULT_MODEL
        completed={step['role_id']:step['result'] for step in wf['steps'] if step['status']=='completed' and step['result']}; results=[]
        await self.store.update_workflow(workflow_id,'running')
        try:
            for step in wf['steps']:
                if step['status']=='completed':
                    continue
                # Dependency gate: all predecessor role IDs must already have completed.
                unmet=[d for d in step['depends_on'] if d not in completed]
                if unmet:
                    await self.store.update_step(step['id'],'blocked',result={'unmet_dependencies':unmet}); continue
                role=self.registry.get_agent(step['role_id'])
                upstream={rid:completed[rid] for rid in step['depends_on']}
                payload={'workflow_id':workflow_id,'client_id':wf['client_id'],'client_workspace':wf['client_context'],'original_client_brief':wf['brief'],'objective':step['objective'],'upstream_handoffs':upstream,'expected_deliverables':role.get('deliverables',[]),'quality_criteria':role.get('quality_criteria',[]),'guardrails':role.get('guardrails',[]),'available_playbooks':self.registry.playbooks_for(role['id']),'instructions':'Work as this department specialist. Do not invent market facts or sources. Label assumptions, unknowns and recommendations. Return a JSON object with deliverable, assumptions, evidence, risks, handoff_requirements and quality_checks. Evidence items must state source, date, confidence and methodology; if unavailable, say so. If channel playbooks are supplied, select the appropriate one and produce a draft only: publishing, DMs and external contact require approval.'}
                task_id=new_id('task')
                task={'id':task_id,'workspace_id':workspace,'client_id':wf['client_id'],'role_id':step['role_id'],'objective':step['objective'],'context':payload}
                await self.store.create_task(task); await self.store.update_step(step['id'],'running',task_id)
                await self.store.send_message({'id':new_id('msg'),'workspace_id':workspace,'workflow_id':workflow_id,'from_role':'agent_01','to_role':step['role_id'],'message_type':'assignment','subject':step['objective'],'body':payload})
                await self.store.event(workspace,'agent_mesh','agent.handoff.sent',{'workflow_id':workflow_id,'from':'agent_01','to':step['role_id'],'task_id':task_id})
                await self.store.update_task(task_id,'running')
                try:
                    response=await self.gateway.run(kind,api_key=api_key,model=chosen_model,system=role['system_prompt'],user=json.dumps(payload,ensure_ascii=False),base_url=credential.get('base_url'))
                    output={'text':response.text,'structured':self._structured_deliverable(response.text),'provider':response.provider,'model':response.model,'usage':response.usage,'role_id':step['role_id'],'role':role['role']}
                    await self.store.update_task(task_id,'completed',output); await self.store.update_step(step['id'],'completed',task_id,output)
                    completed[step['role_id']]=output; results.append({'role_id':step['role_id'],'role':role['role'],'task_id':task_id,'status':'completed','result':output})
                    # Explicit agent-to-agent result handoff to every direct downstream recipient.
                    recipients=[x['role_id'] for x in wf['steps'] if step['role_id'] in x['depends_on']]
                    for recipient in recipients:
                        await self.store.send_message({'id':new_id('msg'),'workspace_id':workspace,'workflow_id':workflow_id,'from_role':step['role_id'],'to_role':recipient,'message_type':'deliverable_handoff','subject':f"Handoff: {role['role']}",'body':output})
                    await self.store.event(workspace,step['role_id'],'agent.deliverable.completed',{'workflow_id':workflow_id,'task_id':task_id,'recipients':recipients})
                except Exception as exc:
                    await self.store.update_task(task_id,'failed',{'error':str(exc)}); await self.store.update_step(step['id'],'failed',task_id,{'error':str(exc)})
                    await self.store.update_workflow(workflow_id,'failed',{'failed_role':step['role_id'],'error':str(exc),'completed_steps':len(completed)})
                    raise
            final_status='awaiting_client_approval' if len(completed)==len(wf['steps']) else 'needs_attention'
            final_wf=await self.store.get_workflow(workflow_id)
            summary={'completed_steps':len(completed),'total_steps':len(wf['steps']),'results':results,'blocked_steps':[s['role_id'] for s in final_wf['steps'] if s['status']=='blocked']}
            await self.store.update_workflow(workflow_id,final_status,summary)
            approval=None
            if final_status=='awaiting_client_approval':
                approval={'id':new_id('approval'),'workflow_id':workflow_id,'action':'client_approval.final_campaign_package','requested_by':'agent_01'}
                await self.store.create_approval(approval)
                await self.store.event(workspace,'agent_01','approval.requested',{'workflow_id':workflow_id,'approval_id':approval['id'],'action':approval['action']})
            await self.store.event(workspace,'agent_mesh','workflow.finished',{'workflow_id':workflow_id,'status':final_status,'completed_steps':len(completed)})
            return {'workflow_id':workflow_id,'status':final_status,'approval':approval,**summary}
        except Exception:
            raise

    @staticmethod
    def _structured_deliverable(text):
        """Keep raw output, but expose whether it met the handoff contract."""
        candidate=text.strip()
        if candidate.startswith('```'):
            candidate=candidate.split('\n',1)[1] if '\n' in candidate else candidate
            candidate=candidate.rsplit('```',1)[0].strip()
        try:
            data=json.loads(candidate)
        except (TypeError, json.JSONDecodeError):
            return {'status':'needs_internal_review','issues':['Model response was not valid JSON; review before treating it as a structured handoff.']}
        required={'deliverable','assumptions','evidence','risks','handoff_requirements','quality_checks'}
        missing=sorted(required-set(data)) if isinstance(data,dict) else sorted(required)
        return {'status':'ready_for_internal_review' if not missing else 'needs_internal_review','data':data if isinstance(data,dict) else {},'issues':[] if not missing else [f'Missing required handoff fields: {", ".join(missing)}']}
