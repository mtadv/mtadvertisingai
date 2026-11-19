# ADR-0001: Overall system topology — cloud control plane on AWS + client-side Adobe runner

- Status: Proposed (2026-11-19). Design record only — nothing in this ADR is implemented.
- Deciders: user (locked decisions 2026-11-18/19); solution-architect (author). Requires user sign-off before build-out.
- Date: 2026-11-19
- Related: ADR-0002 (tenant isolation), ADR-0003 (Postgres), ADR-0004 (secrets), ADR-0005 (Adobe runner), ADR-0006 (workflow runtime), ADR-0007 (authn/RBAC), docs/PRD_v1.md, docs/AGENT_MESH_AND_CONNECTORS.md

## Context

Current repo `/Volumes/MTNEW/mtaiagency` is a single-process development build:

- FastAPI app `src/agency_os/api.py` served by uvicorn on `127.0.0.1:8000` (`src/agency_os/__main__.py`), SQLite at `./agency_os.db` (114,688 bytes, development data only) via `src/agency_os/storage.py`.
- Browser control room `web/index.html` ("MT Advertising — Agency OS", ~44 KB), white background (`#ffffff`), near-black ink (`#0d0d0c`), ChatGPT-like system font stack, `data-theme="light"` default. README warns: "The current dashboard/API is a local development control plane... Bind to localhost/private network only."
- 69 roles in `agents/` + `data/agents.json` across 14 departments; 23-step `CAMPAIGN_STEPS` in `src/agency_os/orchestration/mesh.py`; provider gateway (`src/agency_os/providers/gateway.py`) with Anthropic / OpenAI-compatible / Google adapters; encrypted BYO text-key storage (Fernet, see ADR-0004).
- Not a git repository; no CI; security.py contains a hard-coded `dev-token` bypass and an open `/auth/token` endpoint (see ADR-0007).
- The two `.docx` briefs (`AI_Advertising_Agency_OS_Full_Brief.docx` v1.0 2026-11-08; `AI_Advertising_Agency_Master_Agent_Specification.docx` v1.0 2026-11-07) specify **no** Adobe integration at all (verified by search — only false-positive matches on "expressed"). The Adobe requirement comes solely from the user's locked decision of 2026-11-19 (CC desktop apps on the client's own machine — see ADR-0005).
- User locked decisions (2026-11-18/19): full agency v1 (all 69 roles/14 departments live); TRUE multi-tenant SaaS day 1 (isolation non-negotiable); BYO API keys, subscription-only, no token resale; AWS hosting; minimal budget ~$0–100/mo run cost; quality-first; Adobe-on-client-machine model; UI look-and-feel locked (white background, black text, friendly/human, ChatGPT-like / www.mtadv.com; explicitly NOT dark-neon "AI-slop").

Team constraint: **AI agents only** — no human engineers. Anything that requires standing human ops (hand-rolled HA, self-managed Kubernetes, bespoke PKI ops) is penalized in the comparison.

## Decision

Adopt a **two-part topology** with three runtime surfaces:

1. **Cloud control plane (AWS, single small footprint, one region to start)**
   - One small compute host running: the FastAPI application (API + server-rendered/static web UI), the async workflow runtime (ADR-0006), and the provider gateway (ADR-0008).
   - PostgreSQL on the same host in Docker for v1, or RDS — see ADR-0003 for the evaluation and the recommendation (this ADR defers to ADR-0003).
   - S3 bucket(s) for artifacts/media/assets; SSM Parameter Store + KMS for secrets (ADR-0004); CloudWatch for logs/metric alarms (within free tier where possible).
   - The web UI is served from the same application (as today, `GET /` in `api.py` reads `web/index.html`; keep that pattern — no separate CDN/app split until revenue justifies it).
   Estimated run cost (us-east-1, on-demand, prices approximate — verify in calculator/console): 1× t4g.small EC2 ≈ $12/mo, 20–30 GB gp3 EBS ≈ $2–4/mo, S3 ≈ $1–3/mo, KMS 1 CMK ≈ $1/mo, SSM standard SecureString ≈ $0, CloudWatch ≈ $0–3/mo, data transfer ≈ $1–2/mo. **≈ $17–25/mo** on Dockerized Postgres; **≈ $30–45/mo** if ADR-0003's RDS recommendation is adopted. Fits the $0–100/mo cap with headroom for the research-layer API (ADR-0009).
2. **Client-side Adobe runner (ADR-0005)** — a small signed agent installed on the client's laptop/PC that executes/supervises work inside the client's real Adobe Creative Suite desktop applications. Outbound-only authenticated channel to the control plane (no inbound ports, no listeners). Only present on machines where a client has granted an explicit session. Never deployed to the agency's cloud.
3. **Client & operator browsers** — the web UI (white/black MT Advertising look, see UI constraint below) talks HTTPS to the control plane.

What runs where (explicit):

| Component | Where | Why |
|---|---|---|
| Web UI (client + operator) | Control plane, same process | Simplest; matches current `GET /` pattern; no second deployable at v1 |
| Public API + SSE/polling for "live activity" | Control plane | One deployable; small team surface |
| Workflow DAG runtime + in-process workers (ADR-0006) | Control plane | Postgres-backed queue (`FOR UPDATE SKIP LOCKED`); no extra broker at this budget |
| Provider gateway (text/image/video/voice) | Control plane egress | Tenant keys dereferenced per outbound call; never persisted in plaintext (ADR-0004, ADR-0008) |
| Postgres (app data) | Docker on the EC2 host or RDS — ADR-0003 decision |
| Artifacts / media / assets | S3 | Versioned, encrypted (SSE-KMS) |
| Adobe runner | Client machine | ADR-0005; cannot be cloud-side by construction |
| Backups | Automated snapshots (RDS) or `pg_dump` cron to S3 (Docker) + tested restore drill | Data safety is not optional even at $0–100/mo |
| DNS + TLS | Route 53 + ACM (or a single ALB with ACM cert) | TLS terminated at ALB/host; security headers (ADR-0007) |

**Budget governance:** set an AWS Budget alert at $80/mo (80% of cap) and $100/mo. Review monthly. No managed Kubernetes, no service mesh, no multi-AZ in v1 (documented trade-off, see Consequences).

**UI look-and-feel constraint (locked):** all UI built in v1 — dashboard, login, approver pages, client portal, operator control room — is white background / black text, friendly and human, ChatGPT-like and consistent with www.mtadv.com and MT Advertising brand. `web/index.html` already trends this way (white bg, black ink) and is retained as the baseline; dark-neon "AI-slop" aesthetics are out of bounds for every frontend decision in this program.

## Consequences

Positive:
- One deployable (plus per-client runners) matches an AI-agent-only team: fewer moving parts, reviewable diffs, one Docker image, one compose file.
- Tenant isolation (ADR-0002) can be enforced uniformly in one codebase; Postgres RLS applies to workers too because all access goes through one store layer (`src/agency_os/storage.py`).
- Cost stays inside the locked budget with the Dockerized-Postgres option; RDS stays inside with headroom.
- Outbound-only runner design means the agency opens **no inbound** path to client machines.

Negative / accepted trade-offs:
- Single host = single point of failure. Mitigation: automated backups + restore drill; documented RTO of hours (not minutes) for v1; upgrade path to RDS + second instance when the first pilot pays. Accepted because availability tier is "pilot SaaS", not "mission-critical".
- Vertical scaling only in v1; workflow workers compete with the API for the same host. Acceptable at pilot scale (1–10 tenants); must be revisited at ~50 concurrent tenants.
- One region: no geo-redundancy; data residency beyond region is out of scope for v1 (open question, ADR-0002/0005).
- The runner is the highest-risk component in the system; if ADR-0005 is not approved, Adobe work cannot start — this topology does not weaken that gate.

Risks:
- Underestimating AWS cost drift (NAT gateway is the classic trap — we run **no NAT gateway**: private subnets not required in v1; the host is a single public subnet behind security groups, or an ALB; secrets via IAM instance profile, not instance user-data).
- "One process" tempts shortcuts (global state, in-memory schedulers). Mitigation: ADR-0006 mandates DB-durable state; PRD milestone gates require restart-resilience tests.

## Alternatives considered

1. **Multi-service container platform (ECS Fargate / App Runner / EKS).** Better isolation of workloads, autoscaling, no host management. Rejected for v1: EKS/Fargate baseline (control plane + multiple services + ALB + NAT) blows the $100/mo cap (NAT alone ≈ $33/mo + per-GB); operational surface too large for AI-agents-only team at quality-first bar; migrations across N services multiply ADR-0002/0003 risk. Revisit at >25 tenants.
2. **Serverless (Lambda + API Gateway + RDS Proxy).** Near-zero idle cost. Rejected: workflow DAG runs and agent calls are long-lived (minutes-to-hours) and stateful — wrong shape for Lambda; RDS Proxy + Lambda VPC constraints add cost/complexity; cold starts hurt the ChatGPT-like interactive feel.
3. **Flat VPS (non-AWS) / Render / Railway / Fly.io.** Cheaper and simpler, but violates the locked "AWS hosting" decision. Rejected without re-litigating.
4. **Agency-hosted Adobe execution (agents drive CC on agency VMs via remote desktop).** Violates the locked 2026-11-19 Adobe correction (work must happen on the client's machine, inside the client's CC). Rejected — see ADR-0005.
5. **Local-first / self-hosted by each tenant.** Breaks the SaaS commercial model (subscription, no token resale refers to keys, but the product is centrally operated). Rejected.

## Open questions for human decision

1. **RDS vs Dockerized Postgres** — if you disagree with ADR-0003's recommendation (RDS t4g.micro from Phase 1), say so now; ADR-0003 gives the explicit recommendation and this topology supports either.
2. **AWS account & region.** Does the MT Advertising AWS account exist, who holds admin, and which region (data residency for EU clients)? Needed before Phase 0 infra work.
3. **Domain and DNS for the product** (e.g. `platform.mtadv.com` vs `.ai`) and whether the client portal is served under the same hostname in v1.
4. **Pilot client identity and go-live gate** — who signs the first production DPA, and what is the v1 "definition of done" for the topology (I suggest: one pilot tenant on production-like infra for 30 days without cross-tenant leak, restore drill passed, cost ≤$100/mo for 2 consecutive months).
5. **Backup retention period** (I suggest 30 days S3 versioning on pg_dump backups or 7 days RDS automated backups + monthly snapshot) and who is nominated (human) to run the restore drill with AI agents.
6. **Cost cap enforcement**: hard alert-only, or should workflows be auto-paused if AWS spend projects >$100/mo? (Recommend alert-only; pausing production workflows needs a human decision.)

## Out of scope (v1)

- **The additional department the user wants later — explicitly deferred (locked 2026-11-19); v1 remains the current 14 departments / 69 roles.** No topology decision in this ADR anticipates it beyond not hard-coding department count.
- Multi-region active-active; private student/on-prem installs; white-label.
- Kubernetes/service mesh in any form.
- Stripe/billing implementation details (commercial track, separate ADR when unblocked — see open question in ADR-0004/0008).
- Live connectors (Meta/Google Ads/etc.) — covered by future connector ADRs after Phase 1 gates.
- AI-generated UI redesign — the locked look-and-feel governs; no new aesthetic exploration in v1.
