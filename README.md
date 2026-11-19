# AI Advertising Agency OS — Full Agency Build 1.0

This repository is a runnable, extensible agency operating system foundation with 69 specialist role definitions, 14 departments, a shared agent message bus, a dependency-aware campaign workflow runner, provider key storage, approvals, audit events, media-job records, connector catalogue and a client-facing browser workspace.

## What is actually implemented
- 69 agency roles with prompts, responsibilities, deliverables, handoffs, quality criteria and guardrails.
- A white/black, client-friendly workspace with onboarding, campaign briefing, live activity, agent handoffs, creative-studio controls and connection setup.
- Provider gateway for OpenAI-compatible APIs, Anthropic Messages and Google Gemini text reasoning. A provider is saved with its API format, base URL, default model and permitted capabilities; compatible endpoints (including supported OpenRouter/NVIDIA NIM/MiniMax/DeepSeek endpoints) can be configured where their model API is compatible.
- Encrypted API-key storage using Fernet.
- Multi-agent workflow runner: 23-step integrated campaign workflow, dependency gating, task persistence, agent assignments, deliverable handoffs and agent-to-agent inbox messages.
- Versioned shared client context, structured handoff checks, client approval records, audit events, artifact store, connector configuration catalogue and print/OOH preflight utilities.
- Generic OpenAI-compatible image generation and asynchronous video-submission interfaces, with persisted media jobs and generated-asset metadata. The exact image/video endpoint path is configurable per provider.
- Browser control-room dashboard at `/`.

## Important boundary: runnable core vs live external actions
This is not a claim that every third-party integration is already live. Image/video generation works only with a provider whose API matches the configured OpenAI-compatible generation endpoint and whose key has been enabled for that capability. Social publishing, DMs, ad buying, CRM sends, CMS publishing and analytics ingestion still require official platform adapters, OAuth/API credentials, scopes, platform review where applicable, and live account tests. A saved connection is not a verified connection.

## Run locally
Python 3.9+ is required.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
cp .env.example .env
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# put the generated value in AGENCY_MASTER_ENCRYPTION_KEY in .env
set -a; source .env; set +a
export PYTHONPATH=src
python -m agency_os
```
Open http://127.0.0.1:8000 for the dashboard and http://127.0.0.1:8000/docs for the API.

## First run
1. Open the dashboard, create a client workspace with its approved claims, audiences, brand rules and constraints.
2. In **Connections**, add a text-capable provider. Select its API format and enter the API key, base URL and default model. The key is encrypted at rest.
3. Enter a real campaign brief, select the client, and start the workflow.
4. In **Live activity**, watch assignments, task completion, agent handoffs, media jobs and approval events. The workflow executes the 23 specialist steps in dependency order.
5. The final package becomes `awaiting_client_approval`. Record the client decision through the dashboard or `POST /approvals/{approval_id}/decision`; approval is a record of consent, not external publishing.
6. For supported image/video providers, enable the image or video capability and configure the endpoint path in **Connections**, then use **Creative studio**.

## Agent collaboration model
The Managing Director-level workflow creates assignments. Every agent receives the original client brief, a versioned snapshot of the shared client context, and the deliverables from its declared upstream dependencies. Outputs are stored as task results; direct downstream recipients receive durable handoff messages. The runner checks each handoff for the required structured-deliverable fields and flags malformed output for internal review. Dependencies are enforced, not just labels. To change the campaign sequence, edit `CAMPAIGN_STEPS` in `src/agency_os/orchestration/mesh.py`.

## Security warning — before any internet deployment
The current dashboard/API is a local development control plane. It does not yet include production user authentication, tenant authorization, SSO, CSRF protections, rate limits, managed KMS, hardened secrets rotation, backup/restore, retention/deletion controls or penetration testing. Bind to localhost/private network only. Do not expose it to the public internet or put real client secrets/data into a public deployment until those controls are implemented and independently reviewed.

## Test
```bash
PYTHONPATH=src pytest -q
python -m compileall -q src tests
```

## Directory map
- `agents/`: 69 individual role instructions.
- `data/agents.json`: machine-readable agency org chart.
- `data/skills.json`, `skills/`: reusable skill packs and templates.
- `data/connectors.json`: provider/platform capability catalogue and integration status.
- `src/agency_os/orchestration/mesh.py`: inter-agent workflow and handoff engine.
- `src/agency_os/providers/`: text provider adapters.
- `src/agency_os/providers/openai_compatible.py`: compatible text, image and video submission adapter.
- `src/agency_os/print_production/`: print/OOH calculations and preflight checklist.
- `web/index.html`: browser control room.
- `docs/`: architecture and connector contracts.
- `tests/`: automated tests.
