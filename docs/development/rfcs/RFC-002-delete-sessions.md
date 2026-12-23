---
title: RFC-002 Delete a session
status: Accepted         # Draft | In review | Accepted | Rejected | Withdrawn | Implemented
owner: Richard Gledhill
created: 2026-12-23
updated: 2026-12-23
links:                   # leave blank any that don't apply
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-001
  adrs: ADR-004, ADR-007
  supersedes:
  superseded-by:
---

# RFC-002 Delete a session

**Reviewers:** Richard Gledhill. **Decision by:** 2027-01-15.

## Summary

Let the learner delete a session from Home. Deleting removes its transcript, mistakes and recordings. A confirmation
page says what will go and asks whether to keep or remove what the session added to the pattern counts. It cannot be
undone.

## Context

Home lists every session for good. Test runs, abandoned conversations and sessions with bad transcription cannot be
removed, and mistakes accepted in them keep steering later sessions through the focus patterns (FR4.1). The only way
to delete anything today is to delete the whole database file (NFR8).

FR4 asks for a *persistent* log of mistakes. This proposal keeps that: nothing is deleted unless the learner asks.

Pattern counts are not stored independently. `_refresh_pattern` recomputes them from `pattern_use` rows, and each row
belongs to a session, so removing a session's rows and recomputing gives correct counts, last-seen time and mastery.

## Proposal

- **Where.** Each row of "Recent sessions" on Home gets a "Delete" link to a confirmation page,
  `GET /sessions/{id}/delete`. It shows the session's number, date, scenario, how many turns it has, how many accepted
  mistakes will leave the pattern counts, and whether kept recordings will go. Its buttons are "Delete session" and
  "Cancel". A page works without JavaScript, unlike a script dialog.
- **Which sessions.** Any session that is not `active`, and none at all while a review is running: the review may be
  using patterns which only that session has, and deleting it would remove them before the review is stored. A session
  which cannot be deleted has no link, and the routes answer 409.
- **What goes.** In one transaction (`Store.delete_session`): the session's `pattern_use`, `mistake`,
  `session_focus` and `turn` rows, then the `session` row. Every pattern it touched is recomputed. A pattern left with
  no mistake and no use in any session is deleted, because its description and example came from this learner's words.
- **Recordings.** The session's working and kept audio folders are deleted *before* the rows. If a file is locked
  (Windows), the learner gets a 409 and the session stays listed, so the deletion can be tried again. SQLite may give
  a deleted id to the next session, so files must never outlive their row.
- **Stale pages.** The form carries the session's `started_at`. If the id now belongs to another session, nothing is
  deleted (409). This is the same guard Redo uses for turns.

- **Counts.** If the session added accepted mistakes or correct uses, the confirmation page asks whether to keep or
  remove them, with neither chosen in advance, and the server refuses a deletion without an answer (422). *Remove* works
  as described under "What goes". *Keep* leaves the `pattern_use` rows, tied to no session or mistake, so counts,
  mastery and focus do not change. A pattern whose examples have all gone shows its own rule and correct example.

*Keep* needs `pattern_use.session_id` to allow NULL. SQLite cannot change that in place, so migration 6 makes the table
again with the same rows.

## Alternatives considered

| Option | Pros | Cons | Why not |
|--------|------|------|---------|
| A: delete, and undo its pattern counts | Really gone; a bad session stops steering focus | Deleting a good session loses its progress | Right for a bad session only |
| B: delete, but keep the counts | Progress stays | Counts with no example behind them; bad sessions keep steering focus | Right for a good session only |
| A or B, asked each time (chosen) | Fits both reasons to delete | One more question; a schema change | — |
| C: hide (archive) the session | Can be undone | The data stays on disk, so it is not deletion | Could be added later |
| Do nothing | No work | Test and bad sessions stay forever | |

## Risks and trade-offs

- **Deleted by accident:** low likelihood, high impact. The separate confirmation page says it cannot be undone.
- **A mastered pattern becomes unmastered** (or the reverse) when its uses go: expected, and stated on the page.
- **A stale review tab:** mistake ids can also be reused, so a tab left open on a deleted session's review could
  decide a mistake of a newer session. It needs a deletion and a new finished review while the old tab stays open.
  Low likelihood; the decision can be changed.

## Security, privacy and cost

Improves privacy: the learner can remove one conversation and its recordings. The route has the same Host and Origin
checks as every other. SQLite may keep deleted text in free pages of the file until they are reused, and backups made
by the learner are not touched.

## Testing and rollout

- **Test plan:** store tests (rows gone, other sessions untouched, counts and mastery recomputed or kept, orphaned patterns
  removed, refused while active or reviewing, stale stamp refused); audio tests (both folders, locked file); route
  tests (confirmation, delete, 404, 409).
- **Rollout:** ships in a normal release, with migration 6. Older code then refuses the database, so back it up first.
- **Rollback:** revert the change. Sessions already deleted cannot be restored.
- **Observability:** the server log records the deleted session's id, never its content.

## Open questions

- [x] Should deleting a session undo its pattern counts (option A) or keep them (option B)? Ask each time.

## Decision

Accepted on 2026-12-23 by Richard Gledhill, with the learner asked at each deletion whether to keep or remove the counts.
Recorded in [ADR-007](../adr/ADR-007-ask-about-counts-when-deleting-a-session.md).
