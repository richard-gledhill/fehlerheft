---
title: ADR-010 Benchmark on synthetic and private speech
status: Accepted
owner: Richard Gledhill
created: 2026-12-24
updated: 2026-12-24
links:                   # leave blank any that don't apply
  issue: https://github.com/richard-gledhill/fehlerheft/issues/21
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-005
  adrs: ADR-002, ADR-003, ADR-005
  supersedes:
  superseded-by:
---

# ADR-010 Benchmark on synthetic and private speech

## Context and problem
[RFC-005](../rfcs/RFC-005-model-benchmark.md) adds a benchmark that anyone can run. Speech-to-text needs recordings with
known mistakes, but the only set is the owner's voice, and the repository is public.

## Decision drivers
- Users must be able to run it without recording anything first.
- No personal voice recording goes into git (NFR1).
- Real accents matter: whether mistakes survive transcription is the PRD's riskiest assumption.

## Options considered
1. Synthetic speech made on the user's computer, and private recordings if the user has them
2. Synthetic speech only
3. Private recordings only

## Decision
**Deciders:** Richard Gledhill.

Chosen: **synthetic speech, and private recordings if there are any**, scored apart. The correction evaluation set is the
script for the synthetic speech, so there is one set of sentences to maintain. It ships in the package.

## Consequences
- Good: the same sentences for everyone, no audio in git, and a new voice or sentence needs no recording session.
- Bad: synthetic speech is clearer than a learner's, so its survival rate is too optimistic for real use.
- Bad: the voice and the Piper version affect the result; compare runs made with the same voice.
- Neutral: the evaluation sentences are now part of the wheel.

## Confirmation
The report keeps the sets apart, and tests check that a baseline figure is never shown beside another set's figure.
