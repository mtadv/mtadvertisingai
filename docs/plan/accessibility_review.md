# Accessibility Review — Agency OS

**Status:** Draft (Phase 4+)
**Scope:** Current codebase UI — `web/index.html` (single-page dashboard) — and client-facing surfaces described in PRD_v1 §6.8 and ADR-0007 §6.8.
**Conformance target:** WCAG 2.1 Level AA
**Reviewer:** Accessibility specialist
**Date:** 2026-11-23
**Evidence base:** `web/index.html` read in full; `docs/PRD_v1.md` §6.8; `docs/adr/0007-identity-authn-rbac.md` §6.8 UI notes.

---

## 1. Current state assessment

### 1.1 What exists

- `web/index.html` is a single-page application (SPA) dashboard: sidebar navigation, topbar, and view sections (workspace, activity, agents, studio, connections).
- Default theme is white background (`--bg:#ffffff`) with near-black text (`--ink:#0d0d0c`), per the LOCKED UI look-and-feel.
- A dark-theme variant exists (CSS custom properties overridden via `data-theme="dark"` and `prefers-color-scheme`).
- Semantic HTML structure is partially present (`<aside>`, `<nav>`, `<main>`, `<header>`, `<section>`, `<table>`, `<thead>`, `<tbody>`, `<th>`, `<label>`, `<input>`, `<textarea>`, `<select>`, `<button>`, `<details>`).
- All interactive elements are native HTML (`<button>`, `<input>`, `<select>`, `<textarea>`, `<a>`), so keyboard focus and name/role/value come for free.

### 1.2 Strengths (already conformant)

| Item | Observation | WCAG ref |
|---|---|---|
| Color contrast (default theme) | `#0d0d0c` on `#ffffff` ≈ 15.9:1, far exceeding 4.5:1 normal / 3:1 large text. | 1.4.3 |
| Native interactive elements | Buttons, inputs, selects, textareas are native and keyboard operable by default. | 2.1.1, 4.1.2 |
| Page language | `<html lang="en">` present. | 3.1.1 |
| Image alt text | Logo image has `alt="MT Advertising"`. | 1.1.1 |
| Headings | Heading hierarchy used (`<h1>`, `<h2>`, `<h3>`). | 1.3.1, 2.4.6 |
| Labels on form fields | Visible `<label class="label">` elements present on most inputs. | 3.3.2 |
| Focus visible (default) | No `outline: 0` / `outline: none` found in CSS; native focus rings apply. | 2.4.7 |
| Reduced motion preference | Dark-theme media query present; no `prefers-reduced-motion` handling yet (see issues). | 2.2.2 |

### 1.3 Gap summary

The dashboard is **not yet WCAG 2.1 AA conformant**. The largest gaps are: missing skip link, missing visible focus styling customization, no `aria-current` on active nav, unlabelled icon-only elements, no live-region announcements for dynamic content (toast, activity feed, media jobs), no page-title updates on view change, missing `aria-describedby`/`aria-invalid` on form error states, and the `prompt` textarea lacking an associated `<label>`. The locked white/black color scheme satisfies contrast, but status colors (green/amber/red) are used with color-only meaning in places.

---

## 2. Issues found

Each issue lists the location, description, WCAG criterion, impact, and reproduction steps.

### Issue A1 — No skip-to-main-content bypass block
**Location:** `web/index.html`, `<body>` / shell layout.
**Description:** Repeated navigation (sidebar + topbar) precedes main content on every view, but there is no mechanism to skip blocks. Keyboard users must tab through the full sidebar and topbar on every view change.
**WCAG:** 2.4.1 Bypass Blocks (A).
**Impact:** Keyboard and screen-reader users incur excessive tabbing on every navigation.
**Reproduction:** Open `web/index.html`, press Tab repeatedly from page load; observe focus moving through every sidebar nav button and topbar control before reaching main content.

### Issue A2 — No visible custom focus indicator (rely on browser default only)
**Location:** `web/index.html` — all `.nav button`, `.button`, `.theme`, `.plain`, `.field-select`, `.input` elements.
**Description:** Focus styling relies entirely on the browser default focus ring. No `:focus-visible` ring is defined, and no custom focus style guarantees 2.4.11 (contrast + non-obscured). The `.prompt:focus-within` rule exists but individual controls lack a guaranteed visible ring.
**WCAG:** 2.4.7 Focus Visible (AA), 2.4.11 Focus Appearance (Minimum) (AA, WCAG 2.2).
**Impact:** Keyboard users cannot reliably see where focus is; custom focus styles may be low-contrast or obscured.
**Reproduction:** Tab through the page; inspect whether every focusable element shows a clear, high-contrast focus indicator that is not obscured.

### Issue A3 — Active navigation not exposed to assistive tech
**Location:** `web/index.html`, `.nav button.active`.
**Description:** The active nav button is styled visually (`.active` class) but has no `aria-current="page"` or `aria-selected="true"`, so screen-reader users cannot determine the current location.
**WCAG:** 2.4.8 Location (AA).
**Impact:** Screen-reader users cannot tell which view is active.
**Reproduction:** With a screen reader on, navigate between views; confirm whether the active view is announced.

### Issue A4 — Unlabelled icon-only controls
**Location:** `web/index.html` — `.nav button` contains `<i class="dot"></i>` icon-only elements; `.theme` button contains `◐` text; status `.event-dot` elements.
**Description:** Icon-only controls and purely decorative dots lack accessible names or are not hidden from assistive technology. The `.dot` spans inside nav buttons convey active/inactive state visually only.
**WCAG:** 1.1.1 Non-text Content (A), 4.1.2 Name, Role, Value (A).
**Impact:** Screen-reader users hear unlabeled or ambiguous controls.
**Reproduction:** Screen reader focus on a nav button; check whether the dot/active state is conveyed.

### Issue A5 — Prompt textarea lacks an associated `<label>`
**Location:** `web/index.html`, `<textarea id="brief">`.
**Description:** The brief textarea has a `placeholder` but no `<label for="brief">` or `aria-label`/`aria-labelledby`. Placeholders are not a substitute for labels.
**WCAG:** 3.3.2 Labels or Instructions (A).
**Impact:** Screen-reader users do not know the purpose of the field.
**Reproduction:** Screen reader focus on the textarea; check whether a label is announced.

### Issue A6 — Dynamic content not announced (toast, activity, media jobs)
**Location:** `web/index.html` — `#toast` element, `#eventFeed`, `#messageFeed`, `#mediaJobs`, `#reviewBox`, `#providerResult`, `#clientResult`.
**Description:** Dynamic updates (toast notifications, new activity events, media job status, approval requests) are injected into the DOM without `aria-live` regions or `role="status"`/`role="alert"`. Screen-reader users are not notified of changes.
**WCAG:** 4.1.3 Status Messages (AA).
**Impact:** Screen-reader users miss time-sensitive information (errors, approval requests, job completion).
**Reproduction:** Trigger a toast (e.g., click an action with an error) with a screen reader; observe whether the message is announced.

### Issue A7 — Page title not updated on view change
**Location:** `web/index.html` — `setView()` JavaScript updates `#viewTitle` and `#crumbDetail` but not `document.title`.
**Description:** `<title>MT Advertising — Agency OS</title>` is static. View changes (workspace → activity → agents → studio → connections) do not update the page title.
**WCAG:** 2.4.2 Page Titled (A).
**Impact:** Screen-reader users and browser tabs do not reflect the current view.
**Reproduction:** Change views; observe `document.title` remains unchanged.

### Issue A8 — Form errors not programmatically associated
**Location:** `web/index.html` — `saveClient()`, `decideApproval()`, `generateMedia()`, `saveProvider()` throw errors shown via `toast()` only; inputs receive no `aria-invalid="true"` and no `aria-describedby` error text.
**Description:** Validation errors are conveyed only via a toast (see A6) and are not linked to the offending field. No `aria-invalid` or inline error text with `aria-describedby`.
**WCAG:** 3.3.1 Error Identification (A), 3.3.3 Error Suggestion (AA).
**Impact:** Screen-reader users cannot associate errors with fields; keyboard users cannot navigate to the errored field.
**Reproduction:** Submit the client workspace form with empty name/ID; observe the toast only, no field-level error association.

### Issue A9 — Status conveyed by color alone
**Location:** `web/index.html` — `.status` spans (green/amber/red), `.status-implemented`/`.status-pending`/`.status-not-yet`, `.event-dot` colors.
**Description:** Status (ready/running/failed, implemented/pending/not-yet) is conveyed through color (green/amber/red) with a text label in most cases, but the `.dot` elements and some status indicators rely on color alone without an icon or text alternative for the state itself.
**WCAG:** 1.4.1 Use of Color (A).
**Impact:** Color-blind users may not distinguish status from color alone where no text label exists.
**Reproduction:** View the provider table and activity feed; identify any status communicated only by color.

### Issue A10 — No reduced-motion handling
**Location:** `web/index.html` — `@keyframes fadeIn`, `@keyframes slideUp`, CSS `transition` on `*` (`transition: background-color 0.2s, border-color 0.2s;`).
**Description:** Animations and transitions run regardless of `prefers-reduced-motion: reduce`. No media query disables or reduces motion.
**WCAG:** 2.2.2 Pause, Stop, Hide (A).
**Impact:** Users with vestibular disorders may experience discomfort from motion.
**Reproduction:** Enable `prefers-reduced-motion: reduce` in the OS/browser; observe that fade-in/slide-up animations still run.

### Issue A11 — Touch targets may be below 44×44 CSS pixels
**Location:** `web/index.html` — `.nav button` (padding 10px 12px, font-size 14px), `.theme`/`.plain` (padding 6px 12px, font-size 13px), `.dot` (6×6px).
**Description:** Some interactive elements (theme toggle, plain buttons, nav dots) may be smaller than the adopted 44×44 CSS pixel minimum touch target.
**WCAG:** 2.5.5 Target Size (AAA — adopted by Agency OS).
**Impact:** Users with motor impairments or on touch devices may miss small targets.
**Representation:** Measure computed size of `.theme` and `.plain` buttons and `.dot` elements.

### Issue A12 — Skip/landmark structure incomplete
**Location:** `web/index.html` — `<aside class="sidebar">`, `<main class="content">`, `<header class="topbar">`.
**Description:** Landmarks are partially present (`<aside>`, `<nav>`, `<main>`, `<header>`) but `<main>` lacks an `id` that a skip link could target, and there is no `aria-label` on the `<nav>` to distinguish it if multiple navs are added later.
**WCAG:** 1.3.1 Info and Relationships (A), 2.4.1 Bypass Blocks (A).
**Impact:** Screen-reader landmark navigation is less precise.
**Reproduction:** Screen reader rotor/landmarks list; check landmark labels.

### Issue A13 — `dev-token` hard-coded in frontend (security, not WCAG)
**Location:** `web/index.html`, `api()` function line `const token = "dev-token";`.
**Description:** Not an accessibility issue per se, but noted because the frontend sends a hard-coded bearer token; unrelated to WCAG. Listed for completeness only; out of scope for this review.
**WCAG:** N/A.
**Impact:** N/A (security domain).

---

## 3. Remediation plan

### Phase A — Fix critical keyboard/screen-reader blockers (must fix before AA claim)

| # | Issue | Fix | WCAG | Effort |
|---|---|---|---|---|
| A1 | No skip link | Add a visually-hidden "Skip to main content" link as the first focusable item in `<body>`, targeting `#main` (add `id="main"` to `<main class="content">`). Make it visible on focus. | 2.4.1 | Low |
| A2 | Focus indicator | Add a `:focus-visible` rule with a high-contrast ring (e.g., 2–3px solid `#0d0d0c` on light, `#ffffff` on dark, with offset) for all interactive elements. Never use `outline: 0`/`outline: none`. | 2.4.7, 2.4.11 | Low |
| A3 | Active nav not exposed | Add `aria-current="page"` to the active `.nav button`; update dynamically in `setView()`. | 2.4.8 | Low |
| A4 | Unlabelled icons/dots | Add `aria-label` to icon-only controls or `aria-hidden="true"` to decorative `.dot` spans; ensure the active state is announced via `aria-current` (A3) rather than the dot. | 1.1.1, 4.1.2 | Low |
| A5 | Prompt label | Add `<label for="brief">` (visible) or `aria-label` on the `#brief` textarea. | 3.3.2 | Low |
| A6 | Live regions | Add `role="status" aria-live="polite"` to `#toast`; `aria-live="polite"` regions for `#eventFeed`/`#messageFeed`/`#mediaJobs` updates; `role="alert"` for critical errors. | 4.1.3 | Medium |
| A7 | Page title | Update `document.title` in `setView()` to reflect the current view (e.g., "Live activity — MT Advertising • Agency OS"). | 2.4.2 | Low |
| A8 | Field-level errors | Add `aria-invalid="true"` on errored inputs and `aria-describedby` pointing to inline error text; announce via live region. | 3.3.1, 3.3.3 | Medium |
| A9 | Color-only status | Ensure every status has a text label or icon with an accessible name; do not rely on the colored dot alone. | 1.4.1 | Low |
| A10 | Reduced motion | Add `@media (prefers-reduced-motion: reduce)` that disables/shortens `fadeIn`, `slideUp`, and `transition` rules. | 2.2.2 | Low |
| A11 | Touch targets | Enforce minimum 44×44 CSS pixel touch targets on all buttons/interactive controls; adjust padding/min-size on `.theme`, `.plain`, nav buttons. | 2.5.5 | Low |
| A12 | Landmarks | Add `id="main"` to `<main>` (target for skip link); add `aria-label` to `<nav>` if multiple navs exist. | 1.3.1, 2.4.1 | Low |

### Phase B — Verification and conformance evidence

| # | Activity | Method | Target |
|---|---|---|---|
| B1 | Automated scan | Run axe-core / pa11y against `web/index.html` in CI. | Zero critical/serious violations |
| B2 | Keyboard audit | Tab through all views; confirm no traps, visible focus, logical order. | All controls reachable |
| B3 | Screen-reader audit | NVDA + VoiceOver + TalkBack; confirm labels, roles, live-region announcements. | All dynamic content announced |
| B4 | Contrast check | Verify 4.5:1 normal / 3:1 large text / 3:1 UI components in both themes. | Pass |
| B5 | Resize/reflow | 200% text resize + 320px viewport; no clipping or horizontal scroll. | Pass |
| B6 | Reduced motion | `prefers-reduced-motion: reduce` disables motion. | Pass |
| B7 | Form audit | Labels, error association, error announcement. | Pass |

### Phase C — Future UI surfaces (Phase 4+)

Apply the same standards + review checklist to all new client-facing/operator UI: login, signup, approval inbox, connections, billing, onboarding, and any admin screens added in Phase 4+. Each new form must have labels, error association, live-region announcements, and visible focus.

---

## 4. Priority ranking

**P0 (block AA conformance — fix first):**
1. A1 — Skip link / bypass blocks (2.4.1)
2. A2 — Visible focus indicator (2.4.7, 2.4.11)
3. A5 — Prompt textarea label (3.3.2)
4. A7 — Page title on view change (2.4.2)
5. A6 — Live regions for dynamic content (4.1.3)

**P1 (serious — fix before claim):**
6. A3 — `aria-current` on active nav (2.4.8)
7. A4 — Labelled/hidden icons and dots (1.1.1, 4.1.2)
8. A8 — Field-level error association (3.3.1, 3.3.3)
9. A9 — Color-only status (1.4.1)
10. A10 — Reduced motion (2.2.2)

**P2 (adopted Agency OS standard — fix before claim):**
11. A11 — 44×44 touch targets (2.5.5 adopted)
12. A12 — Landmark labels / skip-link target (1.3.1, 2.4.1)

**Out of scope for this review:**
- A13 — `dev-token` hard-coded token (security domain; tracked in ADR-0007 / security review).

---

## 5. Verification status

- Automated scan: **not yet run** (no axe-core/pa11y configured in repo).
- Keyboard-only navigation: **not yet performed**.
- Screen-reader audit: **not yet performed**.
- Contrast check: default theme verified by inspection (`#0d0d0c` on `#ffffff` ≈ 15.9:1); dark theme not yet instrument-tested.
- Resize/reflow: **not yet tested**.
- Reduced motion: **not yet implemented** (issue A10 open).
- Conformance claim: **not made** — the codebase is not yet WCAG 2.1 AA conformant.

---

## 6. Assumptions and open questions

- The primary UI surface for Phase 4+ review is `web/index.html`. New login/approval/onboarding screens are planned per ADR-0007 but do not yet exist in code; they will be reviewed against these standards when added.
- Agency OS adopts WCAG 2.2 2.5.5 (44×44 touch targets) as an internal standard even though it is AAA in WCAG 2.1, per ADR-0007 §6.8 UI notes ("44px touch targets for approval buttons").
- Dark theme is available but not the default; both themes must meet contrast requirements.
- Open question: whether an automated accessibility test will be added to CI (`.github/` workflows) as part of Phase 4+.

---

## 7. References

- WCAG 2.1: https://www.w3.org/TR/WCAG21/
- WCAG 2.2: https://www.w3.org/TR/WCAG22/
- PRD_v1 §6.8 UI look-and-feel (LOCKED)
- ADR-0007 §6.8 UI notes
- `docs/plan/accessibility_standards.md` (companion standards document)