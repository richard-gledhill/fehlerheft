# Backlog

Features outside the current plan's scope, recorded once so they are not lost. Small gaps in the current work go
in [plan/todo.md](plan/todo.md) instead. Each entry says where it came from and what it would touch; a feature here
gets a requirement and a plan only when the owner picks it up.

## In-session review of a turn

**Source:** owner, after the Phase 1 typed sessions (2026-12-20).

Let the learner review a turn during the session instead of waiting for the session review. Two possible forms:

- a **Send and review** button next to Send, which reviews that one learner turn; or
- a **Live review** toggle that reviews every learner turn as it is sent.

The proposed mistakes would appear beside the turn, and the learner would accept or reject them as in the session
review.

**What it touches:**

- **FR3** says the review comes *after* each session, and FR3.3 keeps in-conversation feedback to recasts so the
  conversation is not stopped. A change to the PRD (or a new requirement) comes first.
- **NFR4 and FR7.1:** when the review model differs from the live model, a turn review would need both in VRAM, or
  a model swap mid-session. With the same model for both roles (today's default, ADR-005) this cost does not arise.
- **NFR3:** a review run per turn adds about 1 s of model time on gemma4:12b. It must not delay the partner's reply,
  so it would run after the reply or in the background.
- **Store and review:** `review_turn` already reviews one turn. The open questions are:
  - whether a turn reviewed live is reviewed again at session end, or skipped;
  - how the mistakes it proposes, and the decisions on them, sit alongside `record_review`, which today replaces a
    session's proposed mistakes in one transaction.
