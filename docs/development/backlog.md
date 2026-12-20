# Backlog

Features outside the current plan's scope, recorded once so they are not lost. Small gaps in the current work go
in [plan/todo.md](plan/todo.md) instead. Each entry says where it came from and what it would touch; a feature here
gets a requirement and a plan only when the owner picks it up.

## In-session review of a turn

**Source:** owner, after the Phase 1 typed sessions (2026-12-20). **Tracked in:** [#15](https://github.com/richard-gledhill/fehlerheft/issues/15) (`rfc`).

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

## Visual cues: icons or emoji beside words

**Source:** owner (2026-12-20). **Tracked in:** [#17](https://github.com/richard-gledhill/fehlerheft/issues/17) (`rfc`).

Show an icon or emoji next to or under words in the conversation as a visual memory aid, for example a cup under
*Kaffee* or a train under *Zug*. A setting or a toggle in the session turns it on and off.

**What it touches:**

- **Scope:** no PRD requirement covers it; it needs a new one.
- **Choosing the cue:** a local word-to-emoji dictionary (offline, NFR1; deterministic) or the live model tagging
  nouns (costs latency, NFR3). The dictionary is cheaper; it could live in the language data beside
  `categories.toml`, so the learner can extend it.
- **Which words:** concrete nouns are easy; verbs, adjectives and abstract words have no clear emoji. A cue could
  also mark grammar, for example colour or a symbol for article gender (der/die/das), which serves the
  `article_gender` category directly.
- **Licence:** emoji are Unicode text and need no assets. Icon sets need a licence compatible with MIT (ADR-003).
- **Accessibility:** cues must not replace the words, and screen readers should skip them (`aria-hidden`).
