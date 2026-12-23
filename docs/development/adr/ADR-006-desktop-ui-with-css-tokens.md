---
title: ADR-006 Desktop UI with one token-based stylesheet
status: Accepted
owner: Richard Gledhill
created: 2026-12-23
updated: 2026-12-23
links:
  issue: "#30"
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-001
  adrs: ADR-001
  supersedes:
  superseded-by:
---

# ADR-006 Build the desktop UI with one token-based stylesheet

## Context and problem
The MVP's pages are unstyled and hard to scan. [RFC-001](../rfcs/RFC-001-desktop-ui-redesign.md) proposes four
desktop screens and a dark mode. We need to decide how to build them within ADR-001 (no Node build).

## Decision drivers
- Nothing loads from the network at runtime (speaking-tutor-prd NFR1, NFR2).
- The owner can read all of the code, and routes stay testable with `TestClient` (ADR-001).
- Text contrast of at least 4.5:1 in light and dark.

## Options considered
1. One hand-written stylesheet built on CSS custom properties, with server-rendered partials.
2. A vendored CSS framework (Pico.css or Bootstrap).
3. Tailwind.
4. A single-page-app framework.

## Decision
**Deciders:** Richard Gledhill.

Chosen: **one hand-written stylesheet with light and dark tokens**, because it keeps ADR-001 and the screens are too
specific for a framework to save much. All of RFC-001's open questions take their default answers:

- Inter and Space Grotesk are vendored as `woff2`, with their SIL Open Font License texts.
- No recast chip or underlining.
- **Focus** and **Mastered** are the only pattern status labels.
- Scenarios not offered at the chosen level are shown disabled.
- Dark mode is a switch that follows the system setting until the learner uses it, stored in `localStorage`.
- "To review" and "Reviewed" are derived; no new session status.

## Consequences
- Good: no build step, no runtime download, and a theme change is a token change.
- Bad: we maintain several hundred lines of CSS, and tests do not catch visual regressions.
- Neutral: each screen needs a manual check in light and dark before it is merged.

## Confirmation
No `package.json`; no external URL in templates, CSS or scripts (a test checks this). Revisit if the stylesheet
becomes hard to change safely.
