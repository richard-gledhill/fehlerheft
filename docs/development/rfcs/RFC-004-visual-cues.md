---
title: RFC-004 Visual cues beside nouns
status: Implemented
owner: Richard Gledhill
created: 2026-12-24
updated: 2026-12-24
links:                   # leave blank any that don't apply
  issue: https://github.com/richard-gledhill/fehlerheft/issues/17
  prd: requirements/speaking-tutor-prd.md
  rfcs:
  adrs: ADR-009
  supersedes:
  superseded-by:
---

# RFC-004 Visual cues beside nouns

**Reviewers:** Richard Gledhill. **Decided:** 2026-12-24.

## Summary

Show an emoji after common concrete nouns in the conversation as a memory aid, for example a cup after *Kaffee*. The
words come from a small dictionary in the language data that the learner can edit. A switch in the session turns the
cues on; they are off by default.

## Context

The owner asked for a visual link between a word and its meaning. No requirement covered it; FR1.6 now does.

## Proposal

- **Data.** `languages/de/cues.toml` holds `[[cues]]` entries with an `emoji` and its `words` (every form that should
  match: singular, plural and other case forms). About 200 concrete A1-B1 nouns. A `cues.toml` in the language override
  folder replaces it, and `fehlerheft config --init --languages` copies it, as for the other language files. A language
  without the file has no cues.
- **Matching.** Whole words, case-sensitive, so *Essen* matches and *essen* does not. Compounds match only if listed.
  Words with several common meanings (*Bank*, *Schloss*, *Birne*) are left out of the packaged file.
- **Where.** After the word, in partner and learner bubbles. Not in edit fields, the review or what is spoken.
- **Switch.** "Word pictures" in the Listening card of the side panel. The page always contains the cues and CSS shows
  them, so the switch acts at once. The choice is kept in the browser (`localStorage`), like "Show partner text".
- **Accessibility.** Each cue is `aria-hidden` and left out when text is selected and copied. The word always stays.
- **Broken file.** The error is logged and the conversation is shown without cues.

## Alternatives considered

| Option | Pros | Cons | Why not |
|--------|------|------|---------|
| Local dictionary (chosen) | Offline, instant, the same every time, editable | Covers only listed words | - |
| The live model tags words | Covers any word | Slows each reply (NFR3); not always the same | Cost |
| Gender markers (der/die/das) as well | Serves the `article_gender` category | Can give away the answer while practising | Backlog |
| An icon set | Consistent look | Files and a licence to manage (ADR-003) | Emoji are plain text |

## Risks and trade-offs

- **A wrong or odd picture** for a word in another sense: ambiguous words are left out, and the learner can edit the list.
- **Emoji look different** on each system. Accepted.

## Security, privacy and cost

Nothing leaves the computer and no model is called. Emoji and words are escaped like any other text.

## Testing and rollout

- **Test plan:** loader tests (valid, broken, override, missing), matching tests, checks of the packaged file (no word
  twice, nouns capitalised), route tests (cues in bubbles, not in edit fields).
- **Rollout and rollback:** a normal release; no data changes.

## Decision

Accepted on 2026-12-24 by Richard Gledhill: emoji for nouns from a dictionary, off by default, without gender markers.
Recorded in [ADR-009](../adr/ADR-009-visual-cues-from-a-local-dictionary.md).
