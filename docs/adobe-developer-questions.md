# Adobe / CC — Questions to Resolve Before Phase 5b (on-client-machine track)

- Date: 2026-11-19
- Status: **Draft for the owner (MT Advertising) to send / raise with Adobe.** Not legal advice.
- Locked model (2026-11-19): the agency's agents operate the **actual Adobe Creative Suite desktop applications on the client's own computer**, using the **client's CC license and session**. No inbound network ports; outbound-only, time-boxed, consented sessions; client can kill at any time. See `docs/adr/0005-adobe-on-client-machine.md`.

## Context for Adobe
We operate an AI-agent marketing agency. For the "finalizer / art-direction" tier of work, our agent software would drive Adobe desktop applications (Photoshop, Illustrator, InDesign, Premiere, After Effects, Express — whichever the client has licensed) on the client's own machine, at the client's explicit request, with the client present or having granted an attended, time-boxed session. We want to know what Adobe permits and supports before we build anything.

## Questions for Adobe

### Licensing & EULA
1. Does the Adobe CC EULA permit automated/scripted operation of desktop applications by third-party software (including AI-driven agents) acting at the direction of the licensee (the client)? Which clauses govern this?
2. Is there a distinction between (a) the client's own scripts/plugins, (b) a vendor agent running under the client's supervision, and (c) unattended automation? What approvals does each require?
3. Does agent-driven use require any specific Adobe program membership (Adobe Developer Program / Exchange Partner / ISV agreement)? Which tier, and what are the fees?
4. Can our client's existing CC subscription (individual/teams/enterprise) be used for this, or does enterprise deployment require Admin Console whitelisting / managed plugin distribution?
5. If MT Advertising maintains its own internal CC seats solely for QA of the agent runner, what license type is appropriate?

### Technical integration
6. What is Adobe's sanctioned interface for third-party automation of desktop apps on the client machine today: UXP scripting, CEP/ExtendScript (legacy), UXP plugins with persistent storage, or the (newer) in-app automation APIs? Per-application support matrix (PS / AI / ID / PR / AE / Express)?
7. Are there rate limits, session rules, or telemetry/consent dialogs an automated session will trigger that we must design around (e.g., activation prompts, trial nags, crash recovery dialogs)?
8. Does Adobe offer a supported headless/CLI mode for batch jobs (e.g., Photoshop UXP batch, `photoshop -batch`), or is interactive desktop always required for the target version?
9. For Premiere/After Effects/Express video work, what is the current automation story versus image-family apps? Any roadmap we should align to rather than build against legacy APIs?
10. Is there an official Adobe position on computer-use/vision-model control of CC desktop apps (screen understanding + input injection)? Tolerated, unsupported, or prohibited?
11. What telemetry does CC emit during automated sessions, and does the client need to opt out of anything for the work to be confidential client material?

### Distribution & marketplace
12. If we ship a client-side "agent runner" that injects UXP scripts into CC, does it need Adobe signing/review before deployment to client machines, even if private (never listed in Exchange)?
13. Are there Adobe enterprise controls (Admin Console, package whitelisting, plugin blocklists) that would block our runner on managed client machines — and what do we tell IT departments to allow?
14. Does Adobe require disclosure to end clients that an AI agent operated the application, and if so, in what form?

### Data & privacy
15. When agents drive CC on client files, which file types/locations may leave the machine (if any) under our intended design — and does Adobe's position differ if everything stays local?
16. Any DPA/enterprise agreement needed for clients in regulated industries (healthcare/finance/government) where the creative assets themselves are confidential?

## What we will tell clients (draft)
- The agent never opens inbound network connections; it dials out to our control plane only during a session the client explicitly grants.
- Sessions are time-boxed, attended by default, visible (the client sees the app being driven), and revocable instantly (kill switch ≤10s).
- The client's own CC license, login and plugins are used; MT Advertising never stores the client's Adobe credentials.
- Originals are never mutated in place; edits happen on a worktree copy; every action is hash-chained into an audit log the client can read.
- Off-session, the agent runner has zero capability — no background access, no cached credentials.

## Owner action items
- [ ] Decide: pursue Adobe Developer Program / Partner conversation (recommended: yes, before any 5b implementation).
- [ ] Send the 16 questions above (or a trimmed set) to Adobe via your account manager or the Adobe Developer support channel.
- [ ] Confirm pilot client identity and that they accept agent operation on their machine (consent form + revocation demo).
- [ ] Confirm OS targets for the runner (macOS + Windows assumed).
- [ ] Decide whether attended sessions may ever run unattended (default: never).
- [ ] Decide artifact-sync default (default: OFF — files stay on the client machine until the client approves delivery).
