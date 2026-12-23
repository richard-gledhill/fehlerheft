---
title: ADR-009 Visual cues from a local dictionary
status: Accepted
owner: Richard Gledhill
created: 2026-12-24
updated: 2026-12-24
links:                   # leave blank any that don't apply
  issue: https://github.com/richard-gledhill/fehlerheft/issues/17
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-004
  adrs: ADR-003
  supersedes:
  superseded-by:
---

# ADR-009 Visual cues from a local dictionary

## Context and problem
[RFC-004](../rfcs/RFC-004-visual-cues.md) shows an emoji beside nouns in the conversation. Something has to choose it.

## Decision drivers
- No added time per reply (NFR3) and nothing leaves the computer (NFR1).
- The same word always gets the same picture, or it is no memory aid.
- The learner can change it, and another language needs only data (FR7.3).

## Options considered
1. A dictionary in the language data
2. The live model tags words in its replies
3. A dictionary with gender markers as well

## Decision
**Deciders:** Richard Gledhill.

Chosen: **a dictionary in the language data**, `cues.toml`, with emoji only and off by default.

## Consequences
- Good: no model call, works offline, and is easy to test and edit.
- Bad: only listed forms get a cue; compounds and rare words get none.
- Neutral: the switch is a browser preference, not part of the learner profile, so there is no migration.

## Confirmation
Tests cover the loader, the matching and the packaged file.
