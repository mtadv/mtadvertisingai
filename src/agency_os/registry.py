from __future__ import annotations

import json
from pathlib import Path
from typing import Optional
from .config import AGENT_CATALOG, SKILL_CATALOG

class Registry:
    def __init__(self, agent_path: Optional[Path]=None, skill_path: Optional[Path]=None):
        self.agents=json.loads((agent_path or AGENT_CATALOG).read_text())
        self.skills=json.loads((skill_path or SKILL_CATALOG).read_text())
        self.by_id={a['id']:a for a in self.agents}
    def list_agents(self, department: Optional[str]=None):
        return [a for a in self.agents if not department or a['department'].lower()==department.lower()]
    def get_agent(self, role_id: str):
        if role_id not in self.by_id: raise KeyError(f"Unknown agent role: {role_id}")
        return self.by_id[role_id]

    def playbooks_for(self, role_id: str):
        """Expose the social playbook catalogue to the roles that operate channels."""
        if role_id in {f'agent_{number:02d}' for number in range(43,49)}:
            return {channel:[name for name,_ in entries] for channel,entries in self.skills.items() if channel in {'instagram','youtube','linkedin','x'}}
        return {}
