---
title: RFC-003 Review a turn during the session
status: Implemented
owner: Richard Gledhill
created: 2026-12-24
updated: 2026-12-24
links:                   # leave blank any that don't apply
  issue: https://github.com/richard-gledhill/fehlerheft/issues/15
  prd: requirements/speaking-tutor-prd.md
  rfcs:
  adrs: ADR-005, ADR-008
  supersedes:
  superseded-by:
---

# RFC-003 Review a turn during the session

**Reviewers:** Richard Gledhill. **Decided:** 2026-12-24.

## Summary

Let the learner have one of their turns reviewed while the session is still running, when they ask for it. The proposed
mistakes appear under the turn, and the learner accepts or rejects them there. The review after the session skips a
turn that was already reviewed.

## Context

FR3 places the review after the session, and FR3.3 limits feedback during the conversation to recasts so that it is not
stopped. After the Phase 1 sessions the owner asked for feedback on a turn at once. A turn review costs about 1 s of
model time on gemma4:12b (ADR-005). FR3.4 now allows it on request.

## Proposal

- **Where.** Each learner turn of an active session has a "Review this turn" button. The composer has a "Send and
  review" button beside Send for typed turns. A spoken turn is sent on release, so it is reviewed with the button on the
  turn; the learner can fix the transcript first, as FR2 asks.
- **When it is offered.** Only while the session is active and `review_model` equals `live_model`. Two models would have
  to share VRAM or be swapped during the conversation (NFR4). Otherwise there is no button and the route answers 409.
- **Order.** The partner replies first, always. "Send and review" posts the turn as usual; the returned fragment then
  asks for the review with a second request (`hx-trigger="load"`), so a review never delays a reply (NFR3).
- **Route.** `POST /sessions/{session_id}/turns/{turn_id}/review` with the turn's stamp (`created`). It counts as in
  flight, so Redo and deletion wait for it. It runs `review_turn` with the partner turn before it, the known patterns
  and the session's focus, and `live_keep_alive`, so the live model stays loaded. A turn already reviewed is returned as
  it is, without a model call. A model failure shows a message under the turn and leaves the button.
- **Storage (migration 7).** `turn.reviewed_at` (NULL: not reviewed during the session) and `turn.correct_uses` (JSON
  list of the focus pattern keys used correctly). `Store.record_turn_review` stores the new patterns, the proposed
  mistakes and both columns in one transaction. It refuses if the turn's stamp or text has changed, the turn is already
  reviewed, or the session is not `active` or `ended`.
- **Decisions.** A mistake can be decided when its session is `reviewed`, or when its turn has `reviewed_at` and the
  session is `active`, `ended` or `review_failed`. Accepting updates the pattern counts at once, as it does today. The
  session's focus patterns stay as they were chosen at its start.
- **Session review.** `review_session` skips turns with `reviewed_at` and adds their stored correct uses, so a focus
  pattern still counts once per session (FR4.2). `record_review` replaces only the proposed mistakes of turns without
  `reviewed_at`. All mistakes, decided or not, are on the review page.
- **Edit.** Changing a reviewed turn's text deletes its mistakes and their pattern uses, counts those patterns again and
  clears both columns, so the turn is reviewed again. Saving the same text changes nothing.
- **Redo.** Removing the turn also removes its mistakes and pattern uses and counts the patterns again. As with
  deleting a session, a pattern left with no mistake and no use is deleted.

## Alternatives considered

| Option | Pros | Cons | Why not |
|--------|------|------|---------|
| Button per turn (chosen) | The learner decides when; the conversation is not interrupted by default | One click per turn | - |
| Live review toggle | No clicks | Corrections on every turn, against the intent of FR3.3 | Backlog |
| Review the turn again at the end | Simple storage | Proposes mistakes the learner has already decided | Repeats work |

## Risks and trade-offs

- **The next reply waits** if the learner sends a turn during the second that a review takes. Accepted: it was asked for.
- **Accepted, then edited:** the edit removes the accepted mistake from the counts. The text it was about is gone.

## Security, privacy and cost

No new data leaves the computer. The route has the same Host and Origin checks as every other.

## Testing and rollout

- **Test plan:** store tests (record, refuse, decide, edit, Redo, session review afterwards, migration), review tests
  (skipped turns, correct uses once), route tests (offered or not, HTMX and plain, stale stamp, model failure).
- **Rollout:** migration 7. Older code then refuses the database, so back it up first.
- **Rollback:** revert the change and restore the backup.

## Decision

Accepted on 2026-12-24 by Richard Gledhill: the button per turn, not the toggle.
Recorded in [ADR-008](../adr/ADR-008-review-a-turn-on-request.md).
