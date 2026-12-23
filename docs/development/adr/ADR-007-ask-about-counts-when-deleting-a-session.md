---
title: ADR-007 Ask about pattern counts when deleting a session
status: Accepted         # Proposed | Accepted | Deprecated | Superseded
owner: Richard Gledhill
created: 2026-12-23
updated: 2026-12-23
links:                   # leave blank any that don't apply
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-002
  adrs: ADR-004
  supersedes:
  superseded-by:
---

# ADR-007 Ask about pattern counts when deleting a session

## Context and problem
[RFC-002](../rfcs/RFC-002-delete-sessions.md) lets the learner delete a session. Its accepted mistakes and correct uses
are part of the pattern counts, which decide mastery and the focus patterns (FR4, FR4.1). Should they go with it?

## Decision drivers
- A test session, or one with bad transcription, should stop steering later sessions.
- Tidying away or making private a good session should not lose progress.
- A deletion cannot be undone, so its effect should not surprise the learner.

## Options considered
1. Always remove the counts
2. Always keep the counts
3. Ask at each deletion

## Decision
**Deciders:** Richard Gledhill.

Chosen: **ask at each deletion**, because the right answer depends on why the session is deleted, which only the learner
knows. Neither answer is chosen in advance, and a session that added nothing to the counts gets no question.

## Consequences
- Good: both reasons to delete are served, and the learner sees the effect first.
- Bad: a kept count can have no example behind it, so the Patterns page falls back to the pattern's own rule and example.
- Bad: a pattern that stays, whichever the answer, can have a corrected sentence from the session as its correct
  example; the page says so.
- Bad: `pattern_use.session_id` allows NULL (migration 6), so code that reads uses must not expect a session.
- Neutral: counts are still computed only from `pattern_use` rows.

## Confirmation
Store and route tests cover both answers, a missing answer, and a pattern left with only kept counts.
