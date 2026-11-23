"""Department definitions for all 14 departments (Phase 4).

Each department is a plain dict with the following keys:
    department_id   - stable identifier (dept_01 .. dept_14)
    name            - human readable department name (matches the agent catalog)
    description     - one-line summary of the department's function
    roles           - list of role_ids belonging to the department
    department_head - role_id of the department head
    permissions     - list of department-level permission tokens
    communication_channels - list of channels the department may use
    budget          - department budget descriptor (budget ownership is handled by Finance)

Tenancy: every department operates strictly within the workspace that owns the
campaign/workflow its roles are executing. No department may read or write
another workspace's data.
"""

from __future__ import annotations

from typing import Any

from .roles import (
    department_role_ids,
    get_role,
)

# Department head role_ids per department (chosen from the most senior role in
# each department).
_DEPARTMENT_HEADS = {
    "Agency Management": "agent_01",
    "Client Services": "agent_03",
    "Strategy & Planning": "agent_06",
    "Research & Intelligence": "agent_10",
    "Creative Department": "agent_14",
    "Production & Studio": "agent_20",
    "Media Department": "agent_32",
    "Digital Marketing & Performance": "agent_36",
    "Social Media & Content": "agent_43",
    "PR & Communications": "agent_49",
    "Customer Experience, CRM & Retention": "agent_53",
    "Technology, Web & Digital Experience": "agent_58",
    "Data, Analytics & Measurement": "agent_63",
    "Finance, Commercial & Quality": "agent_67",
}

# Shared communication channel sets per department family.
_CLIENT_FACING_CHANNELS = [
    "email", "chat", "video_call", "phone", "client_portal",
    "internal_messaging", "approval_notification",
]
_INTERNAL_CHANNELS = [
    "email", "chat", "internal_messaging",
]


def _department(
    department_id: str,
    name: str,
    description: str,
    department_head: str,
    permissions: list[str],
    communication_channels: list[str],
    budget: str,
) -> dict[str, Any]:
    return {
        "department_id": department_id,
        "name": name,
        "description": description,
        "roles": department_role_ids(name),
        "department_head": department_head,
        "permissions": permissions,
        "communication_channels": communication_channels,
        "budget": budget,
    }


# ---------------------------------------------------------------------------
# 1. Agency Management
# ---------------------------------------------------------------------------

DEPT_01 = _department(
    "dept_01", "Agency Management",
    "Executive leadership and agency-wide operations; owns client outcomes and cross-department coordination.",
    _DEPARTMENT_HEADS["Agency Management"],
    ["read_workspace", "draft_deliverables", "approve_brief", "assign_departments", "manage_escalations", "manage_budget"],
    _CLIENT_FACING_CHANNELS,
    "Owned by Finance; agency operating budget allocated by Managing Director.",
)

# ---------------------------------------------------------------------------
# 2. Client Services
# ---------------------------------------------------------------------------

DEPT_02 = _department(
    "dept_02", "Client Services",
    "Client relationship ownership; translates business needs into briefs and manages expectations and scope.",
    _DEPARTMENT_HEADS["Client Services"],
    ["read_workspace", "draft_deliverables", "manage_client_relationship", "create_scope_change_requests"],
    _CLIENT_FACING_CHANNELS,
    "Client service budget within the account budget; overages require Finance approval.",
)

# ---------------------------------------------------------------------------
# 3. Strategy & Planning
# ---------------------------------------------------------------------------

DEPT_03 = _department(
    "dept_03", "Strategy & Planning",
    "Strategic direction, positioning, brand platform and marketing plans that feed creative and media.",
    _DEPARTMENT_HEADS["Strategy & Planning"],
    ["read_workspace", "draft_deliverables", "develop_strategy", "develop_brand_platform", "create_marketing_plan"],
    _INTERNAL_CHANNELS,
    "Strategy budget allocated per client campaign; research spend requires Research Director signoff.",
)

# ---------------------------------------------------------------------------
# 4. Research & Intelligence
# ---------------------------------------------------------------------------

DEPT_04 = _department(
    "dept_04", "Research & Intelligence",
    "Category, market, competitor and consumer research; sets evidence standards and research questions.",
    _DEPARTMENT_HEADS["Research & Intelligence"],
    ["read_workspace", "draft_deliverables", "create_research_plan", "commission_research", "validate_research"],
    _INTERNAL_CHANNELS,
    "Research budget per project; external data purchases require Finance approval.",
)

# ---------------------------------------------------------------------------
# 5. Creative Department
# ---------------------------------------------------------------------------

DEPT_05 = _department(
    "dept_05", "Creative Department",
    "Creative vision, campaign territories, art direction, copy and creative quality control.",
    _DEPARTMENT_HEADS["Creative Department"],
    ["read_workspace", "draft_deliverables", "create_campaign_territories", "direct_visual_execution", "write_copy", "trigger_revision", "gate_creative_release"],
    _INTERNAL_CHANNELS,
    "Creative production budget per campaign; creative release requires QA signoff.",
)

# ---------------------------------------------------------------------------
# 6. Production & Studio
# ---------------------------------------------------------------------------

DEPT_06 = _department(
    "dept_06", "Production & Studio",
    "Film, video, graphic design, motion, photography, audio, print and OOH production execution.",
    _DEPARTMENT_HEADS["Production & Studio"],
    ["read_workspace", "draft_deliverables", "create_production_plans", "manage_production_budget", "manage_vendors", "control_print_quality"],
    _INTERNAL_CHANNELS,
    "Production budget per campaign; supplier contracts and print spend require Commercial Director approval.",
)

# ---------------------------------------------------------------------------
# 7. Media Department
# ---------------------------------------------------------------------------

DEPT_07 = _department(
    "dept_07", "Media Department",
    "Media strategy, channel mix, planning, buying and programmatic execution.",
    _DEPARTMENT_HEADS["Media Department"],
    ["read_workspace", "draft_deliverables", "set_media_strategy", "manage_media_budget", "negotiate_media", "execute_media_buys"],
    _INTERNAL_CHANNELS,
    "Media budget is the largest client budget line; all media spend requires Media Director + Finance approval.",
)

# ---------------------------------------------------------------------------
# 8. Digital Marketing & Performance
# ---------------------------------------------------------------------------

DEPT_08 = _department(
    "dept_08", "Digital Marketing & Performance",
    "Performance marketing, paid search, paid social, SEO, GEO, CRO and affiliate marketing.",
    _DEPARTMENT_HEADS["Digital Marketing & Performance"],
    ["read_workspace", "draft_deliverables", "set_performance_plan", "manage_digital_budget", "approve_tests"],
    _INTERNAL_CHANNELS,
    "Digital performance budget per flight; spend changes require Finance signoff.",
)

# ---------------------------------------------------------------------------
# 9. Social Media & Content
# ---------------------------------------------------------------------------

DEPT_09 = _department(
    "dept_09", "Social Media & Content",
    "Social channel strategy, content pillars, publishing, community management and influencer marketing.",
    _DEPARTMENT_HEADS["Social Media & Content"],
    ["read_workspace", "draft_deliverables", "set_social_strategy", "manage_social_budget", "oversee_community", "publish_social_posts"],
    _CLIENT_FACING_CHANNELS,
    "Social budget per campaign; paid social spend requires Media/Finance approval.",
)

# ---------------------------------------------------------------------------
# 10. PR & Communications
# ---------------------------------------------------------------------------

DEPT_10 = _department(
    "dept_10", "PR & Communications",
    "Public relations, media relations, corporate communications and crisis communications.",
    _DEPARTMENT_HEADS["PR & Communications"],
    ["read_workspace", "draft_deliverables", "set_pr_strategy", "manage_media_relations", "oversee_press_releases", "develop_crisis_plans"],
    _CLIENT_FACING_CHANNELS,
    "PR budget per campaign; crisis response budget requires Managing Director approval.",
)

# ---------------------------------------------------------------------------
# 11. Customer Experience, CRM & Retention
# ---------------------------------------------------------------------------

DEPT_11 = _department(
    "dept_11", "Customer Experience, CRM & Retention",
    "CRM strategy, customer data, email marketing, marketing automation, retention, loyalty and lead generation.",
    _DEPARTMENT_HEADS["Customer Experience, CRM & Retention"],
    ["read_workspace", "draft_deliverables", "set_crm_strategy", "manage_customer_data", "manage_crm_budget", "manage_loyalty_programs"],
    _CLIENT_FACING_CHANNELS,
    "CRM and retention budget per client; customer data handling subject to Legal/Compliance review.",
)

# ---------------------------------------------------------------------------
# 12. Technology, Web & Digital Experience
# ---------------------------------------------------------------------------

DEPT_12 = _department(
    "dept_12", "Technology, Web & Digital Experience",
    "Digital experience strategy, UX/UI design, web development, e-commerce and marketing technology.",
    _DEPARTMENT_HEADS["Technology, Web & Digital Experience"],
    ["read_workspace", "draft_deliverables", "set_digital_strategy", "manage_digital_teams", "manage_digital_budget", "manage_martech_stack"],
    _INTERNAL_CHANNELS,
    "Digital technology budget per client; production code changes and vendor contracts require Finance approval.",
)

# ---------------------------------------------------------------------------
# 13. Data, Analytics & Measurement
# ---------------------------------------------------------------------------

DEPT_13 = _department(
    "dept_13", "Data, Analytics & Measurement",
    "Analytics strategy, tracking, dashboards, attribution modeling and reporting.",
    _DEPARTMENT_HEADS["Data, Analytics & Measurement"],
    ["read_workspace", "draft_deliverables", "define_tracking", "design_dashboards", "build_attribution_models", "set_attribution_assumptions"],
    _INTERNAL_CHANNELS,
    "Analytics budget per client; data governance changes require Legal/Compliance review.",
)

# ---------------------------------------------------------------------------
# 14. Finance, Commercial & Quality
# ---------------------------------------------------------------------------

DEPT_14 = _department(
    "dept_14", "Finance, Commercial & Quality",
    "Commercial strategy, pricing, contracts, agency finance, billing, and final quality/compliance review.",
    _DEPARTMENT_HEADS["Finance, Commercial & Quality"],
    ["read_workspace", "draft_deliverables", "develop_pricing", "negotiate_commercial_terms", "manage_contracts", "process_invoices", "process_payments", "verify_compliance", "gate_final_package"],
    _CLIENT_FACING_CHANNELS,
    "Owns the agency P&L; all client billing, spend commitments and final package release sit here.",
)

ALL_DEPARTMENTS = [
    DEPT_01, DEPT_02, DEPT_03, DEPT_04, DEPT_05,
    DEPT_06, DEPT_07, DEPT_08, DEPT_09, DEPT_10,
    DEPT_11, DEPT_12, DEPT_13, DEPT_14,
]

_DEPT_BY_ID = {d["department_id"]: d for d in ALL_DEPARTMENTS}
_DEPT_BY_NAME = {d["name"]: d for d in ALL_DEPARTMENTS}


def get_department(department_id: str) -> dict[str, Any]:
    """Return a department dict by department_id, or raise KeyError if unknown."""
    if department_id not in _DEPT_BY_ID:
        raise KeyError(f"Unknown department: {department_id}")
    return _DEPT_BY_ID[department_id]


def get_department_by_name(name: str) -> dict[str, Any]:
    """Return a department dict by name, or raise KeyError if unknown."""
    if name not in _DEPT_BY_NAME:
        raise KeyError(f"Unknown department: {name}")
    return _DEPT_BY_NAME[name]


def departments_with_role(role_id: str) -> list[dict[str, Any]]:
    """Return the department(s) that contain a given role (normally exactly one)."""
    return [d for d in ALL_DEPARTMENTS if role_id in d["roles"]]


def validate() -> list[str]:
    """Validate department definitions against role definitions.

    Returns a list of human-readable problem descriptions (empty when valid).
    """
    problems: list[str] = []
    for dept in ALL_DEPARTMENTS:
        head = dept["department_head"]
        if head not in dept["roles"]:
            problems.append(f"{dept['name']}: department_head {head} not in roles")
        for rid in dept["roles"]:
            try:
                role = get_role(rid)
            except KeyError:
                problems.append(f"{dept['name']}: unknown role_id {rid}")
                continue
            if role["department"] != dept["name"]:
                problems.append(f"{dept['name']}: {rid} ({role['name']}) declares department {role['department']!r}")
    return problems
