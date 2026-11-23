# Accessibility Standards — Agency OS

**Status:** Draft (Phase 4+)
**Conformance target:** WCAG 2.1 Level AA
**Applies to:** All client-facing and operator-facing UI surfaces (`web/index.html`, login/approval/onboarding/connection screens added in Phase 4+, and any future admin UI).
**Owners:** Accessibility specialist (author), product designer (implementation), frontend engineer (verification), QA lead (regression testing).

---

## 1. Conformance target

- **WCAG 2.1 Level AA** is the minimum floor for all Agency OS UI.
- WCAG 2.2 AA success criteria are adopted where they are stricter than 2.1 AA and enjoy broad browser/screen-reader support (notably 2.4.11 Focus Appearance (Minimum) and 2.5.7 Dragging Operations).
- No conformance claim is made until the verification steps in Section 7 are completed and green.

## 2. Perceivable

### 2.1 Text alternatives (WCAG 1.1)

| Criterion | Requirement |
|---|---|
| 1.1.1 Non-text Content (A) | Every `img`, `svg`, `canvas`, `object`, and `embed` must have a text alternative. Decorative images must use `alt=""` (null alt) and be hidden from assistive technology (`aria-hidden="true"` where needed). Functional images (buttons, links) must have alt text describing the destination/action, not the image. |
| | The MT Advertising logo (`<img src="/mtlogo.png">`) must keep `alt="MT Advertising"`. |
| | Provider status icons, event dots, and status badges that convey meaning only through color must have an accompanying text label or accessible name. |

### 2.2 Time-based media (WCAG 1.2)

| Criterion | Requirement |
|---|---|
| 1.2.1 Audio-only and Video-only (prerecorded) (A) | Prerecorded audio-only content needs a transcript; prerecorded video-only needs an audio track or text description. |
| 1.2.2 Captions (prerecorded) (A) | All prerecorded video with audio must have captions. |
| 1.2.3 Audio description or media alternative (prerecorded) (A) | Provide an audio description or a text alternative that presents the visual information. |
| 1.2.4 Captions (live) (AA) | Live audio content must have captions. |
| 1.2.5 Audio description (prerecorded) (AA) | Prerecorded video content must have audio description. |

### 2.3 Adaptable (WCAG 1.3)

| Criterion | Requirement |
|---|---|
| 1.3.1 Info and Relationships (A) | Information, structure, and relationships conveyed visually must also be available programmatically or in text. Use semantic HTML (`<h1>`–`<h6>`, `<table>`, `<thead>`, `<tbody>`, `<th scope>`, `<ul>`, `<ol>`, `<li>`, `<fieldset>`, `<legend>`). Do not rely on visual position, font styling, or color alone to convey meaning. |
| 1.3.2 Meaningful Sequence (A) | DOM order must match visual reading order. Keyboard focus must move in a logical sequence. |
| 1.3.3 Sensory Characteristics (A) | Instructions must not rely solely on shape, size, visual location, orientation, or sound (e.g., "click the button on the right" or "the green button"). |
| 1.3.4 Orientation (AA) | Content must not restrict operation to a single display orientation unless essential. |
| 1.3.5 Identify Input Purpose (AA) | Where a field collects user data (name, email, address, etc.), use the appropriate `autocomplete` attribute value (e.g. `autocomplete="email"`, `autocomplete="given-name"`). |

### 2.4 Distinguishable (WCAG 1.4)

| Criterion | Requirement |
|---|---|
| 1.4.1 Use of Color (A) | Color must not be the only visual means of conveying information, indicating an action, prompting a response, or distinguishing a visual element. Status badges (green/amber/red) must also carry a text label or an icon with an accessible name. Error/success states must include text, not just color changes. |
| 1.4.2 Audio Control (A) | Any audio that plays automatically for more than 3 seconds must have a pause/stop mechanism or volume control independent of system volume. |
| 1.4.3 Contrast (Minimum) (AA) | Text and images of text must have a contrast ratio of at least **4.5:1** against their background. Large text (18pt+ or 14pt+ bold) must be at least **3:1**. UI components and graphical objects must be at least **3:1** against adjacent colors. |
| 1.4.4 Resize text (AA) | Text must be resizable up to **200%** without loss of content or functionality, using only browser zoom and without horizontal scrolling on a 320px-wide viewport equivalent. Avoid fixed `px` sizes for containers that clip when text grows; use relative units (`rem`, `em`, `%`) and flexible layouts. |
| 1.4.5 Images of Text (AA) | Use text styled with CSS rather than images of text, except where the image is essential (logo) or customizable. |
| 1.4.10 Reflow (AA) | Content must present without loss of information or functionality at a viewport width of **320 CSS pixels** (equivalent to 400% zoom at 1280px). No horizontal scrolling. |
| 1.4.11 Non-text Contrast (AA) | UI components and graphical objects must have a contrast ratio of at least **3:1** against adjacent colors. |
| 1.4.12 Text Spacing (AA) | Content must remain functional when a user overrides line height (≥1.5× font size), paragraph spacing (≥2× font size), letter spacing (≥0.12× font size), and word spacing (≥0.16× font size). Do not use `overflow: hidden` or fixed heights that clip spaced text. |
| 1.4.13 Content on Hover or Focus (AA) | Additional content appearing on hover/focus (tooltips, custom dropdowns) must be dismissible (Esc), hoverable, and persistent. |

## 3. Operable

### 3.1 Keyboard accessible (WCAG 2.1)

| Criterion | Requirement |
|---|---|
| 2.1.1 Keyboard (A) | All functionality must be operable through a keyboard interface without requiring specific timings for individual keystrokes. No functionality may be mouse-only. Custom widgets must be keyboard operable. |
| 2.1.2 No Keyboard Trap (A) | If keyboard focus moves into a component, it must be able to move out using standard keyboard keys (Tab, Shift+Tab, Esc, arrow keys). |
| 2.1.4 Character Key Shortcuts (A) | Single-character key shortcuts must be turnable off, remappable, or active only on focus. |

### 3.2 Enough time (WCAG 2.2)

| Criterion | Requirement |
|---|---|
| 2.2.1 Timing Adjustable (A) | For each time limit set by the content, the user must be able to turn it off, adjust it (up to 10×), or be warned before it expires and allowed to extend it. |
| 2.2.2 Pause, Stop, Hide (A) | Moving, blinking, scrolling, or auto-updating information must be pausable, stoppable, or hidable. Auto-updating content must allow the user to control frequency. |

### 3.3 Seizures and physical reactions (WCAG 2.1)

| Criterion | Requirement |
|---|---|
| 2.3.1 Three Flashes or Below Threshold (A) | Content must not flash more than three times per second. |

### 3.4 Navigable (WCAG 2.1)

| Criterion | Requirement |
|---|---|
| 2.4.1 Bypass Blocks (A) | Provide a mechanism to skip repeated blocks of content (e.g., a visually hidden "Skip to main content" link that becomes visible on focus). |
| 2.4.2 Page Titled (A) | Every page/view must have a descriptive `<title>`. Single-page view changes must update `<title>` and announce the change to screen readers. |
| 2.4.3 Focus Order (A) | Focusable components must receive focus in an order that preserves meaning and operability (logical DOM/tab order). |
| 2.4.4 Link Purpose (In Context) (A) | The purpose of each link must be determinable from the link text alone or from its programmatic context. Avoid "click here", "read more", "view". |
| 2.4.5 Multiple Ways (AA) | Provide more than one way to locate a page (e.g., navigation menu + search + sitemap). |
| 2.4.6 Headings and Labels (AA) | Headings and labels must describe topic or purpose. |
| 2.4.7 Focus Visible (AA) | Any keyboard-operable UI component must have a visible keyboard focus indicator. The default browser focus ring must never be removed (`outline: 0` / `outline: none` is prohibited). A custom `:focus-visible` ring must meet 2.4.11 (minimum contrast and size). |
| 2.4.8 Location (AA) | The user's current location within a set of pages must be visually indicated (active nav state, breadcrumbs, or `aria-current="page"`). |
| 2.4.11 Focus Appearance (Minimum) (AA — 2.2) | The focus indicator must have a contrast ratio of at least 3:1 against unfocused state, an area at least equal to a 2px perimeter around the component, and not be fully obscured by other content. |

### 3.5 Input modalities (WCAG 2.1)

| Criterion | Requirement |
|---|---|
| 2.5.1 Pointer Gestures (A) | Functionality that uses multipoint or path-based gestures must also be operable with a single pointer (click/tap). |
| 2.5.2 Pointer Cancellation (A) | For single-pointer interactions, the up-event must trigger the action, and there must be a way to abort or undo. |
| 2.5.3 Label in Name (A) | Accessible name of a component must contain the visible text label. |
| 2.5.4 Motion Actuation (A) | Functionality triggered by device or user motion must also be operable via standard UI controls and must be disableable. |
| 2.5.5 Target Size (AAA — 2.1) | Target size for pointer inputs should be at least 44×44 CSS pixels. Agency OS adopts **44×44 minimum touch targets** for all buttons and interactive elements on client-facing surfaces (see ADR-0007 §6.8 UI notes). |
| 2.5.6 Concurrent Input Mechanisms (AA) | Content must not restrict use of a particular input modality (mouse, keyboard, touch, stylus, voice). |

## 4. Understandable

| Criterion | Requirement |
|---|---|
| 3.1.1 Language of Page (A) | Every page must have a `lang` attribute on `<html>` identifying the default language. Agency OS is English-only: `<html lang="en">`. |
| 3.1.2 Language of Parts (AA) | Passages in other languages must be marked with `lang`. |
| 3.2.1 On Focus (A) | Receiving focus must not initiate a change of context (e.g., auto-submitting a form, opening a dialog, navigating). |
| 3.2.2 On Input (A) | Changing a setting must not initiate a change of context unless the user is advised beforehand. |
| 3.2.3 Consistent Navigation (AA) | Repeated navigation components must appear in the same relative order on every page. |
| 3.2.4 Consistent Identification (AA) | Components with the same functionality must be identified consistently. |
| 3.3.1 Error Identification (A) | Input errors must be identified and described to the user in text. |
| 3.3.2 Labels or Instructions (A) | Every form field must have a visible `<label>` (or `aria-label`/`aria-labelledby` where visible labels are not possible). Instructions must be provided where needed. |
| 3.3.3 Error Suggestion (AA) | If an input error is detected and suggestions for correction are known, they must be provided to the user. |
| 3.3.4 Error Prevention (Legal, Financial, Data) (AA) | For actions with legal/financial consequences, submissions must be reversible, checked for errors, or confirmed before execution. |

## 5. Robust

| Criterion | Requirement |
|---|---|
| 4.1.1 Parsing (A) | Markup must be valid: complete elements, no duplicate attributes, unique `id` values. |
| 4.1.2 Name, Role, Value (A) | All UI components must expose name, role, state, value, and properties to assistive technology. Native HTML elements (`<button>`, `<input>`, `<select>`, `<textarea>`) satisfy this by default; custom widgets need ARIA roles and states. |
| 4.1.3 Status Messages (AA — 2.1) | Status messages must be announced to screen readers without moving focus (`role="status"`, `aria-live="polite"`; alerts `role="alert"` or `aria-live="assertive"`). |

## 6. Agency OS-specific requirements

| Area | Requirement | WCAG reference |
|---|---|---|
| Keyboard shortcuts | Any keyboard shortcuts (e.g., `?` for help, `k` for search, `Esc` to close modals/tooltips) must be documented, discoverable, and disableable/remappable per 2.1.4. Shortcuts must not override browser or screen-reader shortcuts. | 2.1.4 |
| Focus indicators | All interactive elements must show a visible focus ring meeting 2.4.7 and 2.4.11. `:focus-visible` must be used rather than `:focus` where a mouse-specific style is undesired. `outline: 0` / `outline: none` is prohibited site-wide. | 2.4.7, 2.4.11 |
| Focus order | Logical tab order follows DOM order. Skip links must exist for repeated navigation (sidebar + topbar). | 2.4.1, 2.4.3 |
| Touch targets | Buttons and interactive elements must be at least 44×44 CSS pixels, with at least 8px spacing between adjacent targets where possible. | 2.5.5 (adopted) |
| Forms | Every `<input>`, `<select>`, `<textarea>` must have an associated `<label for="id">` (or `aria-label`/`aria-labelledby`). Error messages must be associated via `aria-describedby` and `aria-invalid="true"`. | 3.3.1, 3.3.2 |
| Modals/dialogs | Custom dialogs must trap focus, return focus to the trigger on close, be dismissible with Esc, and announce themselves (`role="dialog"`, `aria-modal="true"`, `aria-labelledby`). | 2.1.2, 4.1.2 |
| Dynamic updates | Toasts, live activity feeds, and status changes must use `aria-live` regions. Non-critical updates: `role="status"` / `aria-live="polite"`; critical errors: `role="alert"` / `aria-live="assertive"`. | 4.1.3 |
| Reduced motion | Animations (fade-in, slide-up, transitions) must respect `prefers-reduced-motion: reduce`. Motion must be pausable/stoppable per 2.2.2. | 2.2.2 |
| Color | White background (`#ffffff`) and near-black text (`#0d0d0c`) per the locked UI look. This combination exceeds 4.5:1 at all sizes. Dark-theme variant must also meet 4.5:1 / 3:1. Never use color alone to convey status. | 1.4.1, 1.4.3 |
| Text resizing | Font sizes must use relative units (`rem`, `em`, `%`) so text scales with browser settings. Containers must not clip at 200% zoom. | 1.4.4 |
| Page titles | Each view in the single-page app must update `<title>` to reflect the current view (e.g., "Live activity — MT Advertising • Agency OS"). | 2.4.2 |
| Images | The logo has `alt="MT Advertising"`. Decorative event dots and status indicators use `aria-hidden="true"`. Functional images describe action/destination. | 1.1.1 |

## 7. Verification methods

| Method | Frequency | Tooling / notes |
|---|---|---|
| Automated axe-core scan | CI, every PR | `axe-core` or `pa11y` against `web/index.html` and any new UI HTML. Zero critical/serious violations required to merge. |
| Keyboard-only navigation audit | Every release | Tab through all interactive elements; confirm no traps, visible focus, logical order. |
| Screen-reader audit | Every release | NVDA (Windows) + VoiceOver (macOS/iOS) + TalkBack (Android). Confirm labels, roles, states, live-region announcements. |
| Contrast check | Every design change | Verify 4.5:1 normal text, 3:1 large text/UI components using a contrast checker. |
| 200% text resize / 320px reflow | Every release | Browser zoom and narrow viewport; confirm no clipping or horizontal scroll. |
| Reduced-motion check | Every animation change | `prefers-reduced-motion: reduce` disables/ substitutes animations. |
| Manual form audit | Every form change | Labels, error association (`aria-describedby`/`aria-invalid`), announcement of errors. |

## 8. Out of scope for v1 standards

- WCAG 2.2 AAA criteria (except 2.5.5 target size adopted at AAA level for touch targets).
- Multi-language UI (Agency OS is English-only in v1).
- Native mobile apps (responsive web only).
- Sign language interpretation (1.2.6 AAA) and extended audio description (1.2.7 AAA).

---

**References:** WCAG 2.1 (https://www.w3.org/TR/WCAG21/), WCAG 2.2 (https://www.w3.org/TR/WCAG22/), ADR-0007 §6.8 UI notes, PRD_v1 §6.8 UI look-and-feel (LOCKED).