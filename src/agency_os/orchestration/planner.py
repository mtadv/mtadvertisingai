from dataclasses import dataclass

@dataclass
class PlannedTask:
    role_id: str
    objective: str
    phase: str
    depends_on: list[str]

# Full-campaign baseline. The MD may add/remove tasks based on scope; this is not a mandatory waterfall.
def campaign_plan():
    return [
      PlannedTask('agent_03','Turn the client request into an approved campaign brief','intake',[]),
      PlannedTask('agent_11','Research the market, category and audience evidence','research',['intake']),
      PlannedTask('agent_12','Map competitors, positioning and current campaign activity','research',['intake']),
      PlannedTask('agent_06','Create the integrated campaign strategy and objectives','strategy',['research']),
      PlannedTask('agent_14','Develop creative territories and campaign platform','creative',['strategy']),
      PlannedTask('agent_17','Write campaign copy, headlines and scripts','creative',['creative']),
      PlannedTask('agent_16','Create art direction and visual system','creative',['creative']),
      PlannedTask('agent_23','Produce design assets and channel adaptations','production',['creative']),
      PlannedTask('agent_28','Define print production and supplier specifications','print',['production']),
      PlannedTask('agent_30','Run prepress technical checks and prepare export checklist','print',['print']),
      PlannedTask('agent_31','Prepare OOH adaptation and placement specification','print',['print']),
      PlannedTask('agent_33','Build channel and media plan','media',['strategy']),
      PlannedTask('agent_43','Build social content plan and publishing schedule','distribution',['creative']),
      PlannedTask('agent_69','Run quality and compliance release review','qa',['production','media','distribution']),
      PlannedTask('agent_01','Consolidate agency recommendation and request client approval','client_review',['qa'])
    ]
