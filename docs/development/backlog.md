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

## Deferred from the desktop UI redesign

**Source:** [RFC-001](rfcs/RFC-001-desktop-ui-redesign.md), "Not in the first pass"
([#30](https://github.com/richard-gledhill/fehlerheft/issues/30)). Each needs a requirement or an issue of its own.

- **Translate** on each partner turn (FR1.4 covers explaining the last reply in English, not translating each turn).
- **Say it correctly** in the review: record the corrected sentence and check it (overlaps the drills of FR5).
- **Hear it:** speak the corrected sentence with the `Synthesizer`.
- **Focus in conversations** switch per pattern: pin a focus pattern by hand instead of count and recency.
- **Time speaking** in the review summary (FR6): turn durations are not stored.
- **Recast chip and underlining:** a partner turn does not record that it is a recast, or which words are.
- **Word-position diagram** in the pattern detail (for example verb-second): no per-pattern data stores it.
- **Sessions page** (Home lists every session, but there is no page of its own) and **Settings page**.

## One fully corrected sentence per turn

**Source:** the open question of [#24](https://github.com/richard-gledhill/fehlerheft/issues/24).

The review groups a turn's mistakes under its sentence, and each card shows the sentence with that one correction.
Showing one sentence with every accepted correction applied needs the review model to return it, or the corrections to
be combined reliably.

## More partner voice options

**Source:** left out of the partner voice work ([#23](https://github.com/richard-gledhill/fehlerheft/issues/23)).

- **A voice per scenario** (today one remembered choice applies to every scenario).
- **Downloading voices from the app** (today Home and `doctor` show the command to run).

## Flaky `tts` test for slower speech

**Source:** the partner voice work ([#23](https://github.com/richard-gledhill/fehlerheft/issues/23)).

`test_http_synthesizer_larger_length_scale_longer` (`tests/test_models_tts.py`, marked `tts`) failed once in five runs
against a real Piper server, because two takes of the same text differ in length. The test predates that work.
