---
title: RFC-001 Desktop UI redesign
status: Implemented      # Draft | In review | Accepted | Rejected | Withdrawn | Implemented
owner: Richard Gledhill
created: 2026-12-21
updated: 2026-12-24
links:                   # leave blank any that don't apply
  issue: "#30"
  prd: requirements/speaking-tutor-prd.md
  rfcs:
  adrs: ADR-001, ADR-006
  supersedes:
  superseded-by:
---

# RFC-001 Desktop UI redesign

**Reviewers:** Richard Gledhill. **Decision by:** 2027-01-15.

## Summary

Replace the MVP's single-column pages with a modern, clean desktop layout built on patterns learners already know
from language and chat apps. The design has four screens: a Home dashboard, a chat-style Conversation screen, a
card-based Review and a Patterns page with a detail panel. It also adds a dark mode. The design stays within
ADR-001 (FastAPI, Jinja2, vendored HTMX, no Node build): it is server-rendered templates, one stylesheet with
light and dark theme tokens, and the existing `ptt.js`. No change to the store schema or the model seams is needed
for the core of it. A few ideas in the mockups are new features; they are listed separately so they can be accepted
or deferred one by one.

## Context

The MVP (shipped 2026-12-21, archived in `plan/archive/2026-12-mvp/`) has every Must requirement working, but its
UI is unstyled HTML (`static/style.css` is 28 lines): a form on the start page, a stacked transcript with native
`<audio>` players, plain Accept and Reject buttons in the review, and a table of patterns. It works, but it does
not look like a product a learner would choose to open every day, and some flows are hard to scan:

- The start page shows level and scenario as two dropdowns. There are 12 scenarios in `languages/de/scenarios.toml`
  (free chat plus 11), with levels from A1 to B1, so the dropdown is long and hides which scenarios suit the
  learner's level.
- The conversation shows each turn's audio player at full width, which dominates the transcript.
- The review repeats a learner sentence for each mistake in it (backlog [#24](https://github.com/richard-gledhill/fehlerheft/issues/24)).
- The patterns page is two tables with no way to see a pattern's examples or rule.

Constraints this design must keep:

- **NFR1 and NFR2:** nothing is loaded from the network at runtime. Fonts, icons and scripts are vendored or
  inline.
- **ADR-001:** no Node toolchain, no SPA framework. Interactivity is HTMX swaps plus small vanilla JavaScript.
- **NFR7:** works in the browsers on Windows 11 (Edge, Chrome, Firefox).
- **Domain language:** screens use the CONTEXT.md terms (session, turn, recast, review, mistake, pattern, focus
  pattern, mastered).
- **Accessibility:** real `<button>`, `<a>`, `<input>` + `<label>`; text contrast at least 4.5:1 in both themes;
  colours that must be told apart (mistake vs correction) differ in lightness, not only hue.

## Proposal

The mockups (light theme) are committed beside this file in [`RFC-001/`](RFC-001/):
[Home](RFC-001/home-light.png), [Conversation](RFC-001/conversation-light.png),
[Session review](RFC-001/review-light.png) and [Patterns](RFC-001/patterns-light.png). The source is a Claude design
canvas, private to the owner. Dark-theme exports are still to be added. The mockups show more than the first pass
builds; where they differ, this text wins.

### Visual system

| Token | Light | Dark | Use |
|---|---|---|---|
| `--ground` | `#F6F6F3` | `#111214` | Page background |
| `--surface` | `#FFFFFF` | `#1A1B1F` | Cards, sidebar, header |
| `--surface-2` | `#FAFAF8` | `#202126` | Table header, inputs, scenario list |
| `--fill` / `--fill-2` | `#F1F1EE` / `#E9EAE5` | `#26282D` / `#2D2F35` | Chips, segmented control, learner turn |
| `--text` / `--text-2` / `--text-3` | `#17181C` / `#3A3D44` / `#5C5F66` | `#ECEDEF` / `#C9CBD1` / `#9C9FA7` | Text, secondary, muted |
| `--line` / `--line-soft` / `--line-strong` | `#E4E4DF` / `#ECECE8` / `#D9D9D4` | `#2E3036` / `#26282D` / `#3D3F46` | Borders |
| `--accent` / `--accent-text` / `--accent-soft` | `#2B4FD1` / `#1F3BA8` / `#EBF0FD` | `#4A6BEA` / `#AFC1FB` / `#1F2B52` | Primary actions, **corrections** |
| `--warn-text` / `--warn-soft` | `#B4440E` / `#FDEEE4` | `#FFB18C` / `#3B2318` | **Mistakes**, "to review" |

- **Colour meaning:** blue marks the correct form, orange marks the learner's original wording (struck through).
  Blue and orange stay distinguishable for red-green colour blindness.
- **Type:** Inter for text, Space Grotesk for headings, both SIL Open Font License, vendored as `woff2` under
  `static/fonts/` (see Open questions). Fallback: `system-ui`.
- **Icons:** inline stroke SVG in a Jinja2 macro (`_icons.html`), no icon font, no emoji.
- **Shape:** 10–18 px radii, 1 px borders, no gradients. Buttons and toggles at least 44 px high.

### Layout shell

- `base.html` becomes a two-column shell: a 240–260 px sidebar and a content column with a `max-width` container.
  Below about 800 px the sidebar stacks above the content.
- The sidebar holds the logo, **Home**, **Patterns**, a Dark mode switch, and a "Runs on this computer" privacy
  note. The count of sessions to review shows as a badge on Home.
- The mockups' **Sessions** (a list of all sessions) and **Settings** entries, and Home's "View all" link, have no
  page today. They are left out of the first pass (see below).
- The Conversation screen uses its own focused layout with no sidebar (see below).

### Screen 1: Home (replaces `index.html`)

- Greeting and date, and the learner's level.
- **Sessions to review banner:** shown when any session is still to review (see "Review state" below), with a link
  to review it and the reason it matters ("its mistakes won't shape your next conversations until you review it").
- **New conversation card:**
  - Level as a three-option segmented control (A1, A2, B1) from `languages.LEVELS`.
  - Scenarios as compact selectable cards (title plus levels) in a scrolling box about 244 px high, from
    `scenarios.toml` in file order, free chat first. Scenarios that suit the chosen level come first, with a count
    ("8 of 12 scenarios at A1"); the rest follow under "Not offered at A1", greyed out and disabled. Changing the
    level re-renders the list with an HTMX swap (`hx-get` with the level), and keeps the selection if it is still
    offered, otherwise selects the first one that is.
  - Recasts and "Keep my recordings after review" as on/off switches, each with a one-line explanation (FR3.3,
    FR2.2).
  - A primary **Start speaking** button, and a line saying how many focus patterns this session will steer toward.
- **Focus patterns card:** the top focus patterns from `memory.top_focus_patterns`, each with its latest accepted
  mistake (original span struck through, then the corrected span) and its count, and a link to Patterns. The
  mockup's "Improving" note is not shown (see Open questions).
- **Recent sessions table:** session, date, scenario, level, accepted mistakes, status (Reviewed / To review).

### Review state

The store's session status does not say whether the learner has finished deciding: it becomes `reviewed` when the
background review job finishes, before any mistake is accepted or rejected. The first pass derives the label
without a schema change:

- **To review:** the session is `ended` (review not started), `review_failed`, or `reviewed` with at least one
  mistake still `proposed`.
- **Reviewed:** the session is `reviewed` and none of its mistakes is `proposed`.

**Finish review** on the review page is enabled once no mistake is `proposed`, and returns to Home. It stores
nothing. A stored "finished" state would need a new status value, and is not proposed here.

### Screen 2: Conversation (replaces `session.html` and `_conversation.html`)

- **Header:** leave button (×), scenario title, session number and level, elapsed time, a dark-mode button,
  and **End & review**.
- **Transcript as chat bubbles:** partner turns on the left (white card, avatar), learner turns on the right
  (grey). Native `<audio>` players are replaced by small text buttons under each bubble: partner turns get
  **Replay**; learner turns get **My recording** and **Fix transcript** (opens the existing edit form inline,
  FR2). The partner's reply that is playing shows a slim progress bar.
- **Recasts:** when the partner's reply recasts the learner (FR3.3), the recast words are underlined (dotted,
  accent colour) with a small "Recast: listen for the underlined parts" chip. A partner turn does not record today
  whether it is a recast, nor which words are, so the first pass shows neither the chip nor the underlining; see
  Open questions.
- **Composer, docked at the bottom:** the three help buttons as chips (Repeat more slowly, Say it more simply,
  Explain in English, FR1.4); a typed-turn input with a Send button (FR2.1); a large round push-to-talk button
  with the hint "Hold the mic or hold Space while you speak. Release to send" (FR1.1). `ptt.js` keeps its
  behaviour; only its markup and states are restyled (idle, recording, sending). The mockup's **Re-record** chip is
  not in the first pass.
- **Side panel:** "Steering toward" lists the session's focus patterns (from `session_focus`) with an example each,
  and says that nothing is marked wrong until the review. "Listening" holds playback speed (FR1.5), Show partner
  text (FR1.4) and Recasts switches. Then the privacy note.

### Screen 3: Session review (replaces `review.html`, `_review.html` and `_mistake.html`)

- Breadcrumb, title "Session N review", scenario, level and date, and a primary **Finish review** button (see
  "Review state").
- **Summary tiles:** learner turns and number of mistakes to decide (with how many belong to existing patterns).
  The mockup's "Time speaking" tile is not in the first pass.
- **Mistake cards** grouped by learner turn (resolves [#24](https://github.com/richard-gledhill/fehlerheft/issues/24)).
  Each card shows the category chip, the pattern name, a "recurring" chip when the pattern already exists, then
  two aligned lines: **You said** (the span in orange, struck through) and **Correct** (the corrected span in
  blue), the English explanation, and the decision buttons **Accept** and **Reject** (FR3.2), restyled but with
  today's HTMX `hx-patch` behaviour. Note: the mockup shows only "Not a mistake"; the build keeps both decisions,
  as FR3.2 and the store require.
- **Side panel:** "Your next conversation" previews which patterns will be focus patterns once accepted mistakes
  are counted; a Transcript card linking to the transcript page; and the FR2.2 note that recordings were deleted
  when the review started (or kept, if the learner keeps them).

### Screen 4: Patterns (replaces `patterns.html`)

- Title and one-line explanation; category filter chips with counts; a search box (client-side filter of the
  rendered rows, or an `hx-get`).
- **Table:** pattern (description plus example), category, times wrong, a small bar chart of accepted mistakes in
  the last five reviewed sessions, and status: **Focus** (currently a focus pattern), **Mastered** (FR4.2), or
  none. The mockup's "Practising", "Improving" and "Resolved" are not CONTEXT.md terms; see Open questions.
- **Detail panel** for the selected row (HTMX swap): category, counts, the rule, the learner's own examples from
  past sessions with the session number, and **Start a session** (pre-selects nothing new; the pattern is already a
  focus pattern if it ranks). The mockup's button is labelled "Practise this now"; the first pass uses "Start a
  session", because the button does not target the pattern.
- **The rule:** the `pattern` table holds only `description_en` and `example_correct`, so there is no stored rule.
  The first pass shows the `explanation_en` of the pattern's latest accepted mistake under "The rule".

### Dark mode

- All colours are CSS custom properties on `:root` (light) and `:root[data-theme="dark"]` (dark), plus a
  `@media (prefers-color-scheme: dark)` block for the "System" choice.
- A Dark mode switch in the sidebar (and a moon/sun button in the Conversation header) sets `data-theme` on
  `<html>` with a few lines of vanilla JavaScript and stores the choice in `localStorage`, so it needs no route.
  Until the learner uses the switch, the theme follows the system setting and the switch shows the theme in use.
  A Light / Dark / System setting can later move to a Settings page and the profile.
- The theme script runs inline in `<head>` before the stylesheet paints, to avoid a flash of the wrong theme.

### What changes in code

| Area | Change |
|---|---|
| `web/static/style.css` | Rewritten around the tokens above; grows from 28 lines to a few hundred. |
| `web/static/fonts/` | New: Inter and Space Grotesk `woff2` files and their OFL licence, recorded in `static/README.md`. |
| `web/static/theme.js` | New, small: dark-mode toggle and stored choice. |
| `web/templates/` | `base.html` shell; new `_sidebar.html`, `_icons.html` macros; restyled index, session, review, patterns templates and partials. |
| `web/sessions.py`, `web/reviews.py` | Small view-model additions: scenario list filtered by level, sessions-to-review count and review state, mistakes grouped by turn, per-session pattern counts for the bar chart, latest accepted mistake per pattern. |
| `store` | Possibly queries for "accepted mistakes per pattern per session" (last five sessions) and "proposed mistakes per session". No schema change. |
| `docs/how-to-use.md`, `README.md` | Updated screenshots and wording, per conventions.md **Docs**. |

## Alternatives considered

| Option | Pros | Cons | Why not |
|---|---|---|---|
| Restyle in place with this design (proposed) | Keeps ADR-001; testable with `TestClient`; one stylesheet | More CSS to maintain | — |
| A CSS framework (Pico.css, Bootstrap) vendored | Less CSS to write | Generic look; Bootstrap is large; still needs custom work for chat and review | The screens are specific enough that a framework saves little |
| Tailwind | Fast to iterate | Needs a Node or standalone build step | Conflicts with ADR-001's no-build decision |
| SPA framework | Rich interaction | Rejected in ADR-001 | No requirement needs it |
| Do nothing | No work | MVP UI is hard to scan and looks unfinished | Daily use depends on it feeling good to open |

## Risks and trade-offs

- **CSS grows large:** medium likelihood. Mitigation: tokens plus a few component classes (`.card`, `.chip`,
  `.btn`, `.bubble`); no utility classes.
- **HTMX swaps for the scenario list and detail panel add routes:** low impact; each is a small GET with a partial,
  tested with `TestClient`.
- **Scope creep from the mockups:** the mockups include ideas beyond the PRD (below). Mitigation: build only the
  core in the first pass; each extra is a separate issue.
- **Visual regressions are not caught by tests:** route tests check markup, not looks. Mitigation: a manual check
  of each screen in light and dark on Windows 11 before merging.

### Not in the first pass (shown in the mockups)

These need a requirement or an issue of their own before they are built:

- **Translate** on each partner turn (FR1.4 covers "explain the last reply in English", not per-turn translation).
- **Say it correctly** in the review: record the corrected sentence and check it (overlaps the drills of FR5).
- **Hear it:** speak the corrected sentence with the `Synthesizer` (small; reuses the TTS seam).
- **Focus in conversations** switch per pattern (manual pinning; today `memory` picks focus patterns by count and
  recency).
- **Time speaking** in the review summary. FR6 (Should) asks for speaking time, but turn durations are not stored
  today.
- **Re-record** in the composer: backlog [#22](https://github.com/richard-gledhill/fehlerheft/issues/22).
- **Recast chip and underlining**: need the partner turn to record that it is a recast, and its span (see Open
  questions).
- **Word-position diagram** in the pattern detail (for example verb-second): needs per-pattern data that nothing
  stores or produces today.
- **Sessions page** (all sessions, Home's "View all") and **Settings page**: new routes, each its own issue.

## Security, privacy and cost

No change to data handled. Fonts and icons are vendored, so no request leaves the machine (NFR1, NFR2). The theme
choice is stored in the browser's `localStorage` on the same machine. Fonts are SIL Open Font License, compatible
with shipping inside an MIT project (ADR-003 concerns imported code, not font files).

## Testing and rollout

- **Test plan:** route tests for each new or changed partial (scenario list by level, pattern detail, grouped
  review, review state) with `TestClient`, following conventions.md **Tests**; existing web tests updated for new
  markup. Manual check in light and dark, at 1440 px and at phone width, in Edge and Firefox on Windows 11.
- **Rollout:** one screen per pull request, in this order: shell and tokens (with dark mode), Home, Conversation,
  Review, Patterns.
- **Rollback:** revert the pull request; no data migration is involved.
- **Observability:** none needed.

## Open questions

- [x] Vendor Inter and Space Grotesk, or use `system-ui` only? Default if no answer: vendor them
  (about 300 KB of `woff2`). (owner: Richard Gledhill)
- [x] Recasts: should the partner's reply carry a recast flag and span (a change to the live prompt's output
  format, and a turn column), or should the review of the previous learner turn supply them after the fact?
  Default: neither in the first pass; no chip or underlining. (owner: Richard Gledhill)
- [x] Pattern status labels: keep only **Focus** and **Mastered** (CONTEXT.md terms), or define new terms
  such as "Improving" in CONTEXT.md first? Default: Focus and Mastered only. (owner: Richard Gledhill)
- [x] Scenarios not offered at the chosen level: show them disabled under "Not offered at A1" (mockup), or
  hide them? Default: show them disabled. (owner: Richard Gledhill)
- [x] Dark mode: a switch (mockup), or Light / Dark / System on a Settings page? Default: switch now,
  following the system setting until the learner changes it. (owner: Richard Gledhill)
- [x] Review state: is the derived "To review / Reviewed" label enough, or should finishing a review be stored
  (a new session status)? Default: derived, no schema change. (owner: Richard Gledhill)

## Decision

**Accepted** on 2026-12-23 by Richard Gledhill, with the default answer to every open question. Recorded in
[ADR-006](../adr/ADR-006-desktop-ui-with-css-tokens.md). The build is specified in
[`plan/archive/2026-12-ui-redesign/SPEC.md`](../plan/archive/2026-12-ui-redesign/SPEC.md), which also settles
four points this text leaves open: the last-edits step after **End & review**, the meaning of "recurring", what a
decision refreshes on the review page, and the Recasts switch's route.
