# Agency OS — v1 Product Requirements Document

| | |
|---|---|
| Product | Agency OS — AI-operated full-service marketing agency, sold as multi-tenant SaaS |
| Owner | MT Advertising (MTADV) / Agency OS product |
| Document status | v1 PRD — for review and milestone gating |
| Date | 2026-11-19 |
| Locked decisions | 2026-11-18/19 user decisions (see §11); re-litigating them is out of bounds |
| Grounding | Repo `/Volumes/MTNEW/mtaiagency`; roles in `agents/`; workflow in `src/agency_os/orchestration/mesh.py`; connectors in `data/connectors.json`; UI in `web/index.html` |

---

## 1. Vision & positioning

**MT Advertising operates Agency OS: a full-service marketing agency run by AI agents, sold as a subscription SaaS.** A client talks to it the way they would talk to a human agency — they describe a business problem in a brief, and Agency OS delivers a complete, cross-department campaign: research, strategy, creative, production, media, performance, content, PR, CRM, technology, analytics, quality and commercial review.

Positioning, in one line: **"Your agency, on call — briefed conversationally, delivered by 69 specialists, approved by you."**

Why this is different from "AI tools for marketers":

- It is an **agency operating system**, not a prompt library. Roles have mandates, permissions, quality criteria, handoff contracts and audit trails (see the 69 role specs cited in Appendix A).
- It is **full-service from day one** — all 14 departments and 69 roles ship in v1, not a one-campaign pilot.
- It is **true multi-tenant SaaS** — every client workspace is isolated; this is an architectural commitment, not a configuration flag.
- **BYO keys, subscription-only** — tenants bring their own model/provider API keys and pay a subscription. The platform never resells tokens.
- **Quality before handoff, human approval at the gates.** Approval is a record of client consent, never an external action by itself.
- **Adobe happens on the client's machine.** Finalizers open the real Adobe Creative Suite desktop apps installed on the client's laptop/PC and do the work inside them — remote execution on client hardware, with the client's consent, under explicit access control and audit.

Hosting: AWS, minimal budget (~$0–100/month run cost), smallest footprint that still preserves tenant isolation. Quality-first, no hard date.

---

## 2. Target users & personas

### 2.1 Client marketing lead (primary buyer/user)
- Head of marketing / founder / brand manager at an SMB or mid-market company.
- Not an AI expert. Describes goals in plain language; expects agency-grade output and a clear approval gate.
- Wants: speed, coherence across channels, brand safety, visibility into what the "agency" is doing, control over spend and publishing.
- Fears: off-brand creative, uncontrolled spend, data leakage, "AI slop".
- Touchpoints: dashboard brief intake, live activity view, approval inbox, asset library, billing/subscription.

### 2.2 Agency operator / MT staff (internal)
- MT Advertising staff (and later, trained operators) who run the platform: onboard tenants, verify connections, watch failed workflows, handle escalations and approvals that exceed agent authority, manage billing and client success.
- Wants: a control room — workflow status, exceptions queue, audit trail, per-tenant health.
- Not the same as the client: operators see across tenants (with audit); clients see only their own workspace.

### 2.3 The client machine / agent relationship (Adobe track persona)
- The client's laptop/PC, running real Adobe Creative Suite apps, is a **first-class execution environment** for the Creative and Production departments.
- The client grants time-boxed, scoped, revocable consent; an on-client-machine runner executes art-director/finalizer actions (open artwork, edit, adapt, export) inside the real apps; every action is logged and visible to the client in real time; the client can revoke at any moment, which halts the session.
- This persona has the strictest security bar in the product (see §6.7 and §9).

### 2.4 Not targeted in v1
- Enterprises with on-prem requirements, regulated industries needing pre-approved compliance packs, agencies wanting white-label resale, and individual freelancers.

---

## 3. v1 scope

### 3.1 In scope (all of it ships in v1; sequenced by milestones in §7)

1. **Multi-tenant core** — tenants, workspaces, users, roles (RBAC), workspace isolation, versioned shared client context, audit events, backups/restore.
2. **Integrated campaign workflow** — the existing 23-step cross-department sequence (`CAMPAIGN_STEPS` in `src/agency_os/orchestration/mesh.py`) running end-to-end across all 14 departments with dependency gating, durable execution, retries, cancellation, resumable runs and human review queues.
3. **All 69 roles live in runtime** — instructions, skills, permissions and autonomy levels (L0–L4) wired per role; golden-brief regression suite.
4. **BYO-key provider gateway** — text (existing: Anthropic, OpenAI-compatible, Google Gemini; NVIDIA NIM/MiniMax/DeepSeek/OpenRouter as compatible-endpoint configs), **plus image, video and voice** with per-model capability declaration, cost metering and async job lifecycle.
5. **Live connectors catalogue** — Meta (Facebook/Instagram), Google Ads, YouTube, TikTok, LinkedIn/X, CRM (HubSpot/Salesforce), CMS (WordPress/Shopify), Google Drive, Slack — with OAuth lifecycle, least-privilege scopes, live smoke tests, approval gates and rollback. The repo catalogue (`data/connectors.json`) is currently `connector_contract_only`; v1 promotes the priority set to **verified live**.
6. **Web-research / trends layer** — agents can fetch current market/category/competitor/trend evidence with source capture (source, date, confidence, methodology), labelled assumptions, no invented facts.
7. **Approvals & audit** — client approval records bound to workflows; nothing external happens without an authorized approval (publishing, DMs, spend, budget/bid changes, deletes, crisis statements, final print release).
8. **Billing & subscription** — subscription-only, BYO-key; plan management, invoicing, dunning; **no token resale**.
9. **Adobe on-client-machine track** — client consent flow, access control, remote execution of real CC apps on client hardware, version sync back to the client workspace, full audit, revocation.
10. **Observability** — metrics, logs, traces, alerting, backup + restore drill, SLAs.
11. **Pilot** — one real client executed end-to-end (identity of pilot client is an open question, §9).
12. **UI** — client workspace matching the LOCKED look-and-feel (§6.8): friendly, human, white background + black text, ChatGPT-like / mtadv.com aesthetic, MT Advertising brand.

### 3.2 Out of scope for v1 (explicit)

- **The additional department** the owner wants to add later — deferred; revisit only after v1 ships.
- **Token/model resale** — platform never sells inference; tenants pay their own providers directly.
- **Human staffing marketplace** — no hiring of human freelancers/employees through the platform.
- **White-label / resale by agencies** — no multi-tier branding for resellers.
- **Mobile apps** — responsive web only.
- **On-prem / private cloud deployment** — AWS SaaS only.

### 3.3 Deferred, not deleted
- Additional department: listed here so it is not silently absorbed into v1. Not scheduled, not designed, not staffed.
- RDS migration, higher-tier AWS footprint, multi-region: only when revenue justifies.

---

## 4. v1 Definition of Done (measurable)

Agency OS v1 is done when **all** of the following are true and evidenced:

**Functional**
1. A client can sign up, create a workspace, add BYO keys (text/image/video/voice), and submit a conversational brief.
2. The 23-step workflow runs from brief to `awaiting_client_approval` with all 14 departments participating, dependency-gated, with no manual operator intervention in the happy path.
3. All 69 roles execute their mandates in runtime with their permissions and quality criteria enforced.
4. Client approval/rejection moves the workflow to `client_approved` / `revision_requested`; rejection re-enters the workflow with revision context.
5. Approved work can be published/sent/launched through the priority live connectors only after the approval gate; every external action has an audit record.
6. Image, video and voice generation run as async jobs with visible progress, retries and metered cost.
7. An Adobe session on a client machine can be consented to, observed live, revoked mid-session, and leaves a complete audit trail and synced asset versions.
8. Web-research outputs cite source, date, confidence and methodology; unsupported claims are flagged, not presented as fact.

**Quality & safety**
9. Cross-tenant isolation test suite passes 100% (Tenant A can never read/write Tenant B's data, keys, workflows, assets, messages, approvals, audit logs).
10. AuthN (SSO-capable) + RBAC enforced on every endpoint; no unauthenticated route to client data.
11. Backups exist and a restore drill has been performed and timed (target RPO ≤ 24h, RTO ≤ 4h at pilot scale).
12. Uptime ≥ 99.5% over the pilot period; error budget alerts configured.
13. Full test suite green including golden-brief regression suite (≥ 10 briefs across ≥ 5 verticals) run in CI on every merge.

**Commercial**
14. Subscription billing live (plan, invoice, dunning, cancel); provider keys never touch platform billing.
15. One pilot client has executed ≥ 2 real campaigns end-to-end (brief → delivery → approval → at least one live connector action) and signed off on the experience.
16. Pilot KPIs (§8) are instrumented and reported.

---

## 5. Key user journeys

### 5.1 Brief → delivery (happy path)
1. Client logs in (SSO or email+password with MFA), opens their workspace, describes the campaign in chat or the brief form.
2. Account Director role (agent_03) translates the brief into scope, questions, success criteria and risks; clarifying questions are asked **only** where materially missing information (per spec rule: don't ask the client to repeat workspace facts).
3. The workflow runner executes the 23 steps in dependency order (see Appendix A for the exact sequence), injecting the versioned client-context snapshot and upstream handoffs into each role.
4. Live activity shows assignments, handoffs, media jobs and approvals as they happen.
5. Research steps (Market Research, Competitor Intelligence, Consumer Insights) attach evidence with source/date/confidence/methodology.
6. Creative Quality Controller and Quality & Compliance Director gates run before the package reaches the client; malformed structured handoffs are flagged `needs_internal_review`, never silently passed.
7. Managing Director consolidates a client-ready executive summary; workflow reaches `awaiting_client_approval`; an approval record is created bound to the workflow.
8. Client reviews the package, approves (or requests revision), and only then are publishing/send/launch actions unlocked through connectors.

### 5.2 Client approval gate
- Approval is a **consent record, not an action**. Approving a campaign does not itself publish anything.
- Approvals enumerate the specific actions unlocked (e.g. "launch Meta campaign, budget ≤ X", "publish LinkedIn post", "send email to segment Y").
- Rejection → `revision_requested` → workflow resumes with revision context; previous artifacts remain versioned.
- Operator-side review queue exists for anything agents cannot decide (spend above bound, scope change, legal/crisis language).

### 5.3 BYO-key onboarding
1. Client opens **Connections**, adds a provider: chooses API format (OpenAI-compatible / Anthropic Messages / Gemini), enters base URL, default model, API key.
2. Key is encrypted at rest (Fernet today; KMS/SSM in production target) and never shown again; capability scopes are declared per key (text/image/video/voice; image/video endpoint paths configurable).
3. Platform validates the key with a cheap live call; capability is enabled only after validation passes. A saved key is not a verified key.
4. Cost metering displays estimated spend per workflow/model; platform subscription is billed separately; no markup on tokens.
5. Client can rotate/revoke any key at any time; revocation disables dependent workflows gracefully (clear error, no silent failure).

### 5.4 Adobe on-client-machine session (consent, visibility, revocation)
1. Client receives a session request: what the agents will do, which apps, which files, for how long, what data leaves the machine (nothing leaves except the client-approved assets synced back to the workspace).
2. Client explicitly consents; a time-boxed, scoped session token is issued; the on-client-machine runner is installed/activated with least privilege.
3. Agents (Art Director, Artwork/Adaptation Artist, Prepress Specialist, etc.) operate the real CC apps on the client's hardware: open assigned artwork, edit, adapt, export print/OOH/screen versions.
4. Client sees a live session view (actions, timestamps, files touched) and can **pause or revoke at any moment**; revocation halts the runner immediately, closes files, and logs the event.
5. Versions sync back to the client workspace asset library with full audit (who/what/when/which file/which app).
6. Session ends → runner deactivates; client retains all local files and a complete activity log.

### 5.5 Subscription onboarding
1. Client signs up (open self-serve signup, no invite required) → creates a workspace → Stripe Checkout opens → client chooses a plan (tiered by workspace count / seat count / workflow volume — final tiers are a commercial decision, not a PRD constraint) → enters payment details → Stripe confirms payment → workspace is provisioned and the client can add BYO keys and submit a brief.
2. No inference charges from the platform; the client's own provider bills cover model usage.
3. Trial/pilot path: one pilot client may be on a comped plan, tracked as pilot, converted after sign-off.
4. Cancellation: export of client assets and audit history; deletion workflow per retention policy.

---

## 6. Acceptance criteria per major capability

### 6.1 Authn / RBAC / tenant isolation
- [ ] SSO (OIDC/SAML) and email+password+MFA; SCIM or manual user provisioning for pilot.
- [ ] Roles: client owner, client member, operator (MT staff), platform admin; per-workspace scoping.
- [ ] Every API route enforces workspace scoping; isolation test suite covers reads, writes, lists, search, exports, audit logs, media jobs, messages, approvals.
- [ ] Cross-tenant access attempts are denied and logged; security-engineer sign-off required before any external exposure.
- [ ] Secrets via SSM Parameter Store + KMS (or equivalent); no plaintext keys in repo, env files committed, or logs.
- [ ] Rate limiting, CSRF protection, security headers, dependency scanning in CI.

### 6.2 Workflow runtime
- [ ] 23-step DAG (`CAMPAIGN_STEPS`) executes with dependency enforcement; a step whose dependencies have not completed is `blocked`, never run out of order.
- [ ] Async, durable execution survives restarts; queue-backed workers; retries with backoff; per-step timeouts; cancellation; resume from last completed step.
- [ ] Structured handoff contract enforced (`deliverable, assumptions, evidence, risks, handoff_requirements, quality_checks`); malformed output → `needs_internal_review`.
- [ ] Human review queue for flagged handoffs, spend/scope exceptions and failed steps.
- [ ] Versioned client-context snapshot pinned per workflow; material context updates bump the version.
- [ ] Golden-brief regression suite in CI; 4 known failing tests (per 2026-11-18 state) fixed and green before M1 gates.

### 6.3 Multimodal studio (text/image/video/voice, BYO)
- [ ] Text: Anthropic, OpenAI-compatible, Gemini adapters productionized; NVIDIA NIM/MiniMax/DeepSeek/OpenRouter via configurable compatible endpoints with per-model capability flags.
- [ ] Image: ≥ 2 working providers; endpoint path configurable per provider; results persisted as versioned assets with provenance.
- [ ] Video: async submit → poll/webhook → asset; retry rules; visible job status; webhook signature verification.
- [ ] Voice: at least one TTS/voice provider wired for voiceover deliverables.
- [ ] Cost metering per job (tokens/credits estimate + provider-reported usage); displayed per workflow and per workspace; exportable.
- [ ] Async job lifecycle states persisted; orphaned-job reaper; failed jobs surface to the review queue.

### 6.4 Live connectors (priority set)
- [ ] Each priority connector (Meta, Google Ads, YouTube, TikTok, LinkedIn/X, HubSpot/Salesforce, WordPress/Shopify, Google Drive, Slack) implements the documented connector contract: OAuth 2.0 lifecycle (consent, token refresh, revocation), least-privilege scopes, `validate_connection`, `execute(action, payload)`, idempotency keys, rate-limit handling, retry/backoff, webhook verification, normalized errors, audit events, dry-run mode.
- [ ] **Live smoke tests** with real credentials per connector before it is marketed as live; status label in the catalogue flips from `connector_contract_only` to `live_verified` only after passing.
- [ ] Publishing/send/launch actions require a workflow-bound client approval; read-only research may run unattended.
- [ ] Rollback path per connector (e.g. pause/delete scheduled post, halt ad set, unsend where the platform allows).

### 6.5 Web-research / trends layer
- [ ] Research agents can query live web sources; every claim carries `source, date, confidence, methodology`.
- [ ] Source capture persisted with the deliverable; brand/facts not present in workspace are labelled as assumptions or marked unknown.
- [ ] No invented market facts; unverifiable items route to the review queue.
- [ ] Trends freshness: research results timestamped; stale evidence flagged.

### 6.6 Billing & subscription
- [ ] Open self-serve signup at launch: user signs up → creates workspace → Stripe Checkout → chooses plan → enters payment details → Stripe confirms → workspace provisioned (no invite-only path; no sales-assisted onboarding in v1).
- [ ] Stripe as billing provider (confirmed); plans, subscription lifecycle (trial→active→past_due→cancelled), invoicing, dunning emails, payment-method update, cancellation with asset export.
- [ ] Plan management: change plan, update payment method, view invoices and billing history from the workspace billing page.
- [ ] Billing separated from provider keys: platform revenue = subscription only; no platform-side inference charges ever.

### 6.7 Adobe on-client-machine track
- [ ] Explicit, informed, per-session client consent (scope, apps, files, duration, data handling) — captured and stored; cannot start without it.
- [ ] Time-boxed scoped access; least-privilege file access on client machine; no ambient access.
- [ ] On-client runner logs every action (app, file, operation, timestamp); live visibility to client; one-click revoke halts the session.
- [ ] Works with real Adobe CC desktop apps (e.g. for art direction, adaptation, export preflight) — **not** an export-only handoff, **not** merely a cloud API.
- [ ] Assets/versions sync back to workspace with audit; client keeps local copies.
- [ ] Security-engineer gate: threat model for remote execution on client hardware; penetration review before pilot use; Adobe Developer Program account + CC licenses confirmed (owner cost, §9).

### 6.8 UI look-and-feel (LOCKED — non-negotiable)
- [ ] White background (`#ffffff`), black/near-black text (`#0d0d0c`), high-contrast, generous whitespace — ChatGPT-like, consistent with www.mtadv.com and MT Advertising brand; see existing `web/index.html` (light theme, `--bg:#ffffff`, `--ink:#0d0d0c`) as the baseline to keep and refine.
- [ ] Must NOT adopt generic "AI design" aesthetics (no dark neon gradients, no glowing purple/cyan slop).
- [ ] Client-facing copy is warm and professional, never robotic; accessibility AA (contrast, keyboard, screen reader) on client surfaces.
- [ ] Consistent across dashboard, onboarding, approvals, connections, creative studio, billing.

### 6.9 Observability & operations
- [ ] Structured logs, metrics (workflow latency, step failure rate, approval turnaround, connector error rate, job queue depth), traces; alerting to operator channel.
- [ ] Audit log export per workspace; retention policy defined.
- [ ] Automated nightly backups; documented restore; restore drill executed and timed.
- [ ] SLA page for pilot (uptime target, support response) — modest, honest, achievable at pilot scale.

---

## 7. Milestones (M0–M6) — mapping to the agreed phase plan

Quality-first, no hard dates; each milestone is a gate, not a deadline.

| Milestone | Maps to phase | Content | Exit gate |
|---|---|---|---|
| **M0 — Rescue & verify** | Phase 0 | git init; fix 4 failing tests (`'coroutine' object is not subscriptable`, 2026-11-18 state); pin Python ≥ 3.11 (spec implies 3.10+; repo on 3.9.0); rotate `.env` Fernet key out of repo; CI (pytest + compileall + lint) | `pytest -q` green; CI on every push |
| **M1 — Secure multi-tenant core** | Phase 1 | AuthN/RBAC/isolation; SQLite→Postgres; SSM+KMS; isolation test suite; security review | Security-engineer sign-off |
| **M2 — Durable workflow runtime** | Phase 2 | DAG engine finished (async parallel + revision loops); queue + workers; retries/timeouts/cancellation/resume; human review queue | Golden-brief dry run end-to-end survives restart |
| **M3 — Multimodal studio & research** | Phase 3 | Image (≥2 providers), video (async/webhooks), voice; versioned asset storage; cost metering; web-research layer with source capture | Metered image+video job completes via BYO keys |
| **M4 — Full department runtime** | Phase 4 | All 69 roles wired (instructions, skills, permissions, autonomy L0–L4); golden-brief regression suite; full 23-step integrated campaign accepted through every department | Golden briefs pass; quality bar met |
| **M5a — Live connectors** | Phase 5a | OAuth lifecycle + live smoke tests + approvals + rollback for priority set | All priority connectors `live_verified` |
| **M5b — Adobe on-client-machine track** (parallel, starts after M1; longest pole) | Phase 5b | Client-side runner; consent/visibility/revocation; real CC desktop apps; version sync + audit; security gate | Security sign-off; supervised client-machine demo completed |
| **M6 — Commercial launch / pilot** | Phase 6 | Subscription billing via Stripe live at launch, open self-serve signup (no invite), onboarding, SLAs, monitoring/alerts, backups + restore drill, pilot cohort | Stripe live + self-serve signup open at pilot; pilot client sign-off; KPIs instrumented |

Note: Adobe track re-framed 2026-11-19 from "UXP/Express add-in" to **remote execution on the client's own machine in the real desktop apps** — consent, access control, audit and revocation are design requirements, not afterthoughts (see §5.4, §6.7).

---

## 8. Success metrics (pilot KPIs)

| KPI | Target (pilot) |
|---|---|
| Brief → client-ready package time (median) | ≤ 5 business days (vs. 4–8 weeks agency norm); stretch ≤ 72h |
| % of workflows reaching `awaiting_client_approval` without operator rescue | ≥ 80% |
| Client approval rate on first package | ≥ 60% (track trend, not a hard gate) |
| Cross-tenant isolation test pass rate | 100%, always |
| Platform uptime (pilot) | ≥ 99.5% |
| Structured-handoff validity rate (no `needs_internal_review`) | ≥ 90% by M4 |
| Median client approval turnaround | tracked; informs SLA |
| Cost visibility | 100% of workflows show metered provider cost before approval |
| Pilot NPS / CSAT (client marketing lead) | ≥ +30 NPS or "would keep using" ≥ 8/10 |
| Adobe session success (consent→revoke/complete without data-loss incident) | 100%, zero privacy incidents |

---

## 9. Risks & open questions

### 9.1 Open questions for the owner (blocking for referenced milestones)
1. **Adobe Developer Program account + CC licenses** — required for M5b; who pays and when? (Owner cost.)
2. **Pilot client identity** — is a pilot client identified? Warm or cold? Needed by M6 planning.
3. **Billing provider — ANSWERED:** Stripe confirmed as billing provider at launch (see §5.5, §6.6, §7 M6). No longer an open question.
4. **AWS account access for KMS/SSM/IAM** — does the MT Advertising AWS account exist, who holds admin, and can IAM instance profile / SSM Parameter Store + KMS be provisioned for the control plane? Needed before Phase 0/1 infra work and for secret storage.
5. **Postgres hosting — ANSWERED:** RDS `db.t4g.micro` from Phase 1 (architect recommendation accepted 2026-11-20, overriding the earlier free-first Dockerized line). Not open.
6. **Python version pin** — repo on 3.9.0, brief implies 3.10+; confirm 3.11/3.12 target.
7. **M1 scope of SSO — ANSWERED:** deferred to M6/post-pilot (user confirmed 2026-11-20). M1 = email+password+MFA only. Not open.
8. **Audit/retention policy** — how long are audit logs and client assets retained post-cancellation?

### 9.2 Risks
| Risk | Impact | Mitigation |
|---|---|---|
| Remote execution on client machines (Adobe track) is high-risk: credential theft, unintended file access, privacy exposure | Severe | Consent-first design, scoped/time-boxed tokens, live visibility, one-click revoke, security-engineer gate, no pilot until threat model passed |
| Connectors marked "live" without real smoke tests | Client trust destroyed on first publish failure | Hard rule: `connector_contract_only` → `live_verified` only via passing live read/write smoke test + approval-gate enforcement |
| BYO-key model shifts provider outages onto tenant experience | Workflow failures outside platform control | Clear error surfacing, provider failover config per workspace, honest status page |
| Structured handoffs malformed by models → quality gate bottlenecks | Review queue overload | Strict contract checks, retry once, then route to human review; monitor validity rate as M4 KPI |
| Minimal AWS budget vs. isolation requirements | Weakened isolation | Isolation is non-negotiable; smallest footprint means one host + Postgres + SSM/KMS, never shared-tenant shortcuts |
| Adobe Developer Program/licensing delays stall M5b | Longest pole slips | Parallel track after M1; decision on accounts needed by M1 exit |
| Cost runway (~$0–100/mo) vs. LLM token spend on golden-brief CI | CI cost creep | Golden briefs cached/sampled in CI; full suite nightly, not per-commit, if needed |
| Repo hygiene (plaintext Fernet key in `.env`, DB in repo root, no git) | Secret leak | Phase 0 rotation is item #1; treat any committed key as compromised |

### 9.3 Contradictions found in source material (flagged, not silently resolved)
1. **Adobe integration model changed**: early plan memory says "FULL Adobe add-in (UXP/Express plugin, agents in-app)"; corrected 2026-11-19 to **agents operating real CC desktop apps on the client's computer**. This PRD uses the corrected model. Any ADR/architecture that assumes UXP-only must be re-framed.
2. **README capability claims vs reality**: README advertises image/video OpenAI-compatible interfaces and "live connectors catalogue"; in fact `data/connectors.json` marks every platform connector `connector_contract_only` and memory notes image/video/voice are partial/not implemented. PRD treats catalogue as *contract*, v1 as *live-verified* requirement.
3. **Spec vs repo**: Master spec implies Python ≥ 3.10+; repo runs 3.9.0 with 4/11 tests failing and the orchestration DAG mid-refactor. M0 exists for this reason.
4. **"Full agency" vs "runnable core"**: repo is a runnable foundation, not yet the 69-role live runtime; marketing language must not outrun M4.
5. **Budget vs ambition**: $0–100/mo AWS with true multi-tenant SaaS and live connectors is tight; milestone sequencing (not isolation) is the lever.

---

## 10. Non-goals & explicitly rejected alternatives

**Non-goals (v1):** mobile apps; on-prem; white-label; human marketplace; token resale; the additional (unnamed) department; public-agent app store; multi-language UI (English only); offline mode.

**Rejected alternatives:**
- **One-campaign pilot before full agency** — rejected by owner; full agency from round one.
- **Invite-only signup** — rejected; open self-serve signup with Stripe Checkout at launch (§5.5, §6.6).
- **Single-tenant / per-client deployments** — rejected; true multi-tenancy from day 1.
- **Platform-managed inference with token markup** — rejected; BYO-key subscription-only.
- **Export-only Adobe handoff** — rejected; corrected to on-client-machine real CC execution.
- **Cloud/API-only Adobe automation (UXP as the whole answer)** — superseded 2026-11-19; on-client execution is the model. An API/plugin may complement, but cannot replace, operating the real apps.
- **Shared-schema "soft" tenancy** — rejected; workspace isolation is mandatory, verified by tests.
- **Dark/neon "AI" UI** — rejected; LOCKED white/black, human, ChatGPT-like MT Advertising look.
- **Committing the platform to hard dates** — rejected; quality-first.

---

## 11. Locked decisions register (2026-11-18/19)

1. Full agency from day one (all 69 roles / 14 departments). 2. True multi-tenant SaaS from day 1. 3. BYO API keys, subscription-only; no token resale. 4. AWS, ~$0–100/mo run cost, smallest isolation-preserving footprint. 5. Quality-first, no hard date. 6. Adobe = agents operate real CC desktop apps on the client's machine, with consent/visibility/revocation/audit — not export-only, not API-only. 7. Additional department deferred out of v1. 8. UI LOCKED: friendly, human, white background + black text, ChatGPT-like/mtadv.com, MT Advertising brand; not "AI design" aesthetics. 9. Build team = AI agents. 10. Pilot client identity, Adobe accounts/licenses, RDS-vs-Docker Postgres — open questions (§9.1). Stripe default confirmed at launch; invite-only signup rejected in favor of open self-serve signup with Stripe Checkout (§5.5, §6.6, §10).

---

## Appendix A — Grounding in the current repo

**14 departments (agents/ and `data/agents.json`, 69 roles):** Agency Management (2), Client Services (3), Strategy & Planning (4), Research & Intelligence (4), Creative Department (6), Production & Studio (12), Media Department (4), Digital Marketing & Performance (7), Social Media & Content (6), PR & Communications (4), Customer Experience, CRM & Retention (5), Technology, Web & Digital Experience (5), Data, Analytics & Measurement (4), Finance, Commercial & Quality (3).

**23-step workflow (`CAMPAIGN_STEPS`, `src/agency_os/orchestration/mesh.py`), in dependency order:**
1. Account Director — "Translate the brief into scope, questions, success criteria and client risks"
2. Research Director — "Set the research plan, evidence standards and research questions"
3. Market Research Agent — "Research category, market, audience and demand signals" (deps: 2)
4. Competitor Intelligence Agent — "Map competitor positioning, campaigns, offers and whitespace" (deps: 2)
5. Consumer Insights Agent — "Develop evidence-backed audience tensions, needs and motivations" (deps: 3, 4)
6. Strategy Director — "Synthesize research into the strategic direction and positioning" (deps: 5)
7. Brand Strategist — "Define brand platform, proposition, message architecture and tone" (deps: 6)
8. Marketing Planner — "Set channel roles, funnel plan, objectives, KPIs and measurement approach" (deps: 6)
9. Executive Creative Director — "Create campaign territories and select a creative direction" (deps: 7, 8)
10. Art Director — "Translate the selected direction into visual system and art direction" (deps: 9)
11. Copywriter — "Create campaign copy, headlines, scripts and channel variants" (deps: 9)
12. Executive Producer — "Build production approach, asset list, schedule, dependencies and estimates" (deps: 10, 11)
13. Graphic Designer — "Create design specifications and production-ready design briefs" (deps: 10, 11)
14. Print Production Manager — "Create print/OOH adaptation and supplier-specification plan" (deps: 13)
15. Media Director — "Set media strategy, channel mix, budget logic and flighting" (deps: 8, 9)
16. Media Planner — "Build channel plan, audience, placements, budget and pacing" (deps: 15)
17. Social Media Director — "Set social channel strategy, content pillars and community approach" (deps: 8, 9)
18. Content Strategist — "Build editorial calendar and platform-native content plan" (deps: 17, 11)
19. Digital Marketing Director — "Set performance marketing plan, conversion architecture and test plan" (deps: 8, 15)
20. Analytics Director — "Define tracking, dashboard, attribution assumptions and reporting cadence" (deps: 8, 15, 19)
21. Creative Quality Controller — "Review creative consistency, brief compliance, claims and quality" (deps: 11, 12, 18)
22. Quality & Compliance Director — "Run final cross-discipline risk, compliance and deliverable review" (deps: 20, 21)
23. Managing Director — "Consolidate recommendation, decisions required and client-ready executive summary" (deps: 22)

Workflow ends at `awaiting_client_approval` with a workflow-bound approval record (`client_approval.final_campaign_package`); approval → `client_approved`, rejection → `revision_requested`; neither executes external actions.

**Connectors catalogue (`data/connectors.json`)** — providers: `openai_compatible`, `anthropic`, `google` (adapter_available); `nvidia_nim`, `minimax`, `deepseek`, `openrouter` (compatible-endpoint configuration). Platform connectors — meta, tiktok, youtube, linkedin, x, google_ads, hubspot, salesforce, wordpress, shopify, slack, google_drive — all currently `connector_contract_only`.

**Security posture today** — README warns the dashboard/API is a local development control plane: no production authn, tenant authorization, SSO, CSRF, rate limits, KMS, secrets rotation, backups/restore or pen testing; bind to localhost only. M0/M1 address this.

**UI baseline** — `web/index.html`: light theme default (`--bg:#ffffff`, `--ink:#0d0d0c`, white panels, subtle borders, green `#10a37f` accent), dark theme available via toggle/media query; title "MT Advertising — Agency OS"; keeps LOCKED brand direction.

**Known repo state (2026-11-18, unverified since)** — not a git repo; Python 3.9.0; 4 of 11 tests failing (async/DAG refactor mid-flight); plaintext Fernet key in `.env`; `agency_os.db` (114 KB) committed in root; no CI. M0 exists to fix exactly this.
