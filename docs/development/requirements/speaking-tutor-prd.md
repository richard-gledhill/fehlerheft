---
title: Fehlerheft, a German speaking tutor with mistake memory
status: Accepted            # Draft | Accepted | Done | Superseded
owner: Richard Gledhill
created: 2026-12-16
updated: 2026-12-24
links:                   # leave blank any that don't apply
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs:
  adrs:
  supersedes:
  superseded-by:
---

<!-- Product requirements document (PRD). Save as docs/development/requirements/<feature>-prd.md.
     Human-owned. Agents: don't edit an existing PRD without asking. -->

# Fehlerheft, a German speaking tutor with mistake memory

## Problem
Learners at Common European Framework of Reference (CEFR) levels A1–B1 get too little speaking practice, and the
practice they get has no memory. General AI chatbots in voice mode start every session fresh, so they never notice
that a learner keeps making the same mistake (for example "ich habe gegangen"). Commercial speaking apps fill the gap
for a subscription and send voice recordings to the cloud. Evidence so far is the owner's own experience as an A1/A2
German learner and a review of existing apps and open-source projects (see the evaluation in the
software-ideation project, December 2026); no user research beyond that.

## Users and use cases
- **Self-directed learner at A1–B1 (primary; the owner first)**: already follows a course or app and wants extra
  speaking practice at their level, without the pressure of a human partner, plus feedback that builds up over
  weeks rather than resetting each session.
- **Privacy-minded or technical learner (secondary)**: wants the same practice running on their own computer, with
  no audio or text leaving it and no subscription.

Use cases:
- Hold a short spoken conversation on an everyday topic or role-play (ordering at a café, at the doctor's, my
  weekend).
- After the conversation, see the mistakes made, with corrections and short explanations in English.
- Have later conversations steer towards the mistakes made most often, so they can be practised correctly.
- Drill corrected sentences from past sessions in short review rounds.
- See whether recurring mistakes are becoming less frequent over time.

## Goals
- The learner speaks German more often: practice is easy enough to start that it becomes a habit of several short
  sessions a week.
- Recurring mistakes become less frequent because the tutor remembers them and creates chances to fix them.
- The learner trusts the feedback: corrections are right, and a wrong one can be rejected.
- Everything runs locally on the learner's own computer by default.

## Non-goals
- A structured curriculum or course. The tutor supplements a course; it does not teach German from zero.
- Reading, listening-comprehension or writing courses beyond what a conversation and its review need.
- Mobile apps, multi-user accounts or a hosted service. It is a single-user tool run on the learner's computer.
- Real-time, interruptible (full-duplex) voice conversation. Turns are taken one at a time.
- Formal assessment or certification of a learner's CEFR level.
- Languages other than German in the first release. The design should not rule them out (FR7.3).

## Requirements
Functional (FR) and non-functional (NFR) requirements are numbered within this PRD. Cite them as `speaking-tutor-prd FR2`.
Never reuse or renumber them.

Abbreviations used below: speech-to-text (STT), text-to-speech (TTS), large language model (LLM), graphics
processing unit (GPU) and its video memory (VRAM), spaced repetition system (SRS).

| ID | Requirement | Priority |
|----|-------------|----------|
| **FR1** | **Spoken conversation.** The system must let the learner hold a turn-based spoken conversation in German with an AI partner: the learner speaks, the system transcribes it, and the partner replies in text and speech. | Must |
| FR1.1 | Recording must be push-to-talk, not always listening. | Must |
| FR1.2 | The partner's replies must match the learner's chosen level (A1, A2 or B1): sentence length, vocabulary and tenses. | Must |
| FR1.3 | The learner should be able to choose a topic or role-play scenario, or chat freely. | Should |
| FR1.4 | The learner should be able to ask for help mid-conversation: repeat more slowly, explain the last reply in English, or show the reply as text. | Should |
| FR1.5 | The learner should be able to change the playback speed of the partner's speech. | Should |
| FR1.6 | The learner could turn on visual cues: an emoji beside common concrete nouns in the conversation, from a local list they can edit. Off by default; a cue never replaces the word. | Could |
| **FR2** | **Transcript fidelity.** The system must show the learner what it heard for each turn, and let them correct the transcript to match what they actually said, before the turn is analysed for mistakes. | Must |
| FR2.1 | The learner must be able to type a turn instead of speaking it. | Must |
| FR2.2 | The system should keep each turn's audio for replay during the session and its last edits, then delete it when the review starts unless the learner has turned on keeping it (QU-2). | Should |
| **FR3** | **Mistake review.** After each session, the system must produce a review listing each mistake with the learner's original wording, a corrected version, a category and a short explanation in English. | Must |
| FR3.1 | Mistakes must be categorised against a fixed list of categories (such as word order, case, article/gender, verb conjugation, Perfekt auxiliary, vocabulary) that the learner can edit. | Must |
| FR3.2 | The learner must be able to reject a correction they believe is wrong, so it is not added to the mistake log. | Must |
| FR3.3 | During the conversation, the partner should model the correct form in its reply (a recast) without stopping the conversation. On by default; the learner can turn it off (QU-3). | Should |
| FR3.4 | The learner could ask for a review of one turn during the conversation. It must run after the partner has replied, and its mistakes are accepted or rejected as in FR3.2. | Could |
| **FR4** | **Mistake memory.** The system must keep a persistent log of mistakes across sessions, counting how often each category and each specific pattern recurs. | Must |
| FR4.1 | At the start of each session, the conversation partner must be told the learner's most frequent recurring mistakes, and must steer the conversation to give the learner chances to use those forms. | Must |
| FR4.2 | A pattern should be marked as mastered once the learner produces it correctly a set number of times. | Should |
| **FR5** | **Review drills.** The system should offer short drill rounds, scheduled by spaced repetition (SRS), built from the learner's own corrected sentences, answered by speaking or typing. | Should |
| FR5.1 | The learner could export drill items to Anki. | Could |
| **FR6** | **Progress.** The system should show progress over time: number of sessions, speaking time, and mistakes per category per 100 words spoken. | Should |
| **FR7** | **Models and configuration.** The STT, LLM and TTS components must be swappable through configuration, and must default to models that run locally. | Must |
| FR7.1 | The live conversation and the post-session review should be able to use different LLMs (a fast model for conversation, a stronger and slower model for review). | Should |
| FR7.2 | The learner could opt in to a cloud LLM provider for the review step only. | Could |
| FR7.3 | The target language and its mistake categories could be defined as data, so another language can be added without code changes. | Could |
| FR7.4 | The learner could benchmark other local models on their own computer with a fixed set of inputs, and compare them with the default models against NFR3 to NFR6. | Could |
| **FR8** | **Pronunciation feedback.** The system could offer read-aloud exercises with sound-level (phoneme) pronunciation feedback. | Could |
| **FR9** | **Interface.** The system must be used through a web interface served on the learner's own computer and opened in their browser. | Must |
| **FR10** | **Current topics.** The learner could opt in to conversation topics based on current information: a topic of the day from news written for German learners, and the local weather. | Could |
| FR10.1 | Fetching current information must not send any learner audio, transcript or mistake data; only the request for public content (and, for weather, the location the learner configured). | Must, if FR10 is built |
| FR10.2 | Free web search driven by the conversation's content is out of scope unless a later version of this PRD allows it. | — |
| NFR1 | **Privacy:** no audio, transcript or mistake data may leave the learner's computer unless they explicitly opt in to a cloud provider (FR7.2). Fetching public content under FR10, which sends no learner data, is allowed when the learner has turned it on. | Must |
| NFR2 | **Offline:** once models are downloaded, every Must requirement must work with no internet connection. | Must |
| NFR3 | **Responsiveness:** median time from the learner releasing push-to-talk to the start of the partner's spoken reply should be 3 seconds or less on the reference hardware (see Constraints). | Should |
| NFR4 | **Resource fit:** the models used during a live conversation must fit together in 16 GB of GPU VRAM. | Must |
| NFR5 | **Review time:** the post-session review should be ready within 2 minutes of the end of a 15-minute session on the reference hardware. | Should |
| NFR6 | **Correction accuracy:** on a fixed test set of sentences with known learner mistakes, at least 90% of the corrections the system suggests should be judged correct. When unsure, the system should leave a sentence uncorrected rather than invent a mistake. | Should |
| NFR7 | **Platforms:** the system must run natively on Windows 11, and should run on Linux. | Must |
| NFR8 | **Learner data:** all learner data should live in one local file the learner can back up or delete. | Should |

Project-wide non-functional limits live in `docs/development/constraints.md`; don't repeat them here.

## Success metrics
Dates assume part-time solo work starting January 2027.

- **Habit**: 0 → at least 4 sessions a week for 4 weeks in a row, by 2027-04-30.
- **Transcript fidelity**: share of deliberate mistakes that survive STT without editing, baseline unknown (measured
  by the first spike) → at least 70%, or FR2 editing adopted as the main path, by 2027-01-31.
- **Correction accuracy**: unknown → at least 90% correct on a 50-sentence test set (NFR6) by 2027-02-28.
- **Fewer recurring mistakes**: for the learner's three most frequent categories, mistakes per 100 words spoken
  fall by 30% over 6 weeks of use, by 2027-05-31.
- **Responsiveness**: median turn time at most 3 seconds (NFR3) by 2027-02-28.

## Constraints and assumptions
- **Solo, part-time build** in Python, using this `python-uv-template` project layout and its quality gates.
- **Reference hardware**: AMD Ryzen 5 9600X, 64 GB RAM, NVIDIA RTX 5070 Ti (16 GB VRAM), Windows 11 (assumed from
  the specs supplied).
- **GPU libraries**: the RTX 5070 Ti is a Blackwell-generation card and needs CUDA 12.8 or newer builds of GPU
  libraries; some packages and Docker images still ship older ones.
- **Assumption (riskiest)**: a local STT model keeps enough of the learner's mistakes in its transcript to log them,
  rather than "correcting" them. FR2 is the fallback if it does not. To be tested before anything else is built.
- **Assumption**: a local LLM of roughly 9–14 billion parameters can hold a level-appropriate A1/A2 conversation, and
  a larger model running partly in system RAM gives trustworthy enough corrections for the review (NFR6).
- **Assumption**: free conversation plus scenarios is useful at A1/A2 when used alongside a course. Commercial apps
  that lead with a curriculum suggest this may be weaker for complete beginners.
- **Licences**: every model and voice must allow use in an open-source project. Piper voice licences vary; the
  German Thorsten voices are CC0.
- **Existing projects**: open-source voice tutors already exist (for example loqui and LocalTeacher). The
  differentiator is the mistake memory (FR4), not the voice loop. Fehlerheft is built as its own codebase, borrowing
  ideas but not code (QU-1).
- **Licence**: Fehlerheft's own code is released under the MIT licence (QU-4).

## Open questions
All answered by the owner on 2026-12-16.

- [x] QU-1 Build from scratch, or fork or contribute to an existing open-source tutor such as loqui? **Answer:** build
  our own codebase, reading loqui and others for prompt and teaching ideas but not reusing their code.
- [x] QU-2 Should turn audio be kept (FR2.2), and for how long? **Answer:** kept for the current session and its
  last edits, so the learner can replay a turn while correcting its transcript; deleted when the review starts unless
  the learner opts in to keeping it (changed from "when the session ends" on 2026-12-20, because last edits now
  happen after the session ends).
- [x] QU-3 Should in-conversation recasts (FR3.3) be on or off by default? **Answer:** on by default, and the learner
  can turn them off.
- [x] QU-4 Which open-source licence? **Answer:** MIT.
- [x] QU-5 What is the product's name? **Answer:** Fehlerheft ("mistake notebook"). Checked on 2026-12-16: no PyPI
  package and no project found under that name.

## Delivery
- **MVP (FR1–FR4, FR7, FR7.1, FR7.3, FR9; NFR1–NFR8):** shipped 2026-12-21 in PR #26. The spec, plan and task list
  are in [`plan/archive/2026-12-mvp/`](../plan/archive/2026-12-mvp/SPEC.md). Package version 0.2.0 (no release tag yet).
- **Measured on the owner's PC** with `gemma4:12b`:
  - **NFR3:** a median of 1.0 s for the reply.
  - **NFR4:** 12.9 GB of VRAM.
  - **NFR5:** reviews took 5–12.5 s; a 15-minute session was not measured, and about 40 s is estimated.
  - **NFR6:** 96% matched precision.
- **Deferred:** FR5, FR5.1, FR6, FR7.2, FR8 and FR10 (Phase 3), plus the backlog items in `backlog.md`
  (#15, #17, #21, #22, #23, #24).
