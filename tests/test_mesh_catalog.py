import json
import asyncio
from pathlib import Path
from cryptography.fernet import Fernet
from agency_os.registry import Registry
from agency_os.orchestration.mesh import CAMPAIGN_STEPS
from agency_os.orchestration.mesh import AgentMesh
from agency_os.storage import Store
from agency_os.security import SecretVault
from agency_os.providers.base import Completion
import agency_os.security as security

def test_campaign_steps_reference_real_roles():
    r=Registry()
    assert len(CAMPAIGN_STEPS)>=20
    assert all(step[0] in r.by_id for step in CAMPAIGN_STEPS)

def test_workflow_and_messages_persist(tmp_path):
    async def main():
        s=Store(str(tmp_path/'db.sqlite'))
        plan=[{'id':'s1','role_id':'agent_01','objective':'lead','depends_on':[]}]
        await s.create_workflow({'id':'wf1','workspace_id':'w','client_id':'c','name':'test','brief':'brief','plan':plan})
        w=await s.get_workflow('wf1'); assert w['steps'][0]['role_id']=='agent_01'
        await s.send_message({'id':'m1','workspace_id':'w','workflow_id':'wf1','from_role':'agent_01','to_role':'agent_02','subject':'handoff','body':{'x':1}})
        assert (await s.list_messages('w','wf1'))[0]['body']=={'x':1}
    asyncio.run(main())

def test_client_context_is_versioned_and_snapshotted_into_workflow(tmp_path):
    async def main():
        s=Store(str(tmp_path/'db.sqlite'))
        await s.save_client({'id':'c1','workspace_id':'w','name':'Acme','brand_context':{'approved_claims':['Fast delivery']}})
        await s.save_client({'id':'c1','workspace_id':'w','name':'Acme','brand_context':{'approved_claims':['Fast delivery'], 'audience':'Families'}})
        client=await s.get_client('w','c1')
        assert client['version']==2
        assert len(await s.list_client_versions('w','c1'))==2
        assert (await s.save_client({'id':'c1','workspace_id':'w','name':'Acme','brand_context':client['brand_context']}))['version']==2
        workflow=await AgentMesh(Registry(),s).create_campaign('w','c1','Launch our new service')
        assert workflow['client_context']['version']==2
        assert workflow['client_context']['brand_context']['audience']=='Families'
    asyncio.run(main())

def test_structured_handoff_contract_is_explicit():
    good='{"deliverable":{},"assumptions":[],"evidence":[],"risks":[],"handoff_requirements":[],"quality_checks":[]}'
    assert AgentMesh._structured_deliverable(good)['status']=='ready_for_internal_review'
    assert AgentMesh._structured_deliverable('just prose')['status']=='needs_internal_review'

def test_campaign_waits_for_client_approval_and_is_not_rerun(tmp_path):
    class Gateway:
        async def run(self, *args, **kwargs):
            return Completion(
                text='{"deliverable":{},"assumptions":[],"evidence":[],"risks":[],"handoff_requirements":[],"quality_checks":[]}',
                provider='test', model='test-model')

    import os
    os.environ["AGENCY_MASTER_ENCRYPTION_KEY"] = Fernet.generate_key().decode()
    async def main():
        s=Store(str(tmp_path/'db.sqlite'))
        await s.save_client({'id':'c1','workspace_id':'w','name':'Acme','brand_context':{}})
        await s.save_provider('w','openai_compatible',SecretVault().encrypt('test-key'),'https://example.test/v1','test-model')
        mesh=AgentMesh(Registry(),s,Gateway())
        workflow=await mesh.create_campaign('w','c1','Launch a useful campaign')
        result=await mesh.run_campaign(workflow['id'])
        assert result['status']=='awaiting_client_approval'
        assert (await s.pending_workflow_approval(workflow['id']))['action']=='client_approval.final_campaign_package'
        repeat=await mesh.run_campaign(workflow['id'])
        assert repeat['status']=='awaiting_client_approval'
        assert 'duplicate' in repeat['message']
    asyncio.run(main())

def test_provider_capabilities_media_jobs_and_activity_are_persisted(tmp_path):
    async def main():
        s=Store(str(tmp_path/'db.sqlite'))
        await s.save_provider('w','creative-provider','ciphertext','https://api.example.test/v1','creative-v1')
        await s.save_provider_profile('w','creative-provider','openai_compatible',['text','image','video'],{'image_path':'/images/generations'})
        provider=(await s.list_provider_profiles('w'))[0]
        assert provider['capabilities']==['text','image','video']
        await s.create_media_job({'id':'media1','workspace_id':'w','client_id':'c','provider_id':'creative-provider','modality':'image','prompt':'A launch visual','request':{},'status':'submitted'})
        await s.event('w','media_studio','image.generation.started',{'job_id':'media1'})
        assert (await s.list_media_jobs('w'))[0]['id']=='media1'
        assert (await s.list_events('w'))[0]['event_type']=='image.generation.started'
    asyncio.run(main())
