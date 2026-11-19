import json
from pathlib import Path
from agency_os.registry import Registry

def test_catalog_has_69_roles_and_14_departments():
    root=Path(__file__).parents[1]
    r=Registry(root/'data/agents.json',root/'data/skills.json')
    assert len(r.agents)==69
    assert len({a['department'] for a in r.agents})==14
    assert r.get_agent('agent_30')['role']=='Prepress Specialist'
    assert r.get_agent('agent_31')['role']=='OOH Production Specialist'

def test_every_agent_has_mandate_and_deliverables():
    r=Registry(Path(__file__).parents[1]/'data/agents.json',Path(__file__).parents[1]/'data/skills.json')
    assert all(a.get('mission') and a.get('deliverables') for a in r.agents)
