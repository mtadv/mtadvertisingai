import os
from pathlib import Path

DB_PATH = os.getenv("AGENCY_DATABASE_PATH", "./agency_os.db")
AGENCY_DATABASE_URL = os.getenv("AGENCY_DATABASE_URL", "")
AGENT_CATALOG = Path(os.getenv("AGENCY_AGENT_CATALOG", "./data/agents.json"))
SKILL_CATALOG = Path(os.getenv("AGENCY_SKILL_CATALOG", "./data/skills.json"))
MASTER_KEY = os.getenv("AGENCY_MASTER_ENCRYPTION_KEY", "")
DEFAULT_PROVIDER = os.getenv("AGENCY_DEFAULT_PROVIDER", "openai_compatible")
DEFAULT_MODEL = os.getenv("AGENCY_DEFAULT_MODEL", "gpt-4.1-mini")
