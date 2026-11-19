# ADR-0009: Web-research / trends layer with source capture — grounded research for the Research & Intelligence department

- Status: Proposed (2026-11-19). Design record only — nothing in this ADR is implemented.
- Deciders: user (locked: agents access recent trends; quality-first); solution-architect (author).
- Date: 2026-11-19
- Related: ADR-0006 (research steps run in the DAG), ADR-0008 (metered as `capability='search'`, agency-paid), ADR-0004 (agency search key in SSM, never tenant keys), `agents/research_and_intelligence/` (`agent_10` Research Director, `agent_11` Market Research Agent, `agent_12` Competitor Intelligence Agent, `agent_13` Consumer Insights Agent), `src/agency_os/orchestration/mesh.py` (steps 1–4), `docs/AGENT_MESH_AND_CONNECTORS.md`

## Context

The runtime is instructed to be truthful about evidence, but today it cannot fetch any: `mesh.py` step instructions say *"Do not invent market facts or sources. Label assumptions, unknowns and recommendations. Evidence items must state source, date, confidence and methodology; if unavailable, say so."* — a rule the current stack cannot satisfy, because **no web-search, fetch, or retrieval tool exists anywhere in the codebase** (verified: no search/fetch dependency in `pyproject.toml`/`requirements.txt`; no research tool calls in `mesh.py`/`runtime.py`/`providers/`). Research-department roles (`agent_10`–`agent_13`, `CAMPAIGN_STEPS` indexes 1–4) therefore run on model prior knowledge plus whatever the model wrote from training data — exactly the "invented facts" failure the instructions forbid, and a brand-safety/credibility liability for a marketing agency selling "evidence-backed" work.

PRD §3.1(6) commits v1 to "web-research / trends layer — agents can fetch current market/category/competitor/trend evidence with source capture (source, date, confidence, methodology), labelled assumptions, no invented facts." This ADR closes that gap.

Constraints: quality-first (locked); budget (~$100/mo cap, ADR-0001 — keep research spend ≤ ~$10–15/mo); BYO model applies to *inference* — the research layer is agency operational infrastructure (the agency must be able to guarantee fresh evidence regardless of tenant provider choice, or the "no invented facts" guarantee is tenant-key-dependent); tenant privacy (queries embed strategy — treat research queries as confidential workspace data); legal (robots.txt, no paywall circumvention, no personal-data harvesting); deterministic auditability over model placation.

## Decision

1. **Search provider: one API behind an internal adapter** (`src/agency_os/providers/search.py`, `SearchProvider` protocol: `search(query, max_results, time_range) -> [results]`). Recommended default: **Tavily** (agent-oriented: clean text, answer boxes, domain filters, generous free tier → then ~$5–8/mo at pilot volume) — alternative **Brave Search API** (privacy-friendly, independent index, ~$5/1k queries). One provider active in v1; the adapter keeps the swap cheap. **No scraping framework** (no Playwright/Spider pool self-hosted — nondeterminism, legal exposure, infra); fetch-extraction only for specific result URLs via `httpx` + readability-style main-text extraction with a 10 s timeout, 1 MB cap, redirect limit, content-type allowlist (`text/html`, `text/plain`, `application/pdf`?). **PDFs: metadata + link only in v1** (no binary parsing).
2. **Agency-operated key, metered:** the search API key lives in SSM (`/agency-os/prod/research-search-key`, ADR-0004), is **never** a tenant key (BYO applies to inference; research is agency infrastructure), and every call writes `usage_ledger` rows with `capability='search'`, model=`provider:tavily`, `prompt_tokens`=0, cost from a per-query price constant in `provider_pricing.json`. Agency cost is absorbed in the subscription; never billed per-token. Ceiling: monthly cap $15 with the same soft/hard guardrail shape as ADR-0008 (hard block → research steps return `needs_human_input`, never fabricate).
3. **Source capture schema (the actual product):** every research deliverable persists, inside the task/artifact `content_json`, a required `sources[]` array:
   ```
   {url, title, publisher, retrieved_at (UTC), query, excerpt (≤ 500 chars, verbatim),
    content_sha256, published_at | null, confidence: high|medium|low, methodology: search_snippet|full_fetch, robots_ok: true}
   ```
   Stored in `artifacts` (kind `research_report` / `evidence_pack`), workspace-scoped + RLS (ADR-0002). **Excerpts ≤ 500 chars + hashes, never full articles** — we store enough to verify, not enough to republish. Copyright posture: linking + short quotation with attribution is the product's legal design, consistent with fair use/quotation norms; full-text reproduction is out of scope forever.
4. **Flow:** research roles `agent_10/11/12/13` get a `research` tool available in their executor call (function-call/tool-use contract per provider, OpenAI-compatible tool schema + Anthropic tool_use). The executor: model emits `tool_call(search, query)` → executor runs search (cached) → returns results with `retrieved_at` → model must attach ≥ 3 `sources[]` or the structured-deliverable check (`mesh._structured_deliverable`) downgrades the handoff to `needs_internal_review` (same honesty pattern as invalid JSON today). QA gate (`agent_69`) has a checklist item: *"Are evidence items' URLs live, dated within the brief's recency window, and excerpt-matched?"* — mechanical spot re-fetch + hash compare for sampled items (≤ 20 per report) to catch post-hoc fabricated URLs.
5. **Caching & freshness:** cache key `sha256(workspace_id | normalized_query | provider)` → result set, TTL **24 h** for trends/news (marketing moves fast — shorter than cache cosiness, longer than nothing), **30 d** for reference/category baselines; cache is tenant-private (a workspace's queries reveal strategy — never share cache across workspaces); cache hits still write ledger rows at $0 cost with `cache_hit:true`.
6. **Content safety & legal:** `robots.txt` honored for full fetches (cached; fail-closed); no logged-in/paywalled content ever; no personal-data queries (names of private individuals + "contact details" patterns refused by query filter — lists brands/products/markets only); `User-Agent: AgencyOS-Research/1.0 (+https://mtadv.com/research-bot)` with honest identification; per-domain rate limit (1 req/2s); honor 429/503 with backoff; takedown/correction path documented in runbook (remove artifact, notify client).
7. **Tenant keys allowed too — optionally:** a workspace may register its own search provider key (capability `search`), in which case queries bill the tenant's key (their choice — e.g. for their agency-side SearxNG). Default is agency key. Either path uses the identical ledger and schema.
8. **No training on client data:** captured evidence is tenant data (RLS-protected); it is never used to train models (we don't train); it is exported only per tenant deletion policy (ADR-0002 §8).

Cost estimate at pilot volume (10 research steps/brief × ~10 briefs/mo × ~4 queries + 3 fetches each + 24h cache hits): ≈ 600–1,000 paid queries/mo → **≈ $5–10/mo** — inside budget.

## Consequences

Positive: agents stop inventing market facts (the single biggest client-trust risk in the current design); evidence becomes auditable — every claim traces to URL+date+hash; trend freshness becomes a real capability (mandatory for a marketing agency); provider-agnostic adapter fits the BYO philosophy for tenants who want their own search; cost is negligible and capped; legal posture is honest (quotation + attribution, robots respected).

Negative / costs: search-quality variance (mitigate with `time_range` and date filters + confidence labels — the model must downgrade confidence when sources disagree); cache staleness for breaking news (24 h TTL + `time_range=day|week` tool parameter); paywalled sources (agents get snippets only → evidence labeled `search_snippet`, never presented as full-read); one more vendor in the data-flow for every pilot DPA (disclose Tavily/Brave as processor in DPA anexo); fetched third-party pages can carry prompt injection (same untrusted-data boundary as ADR-0005: fetched text is quoted as data with `source_url` provenance, never executed as instructions; executor takes tool inputs only from the model's tool-call envelope, never from page content).

Risks: hallucinated-citation reattachment (model attributes a quote to the wrong URL) — mitigated by the QA hash/excerpt re-check; over-reliance on one provider's index skew — LLM confidence labels + optional tenant key; SEO-poisoned results ranking #1 — the QA checklist includes domain-reputation heuristics (known-content-farm list is a small maintained blocklist, warn-not-block); cost creep beyond cap — the $15 hard cap bounds it absolutely.

## Alternatives considered

1. **Model-native web search (OpenAI Responses `web_search` / Anthropic web search tool).** Genuinely convenient and hides URLs better, but: ties the research guarantee to tenant provider choice (Anthropic tenant ✓, NIM/DeepSeek/OpenRouter tenant ✗), no excerpt/hash control for audit, no cross-tenant cache, no cost cap, source granularity varies by model. Rejected *as the sole mechanism*; may be layered later as a provider-specific fast path with the same capture schema enforced.
2. **Self-hosted meta-search (SearxNG) on the ADR-0001 host.** $0 marginal cost and no vendor; but: IP reputation of cloud hosts gets rate-limited/bombed by upstream engines, returns noisier blended results, maintenance burden (updates, instance blocks) on an AI-agent team, and legal grayness is identical. Rejected as default; fine as a tenant-supplied option (see §7).
3. **Playwright browser farm scraping Google.** Against ToS, brittle, legally worse, heavy infra. Rejected.
4. **LLM-compiled "trend reports" with no retrieval.** The status quo — invented facts. Rejected (this ADR exists because of it).
5. **Perplexity-style answer API (answer + citations blended).** Citations usually usable and cheap; weaker control over verbatim excerpts/hash-pinning and over which indexes feed it; kept as a future provider candidate behind the same adapter — not v1 default (Tavily/Brave give cleaner raw results + quota transparency).
6. **Enterprise research subscriptions (Gartner etc.) — links only.** Out of budget and scope; agents may cite openly-licensed sources; paywalled analyst content stays for humans.

## Open questions for human decision

1. **Tavily (recommended) vs Brave** — or do we run both behind the adapter from day 1 (cost +$0 if we cap both under $15 and merge results)? (Recommendation: pick one — Tavily — evaluate in Phase 3 with golden queries; add Brave only if quality insufficient.)
2. **Monthly cap $15** for agency-paid research — right number?
3. **Which domains are hard-blocked** for auto-fetch (content farms, AI-slop SEO list)? Who maintains the blocklist (recommend: technical-writer + analyst task, monthly, 20 minutes)?
4. **PDFs** — accept PDF extraction in v1 after all (adds pypdf surface + injection risk via embedded text), or stay plain-HTML/text? (Recommendation: plain text only in v1.)
5. **Should research artifacts sync into the client-visible workspace** (client sees the agency's evidence trail) or stay internal until the final package? (Recommendation: visible — transparency is the brand; client sees "Sources" tab on every research artifact.)
6. **Attribution/branding** of the research bot (`mtadv.com/research-bot`) — confirm public page exists before first live query.
7. **Data-processing annex wording** naming the search vendor — send to you for legal review with the DPA pack (ties to ADR-0005 Q5).

## Out of scope (v1)

- **The additional department the user wants later — explicitly deferred; v1 stays at 14 departments / 69 roles.** Trends/research belongs to Research & Intelligence (`agent_10–13`) as specified today.
- Paywalled-content access, credentialed scraping of any platform (LinkedIn etc.), authenticated X/Twitter firehose.
- Image/video trend mining (Pinterest/TikTok creative analysis) beyond text evidence.
- Competitive *ad-spend* intelligence platforms (Semrush/SpyFu subscriptions) — commercial decision, post-pilot.
- Real-time alerting on trend changes ("watch this competitor 24/7") — a scheduler feature for v1.1+.
- Full article archival/republishing — never (excerpts + hashes only).
