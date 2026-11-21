# ADR-0008: BYO-key provider gateway — capability declarations, per-call capability enforcement, cost metering (no token resale)

- Status: Proposed (2026-11-19). Design record only — nothing in this ADR is implemented.
- Deciders: user (BYO-key/subscription-only/no-resale locked 2026-11-18); solution-architect (author).
- Date: 2026-11-19
- Related: ADR-0003, ADR-0004 (KMS encryption context), ADR-0006 (gateway call site in executor), ADR-0007 (capabilities per role), `src/agency_os/providers/gateway.py`, `src/agency_os/providers/openai_compatible.py`, `src/agency_os/providers/anthropic.py`, `src/agency_os/providers/gemini.py`, `src/agency_os/api.py` (`POST /providers/credentials`), `data/connectors.json`

## Context

What exists today (read in-repo):

- `providers/gateway.py` — a dispatcher: `adapter()` maps `'openai_compatible' | 'anthropic' | 'google'` → provider classes; `run()` calls `complete()`; `generate_image`/`submit_video` check `hasattr` and delegate. No capability validation before dispatch, no usage recording, no pricing, no budgets, no retries/backoff (retry decision belongs to ADR-0006).
- `api.py::POST /providers/credentials` — saves key (Fernet, ADR-0004) + `provider_profiles` row (`provider_kind`, `capabilities[]`, `generation_config` with e.g. `image_path`, `video_submit_path`); `GET /providers` lists profiles with capabilities. Capabilities default to `['text']`. There is **no voice** provider wired (PRD requires text/image/video/**voice** for v1) and **no price data anywhere** — `response.usage` is passed through in task outputs but never persisted to a ledger.
- `data/connectors.json` — catalogue of `model_providers` (openai_compatible, anthropic, google, nvidia_nim, minimax, deepseek, openrouter…), each with `capabilities` and `status: adapter_available | configure_compatible_endpoint_per_model`, plus platform connectors marked `connector_contract_only`. **No provider is verified live** (README/docs honesty boundary).
- `mesh.py` instructions already demand evidence + no invented facts, and return `usage` in task outputs — but nothing aggregates, caps, or displays spend; a tenant's BYO key can be burned silently at 23 steps × N revisions.
- Locked commercial model: tenant pays own provider invoices; MT Advertising charges subscription; **the platform never resells tokens**. Metering exists to (a) show the tenant their fair-share cost, (b) protect tenant keys from runaway loops, (c) give MT Advertising cost visibility for pricing the subscription — never to skim margin on inference.

## Decision

1. **Capability declarations are mandatory and machine-checked.** Each `provider_profiles` row declares `capabilities` (`text|json|image|video|audio`) + `default_model` + `generation_config` (endpoint paths, async polling contract for video). The gateway gains a `capabilities(kind, model)` resolution — capabilities are per **provider+model**, not per provider: NIM/OpenRouter-style compatible endpoints vary by model, so the profile stores the *granted* set and the UI edits it explicitly (never trust the preset defaults blindly — presets in `web/index.html` PROVIDER_PRESETS remain convenience, not source of truth).
2. **Gateway enforces before dispatch:** `run/generate_image/submit_video/submit_voice(kind, capability='image', …)` raises `CapabilityNotEnabled` (HTTP 400) unless the profile grants it; `api.py` maps that to a clean client error ("Provider 'X' is not configured for image. Update its capabilities when saving the key."). Capability check order: auth (ADR-0007 membership) → workspace provider credential exists → KMS decrypt (ADR-0004, cached ≤15 min) → capability granted → rate/budget check → dispatch.
3. **Usage ledger (metering, never charging):** new table `usage_ledger(id TEXT PK, workspace_id TEXT NOT NULL + RLS, workflow_id TEXT NULL, task_id TEXT NULL, provider_id TEXT, model TEXT, capability TEXT, prompt_tokens INT, completion_tokens INT, total_tokens INT, cost_estimate_microusd BIGINT, created_at TIMESTAMPTZ)` — one row per provider call (and per async submit for video/voice; completion polling attributed to the same job). `cost_estimate` = tokens × price from a new **`data/provider_pricing.json`** (checked in, versioned, each entry `{provider, model, input_per_mtok, output_per_mtok, currency:"USD", as_of:"2026-11"}` — maintained manually monthly by an ops task; every UI surface labels cost as **estimate**; unknown models → `NULL` estimate, never a made-up number).
4. **Rollups & visibility:** SQL view `usage_monthly_by_workspace` (workspace × month × capability × Σ tokens, Σ estimate). Surfaced as: (i) workspace **"Usage & estimated cost"** card (current month vs. cap, top driver), (ii) operator cross-tenant aggregate (audit-tagged reads), (iii) `GET /usage?month=` endpoint returning that JSON for the dashboard. **White/black MT Advertising UI** per locked look-and-feel; numbers with "Estimate — your provider bills you; we don't" microcopy. No token balances stored, no prepaid anything.
5. **Spend guardrails (protect the tenant's key, not the platform's margin):** optional per-workspace `monthly_budget_microusd` (NULL = unlimited default for pilot, settable by workspace_admin); soft warning at 80% (email + in-app badge + audit event), hard block at 100% (provider calls refused with 402-class error and `needs_human` event; never auto-overrides; workspace_admin can raise the cap or disable it). Additionally, a **concurrency cap** (default 2 in-flight generated-media jobs per workspace) and a **step-retry cap** interaction (retries consume ledger rows too).
6. **Voice provider:** implement `providers/voice_base.py` contract (`submit/synthesize(audio)/poll/result`) mirroring video's async shape; wire one OpenAI-compatible TTS candidate behind the same capability matrix; voice artifacts stored as media_jobs `modality='audio'` (enum widened; migration included in ADR-0003 chain). Do not promise a specific vendor until its adapter passes a live smoke test (README honesty boundary).
7. **No resale, ever — enforced structurally:** platform holds no provider accounts except documented *agency-operational* keys for the web-research layer (ADR-0009; e.g. search API) which are metered identically as `capability='search'` under an internal pseudo-workspace or tagged `payer='agency'`; billing/subscription logic (Stripe, when approved) touches `usage_ledger` only for pricing evidence, never as a charge meter on inference. The codebase must contain no path from `usage_ledger` rows to a payment amount on an invoice line for model tokens.
8. **Connector-capability note:** platform connectors (Meta/Google Ads/…) are *not* model providers and must never pass through this gateway's "key" path; they get their own OAuth credential store + `connectors` ADR when Phase 5a starts. `connections.config_json` must never contain secrets — audit this field's writers now (`save_connection` accepts arbitrary `config` dict — flag to security-engineer; redact patterns at write time).

## Consequences

Positive: tenants see true cost; runaway agent loops become dollars-aware-blocked instead of silent $4k invoice shock; support burden drops ("why is my key rate-limited?" answerable from the ledger); subscription pricing discussions get honest data; zero new infrastructure cost; reinforces the no-resale commitment with a mechanical check (no code path exists).

Negative / costs: pricing table drifts (mitigate: `as_of` date shown in UI; CI lint warns if entries > 35 days old); estimates can be badly wrong for compatible endpoints with caching/batching discounts — acceptable, labeled as estimate; ledger write per call adds latency (single INSERT — negligible); hard-block behavior will at some point annoy a power user at 100% mid-campaign — that's the intended protective behavior, documented and instantly adjustable by their admin.

Risks: tenant blames platform for provider invoice (mitigate: microcopy + export button; DPA wording); `provider_pricing.json` becomes a competitive-intel channel if published — keep repo private or public-read carefully; metering of async video on *completion polls* can double-count if naive — design polling attribution explicitly (submit = 1 ledger row with full-request estimate; result callback adds final token truth where API gives it).

## Alternatives considered

1. **Per-tenant prepaid credit system (prepaid tokens).** That *is* token resale with extra steps — violates the locked commercial model. Rejected, structurally.
2. **Pass-through invoice reconciliation from provider APIs (fetch tenants' OpenAI bills).** Requires their billing creds (no), is per-provider bespoke hell, and arrives monthly not real-time. Rejected.
3. **No metering at all ("tenants watch their own provider dashboards").** Cheapest, but fails spend-guardrail duty of care for agentic loops and makes the usage card empty; violates locked quality-first on the "protect the client" axis. Rejected.
4. **Charge per token through Stripe.** Resale. Rejected without re-litigating.
5. **Full observability stack (OpenTelemetry + Langfuse self-host).** Powerful but heavy for v1; ledger + structured logs + CloudWatch is enough until Phase 6; Langfuse noted as future option if agent-level traces are demanded by enterprise buyers.

## Open questions for human decision

1. ~~**Stripe vs other billing provider** (default recommendation: Stripe — subscription only, meters off) — decision needed before Phase 6; not needed for ADR-0008 code to land.~~ — **RESOLVED 2026-11-20: Stripe confirmed as billing provider.** Subscription-only, no token resale. Stripe relationship begins at open self-serve signup (M6/pilot); `usage_ledger` remains metering/visibility evidence for pricing tiers, never a payment meter.
2. **Default pilot budget**: unlimited (recommended for first friendly tenant with weekly check-ins) or a hard $ ceiling from day 1? (Suggest: set `$25`/mo hard cap default for pilot, raisable by client admin — demonstrates the guardrail works.)
3. **Which provider carries the agency-operational search research key** (ADR-0009) and its monthly cap (suggest $10).
4. **Voice**: which provider is the *reference* for the voice adapter in Phase 3 (OpenAI/NIM/ElevenLabs-style, subject to live smoke test)? And is voice in v1's launch bar or fast-follow? (PRD says v1; confirm provider choice so the adapter exists.)
5. **Ledger retention**: 25 months then anonymize? (Aligns with accounting + GDPR; confirm.)
6. **Do we display each tenant's estimate to their workspace_admin only, or all members?** (Recommendation: admin + all members read-only — transparency builds trust; but members must never see keys.)
7. **Currency**: USD only in v1 UI (recommend), or locale formatting? (Recommend USD + note.)

## Out of scope (v1)

- **The additional department the user wants later — explicitly deferred; v1 stays at 14 departments / 69 roles.** No capability kinds beyond text/json/image/video/audio.
- Token resale, reselling, markup — permanently, not just v1 (structural, per locked decision).
- Automatic price scraping/ingestion from providers (manual `provider_pricing.json` + monthly review task is the honest v1).
- Chargeback/invoice dispute tooling; provider credit-balance polling.
- Cross-provider failover/routing (e.g., auto-switch OpenRouter→NIM on 429) — nice, later; adds magic tenants didn't consent to.
- Per-agent (role-level) micro-budgets — workspace-level cap only in v1.
