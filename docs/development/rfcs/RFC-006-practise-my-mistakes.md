---
title: RFC-006 Practise my mistakes
status: Draft
owner: Richard Gledhill
created: 2026-12-27
updated: 2026-12-27
links:                   # leave blank any that don't apply
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-003, RFC-008
  adrs: ADR-002, ADR-005, ADR-008
  supersedes:
  superseded-by:
---

# RFC-006 Practise my mistakes

**Reviewers:** Richard Gledhill. **Decision by:** not set.

## Summary

Add a practice round built from the learner's accepted mistakes. For each one the partner explains the mistake, gives
correct examples and asks the learner to say or type the correct sentence. It checks the answer at once. After a wrong
answer the learner chooses to try again or to move on. The round, its items and its attempts get their own tables, which
the flashcards of RFC-008 use too.

## Context

FR5 asks for short drill rounds from the learner's own corrected sentences, answered by speaking or typing, scheduled by
spaced repetition. It was deferred from the MVP. Today a mistake is explained in the review and then only comes back
indirectly, when a focus pattern steers a later conversation (FR4.1).

One fact shapes the design: a mistake's `corrected_sentence` fixes **only that mistake**. If a turn had two, each
corrected sentence still holds the other error, so it cannot be used as the model answer without more work.

## Proposal

### The round

1. **Start.** "Practise my mistakes" on Home, and "Practise this" on a pattern's page. A round has up to 10 items: the
   latest accepted mistake of each unmastered pattern, in the order `memory` ranks focus patterns. Patterns practised
   correctly in the last day go last.
2. **Explain.** The page shows what the learner said, the correct sentence with the change marked, the stored English
   explanation and the pattern's own example. The explanation is spoken with `english_voice`, the German sentences with
   the partner voice. All of it is stored already, so this needs no model call.
3. **Ask.** "Jetzt du: sag den Satz richtig." The learner holds the mic or types. The correct sentence is hidden once
   they start, with a "Show it again" button.
4. **Check.** See below. The page shows the heard text next to the result.
5. **Right:** short praise, then the next item. **Wrong:** the page marks what differs, the partner says the correct
   sentence and asks "Möchtest du es noch einmal versuchen oder weitermachen?", with the buttons **Try again** and
   **Next mistake**. The same choice follows every wrong attempt.
6. **End.** "End practice" is always there. The last page lists what went right, what to practise again and what was
   skipped.

### The model answer

- Take the turn's final text and apply all its accepted corrections, located as `web.marking` does today. That logic
  moves to a module both can use.
- If a turn's corrections overlap, cannot be located, or one of its mistakes is still undecided, use the pattern's
  `example_correct` as the sentence to say instead.

### Checking an answer

1. Compare the words with the model answer, ignoring punctuation and the capital at the start of the sentence. For a
   spoken answer ignore all capitals. Equal means right, with no model call.
2. Otherwise run `review.review_turn` on the answer. No mistakes and the corrected wording present: right, said
   differently. Otherwise: wrong, and the mistakes found are shown. They are not added to the mistake log.
3. **"I said it right"** lets the learner overrule a mishearing. The attempt is stored as overruled.

The check uses `live_model`, already loaded and by default also the review model, so nothing is swapped (NFR4).

### Data (migration 8)

| Table | Columns |
|-------|---------|
| `practice` | `id`, `kind` (`mistakes`, `flashcards`), `level`, `started_at`, `ended_at` |
| `practice_item` | `id`, `practice_id`, `idx`, `pattern_key`, `mistake_id`, `card_key` (RFC-008), `target`, `outcome` (`right`, `wrong`, `skipped` or NULL) |
| `practice_attempt` | `id`, `item_id`, `step`, `text_heard`, `input_mode`, `result` (`right`, `wrong`, `overruled`), `created_at` |

Deleting a session (RFC-002) also deletes the practice items made from its mistakes, because `target` holds the
learner's words. An answer's recording is deleted as soon as it is transcribed.

### Code

- `practice`: picks the items, builds the model answer and checks an attempt. No web or SQL.
- `web.practice`: `POST /practice`, `GET /practice/{id}`, `POST /practice/{id}/attempts` (`text` or `audio`, as for
  turns), `POST /practice/{id}/next` and `POST /practice/{id}/end`.
- `ptt.js` is reused. Its target address already comes from the button.
- Only one of a conversation, a review and a practice round runs at a time; the others answer 409 with a message.

### Mastery

A correct answer in practice does **not** count as a correct use. The learner has just seen the sentence, so it does not
show they can produce the form themselves, which is what mastery means (FR4.2). A wrong one does not add to the
pattern's count either.

## Alternatives considered

| Option | Pros | Cons | Why not |
|--------|------|------|---------|
| Fixed steps, stored text, model only to check (proposed) | Fast; same explanation the learner accepted; testable | Less chatty | - |
| The live model runs the whole round from a prompt | Sounds more natural | May skip steps, invent rules or accept wrong answers; hard to test | Trust in feedback is a PRD goal |
| Use `session` and `turn` for practice | No new tables | Practice would appear in reviews, counts and focus | Mixes two things |
| Full spaced repetition now | Meets all of FR5 | Due dates and a queue before the round itself is proven | Second step |
| Do nothing | - | Mistakes are read once and seldom practised | FR5 is a Should |

## Risks and trade-offs

- **Whisper may correct the learner's mistake** and a wrong answer passes (the PRD's riskiest assumption). Likely now and
  then. The heard text is always shown, and typing is offered beside the mic.
- **The model rejects a good answer.** The word comparison runs first, and "I said it right" overrules.
- **German words inside the English explanation** are spoken by the English voice. The text is on the page. If it
  disturbs, the review prompt can mark the German words.

## Security, privacy and cost

Everything stays on the computer. The routes get the same Host and Origin checks. New learner text is stored in the same
database file (NFR8).

## Testing and rollout

- **Test plan:** `practice` tests (two mistakes in one turn, overlapping corrections, undecided mistake, answer equal,
  different but right, wrong), store tests (migration, session deletion), route tests (try again, next, end, refusals,
  voice off, model failure). Before building the page, try 20 real mistakes, each said right and wrong, and count wrong
  verdicts.
- **Rollout:** migration 8. Older code then refuses the database, so back it up first.
- **Rollback:** revert the change and restore the backup.
- **PRD:** FR5 covers this except spaced repetition, which stays open. No change needed.

## Open questions

- [ ] Should a correct answer count towards mastery? Proposed: no. (owner: Richard Gledhill)
- [ ] Should "try again or move on" also accept a spoken answer? Proposed: buttons first. (owner: Richard Gledhill)
- [ ] One item per pattern, or every accepted mistake? Proposed: one per pattern, so a round stays short. "Practise this"
      covers all mistakes of one pattern. (owner: Richard Gledhill)

## Decision

Open.
