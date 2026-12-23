# Backlog

Features outside the current plan's scope, recorded once so they are not lost. Small gaps in the current work go
in the current plan's `plan/todo.md` instead (see [plan/README.md](plan/README.md)). Each entry says where it came from and what it would touch; a feature here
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

## Repeatable model benchmark

**Source:** owner (2026-12-20). **Tracked in:** [#21](https://github.com/richard-gledhill/fehlerheft/issues/21) (`rfc`).

Make the Phase 0 model evaluation repeatable, so a new LLM or Whisper model can be compared like for like with
today's choice (ADR-005). Keep the evaluation recordings in a private `eval/` folder in the user data folder (not in
git: the repo is public and the recordings are the owner's voice), and add a `fehlerheft benchmark --model …`
command that runs the existing eval commands on that set and shows each candidate beside the ADR-005 baseline, with
pass or fail against NFR3 to NFR6.

**What it touches:**

- **Scope:** no PRD requirement covers re-evaluation after release; it needs a new one, or an addition to FR7.1.
  Open question: a learner-facing command, or a documented developer workflow.
- **Data:** the 23-mistake recordings exist only in an ad hoc folder on the owner's PC; Phase 0 and Phase 1 figures
  are prose in `plan/archive/2026-12-mvp/todo.md` and raw output in `.temp/`. A baseline needs a machine-readable results file.
- **Reuse:** a thin layer over `eval_stt`, `eval_live` and `eval_corrections`. By the deletion test it earns its
  place only through the kept set, the baseline and the NFR verdict. Kept learner recordings (audio plus the
  corrected final text) could grow the set.
- **Privacy (NFR1):** recordings and results stay on the learner's machine.
- **Judgement:** matched precision from `eval-corrections` still needs a human read of the unmatched rows.

## Re-record the current turn

**Source:** owner, after the Phase 2 voice session (2026-12-21). **Tracked in:** [#22](https://github.com/richard-gledhill/fehlerheft/issues/22) (`issue`).

Let the learner discard the recording for the current turn and record it again before the partner replies, for
example after misspeaking or when Whisper mishears. Today the learner can only edit the heard text afterwards
(FR2), and the partner has already replied to the first attempt.

**What it touches:**

- **Flow:** either a short preview of the heard text with **Re-record** and **Send** before the reply (an extra step
  and latency, NFR3), or a **Redo last turn** action that deletes the learner turn and the partner's reply.
- **Store and audio:** what happens to the discarded turn and recording, and that the review never sees them.

## Choice of partner voice

**Source:** owner, after the Phase 2 voice session (2026-12-21). **Tracked in:** [#23](https://github.com/richard-gledhill/fehlerheft/issues/23) (`issue`).

Offer at least one male and one female partner voice, chosen on the start page or in the settings. Today one Piper
voice is set by `tts_voice` (default `de_DE-thorsten-high`, male); switching means downloading another voice file
and editing `config.toml`.

**What it touches:**

- **Voices:** which German Piper voices to offer (for example `de_DE-kerstin-low`, `de_DE-eva_k-x_low`,
  `de_DE-ramona-low`), their quality, and that their licences suit MIT (ADR-003).
- **Setup:** `doctor` checks for each offered voice, and how a missing one is downloaded.
- **Scope:** a choice per session, or a setting only.

## Group a turn's mistakes in the review

**Source:** owner, after the Phase 2 voice session (2026-12-21). **Tracked in:** [#24](https://github.com/richard-gledhill/fehlerheft/issues/24) (`issue`).

Show all the mistakes found in one learner turn together under that sentence, instead of repeating the sentence for
each mistake. Each mistake keeps its own accept or reject decision (FR3).

**What it touches:**

- **Review page:** group the proposed mistakes by turn in the template; no change to the store.
- **Open question:** whether to also show one fully corrected sentence with every accepted correction applied, which
  the review model does not return today.

## Desktop UI redesign

**Source:** owner (2026-12-21). **Tracked in:** [#30](https://github.com/richard-gledhill/fehlerheft/issues/30) (`rfc`).

A new layout for Home, Conversation, Review and Patterns, with a dark mode. The proposal, its scope and open
questions are in [RFC-001](rfcs/RFC-001-desktop-ui-redesign.md).
