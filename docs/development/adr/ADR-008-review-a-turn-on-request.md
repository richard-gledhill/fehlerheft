---
title: ADR-008 Review a turn on request, with one model for both roles
status: Accepted
owner: Richard Gledhill
created: 2026-12-24
updated: 2026-12-24
links:                   # leave blank any that don't apply
  issue: https://github.com/richard-gledhill/fehlerheft/issues/15
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-003
  adrs: ADR-005
  supersedes:
  superseded-by:
---

# ADR-008 Review a turn on request, with one model for both roles

## Context and problem
[RFC-003](../rfcs/RFC-003-review-a-turn-in-session.md) lets the learner see the mistakes of one turn during the session.
FR3.3 wants the conversation not to be stopped, and NFR4 wants one set of models in VRAM.

## Decision drivers
- Feedback must not interrupt a learner who did not ask for it (FR3.3).
- The partner's reply must not wait for a review (NFR3).
- The live and review models never share VRAM (NFR4).

## Options considered
1. A button per turn
2. A toggle that reviews every turn
3. Both

## Decision
**Deciders:** Richard Gledhill.

Chosen: **a button per turn**, offered only when `review_model` equals `live_model`. The review after the session skips a
turn reviewed this way unless its text was edited since.

## Consequences
- Good: feedback at once, only when asked for, and no model swap.
- Good: a decided mistake is not proposed again.
- Bad: a learner with a separate review model does not get the feature.
- Bad: mistakes can now exist while a session is active, so editing or redoing a turn must also undo its mistakes.
- Neutral: accepting a mistake counts at once, but the focus of the running session does not change.

## Confirmation
Store, review and route tests cover each rule in RFC-003.
