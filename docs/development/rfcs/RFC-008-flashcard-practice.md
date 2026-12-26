---
title: RFC-008 Flashcard practice
status: Draft
owner: Richard Gledhill
created: 2026-12-27
updated: 2026-12-27
links:                   # leave blank any that don't apply
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-004, RFC-006
  adrs: ADR-002, ADR-009
  supersedes:
  superseded-by:
---

# RFC-008 Flashcard practice

**Reviewers:** Richard Gledhill. **Decision by:** not set.

## Summary

Add a vocabulary round in which the partner presents picture cards in natural spoken German. The learner says the German
word, then, if they like, uses it in a sentence. Each answer is checked at once. A mistake is shown with a corrected
example, and the partner asks the learner to repeat it before the next card. The learner can end the round at any time.

## Context

No requirement covers vocabulary practice, so the PRD needs one (see Testing and rollout). The parts mostly exist:
`cues.toml` has 262 emoji with their nouns (RFC-004), `review.review_turn` checks one sentence in about a second
(ADR-005, ADR-008), and RFC-006 proposes the practice tables, page and answer check. **This RFC builds on RFC-006 and
should come after it.**

`cues.toml` is not enough by itself. It has no article, English meaning or level, and it lists every written form.

## Proposal

### One card

1. **Present.** The emoji is shown large. The partner introduces it in one or two simple sentences without saying the
   word: "Schau mal! Das trinken viele Leute am Morgen. Was ist das?"
2. **Say the word.** The learner says or types it. "Give me a hint" gives the first letter; "I don't know" shows the
   answer and goes to step 4.
3. **Check.**

   | Answer | Result |
   |--------|--------|
   | Word with the right article | Right |
   | Word without an article | Right; the partner says it with its article |
   | Right word, wrong article | Wrong: "Es heißt **der** Kaffee." |
   | Another word | Wrong: the correct word and an example sentence |

4. **Repeat.** After a wrong answer the partner says the correct form and asks the learner to repeat it. If the repeat is
   wrong too, the learner chooses **Try again** or **Move on**, as in RFC-006.
5. **Sentence (optional).** "Möchtest du einen Satz mit *Kaffee* sagen?" The learner answers, or presses **Skip**. The
   sentence goes through `review_turn`. Mistakes are shown with the corrected sentence, and the partner asks for a repeat
   as in step 4. A sentence without the word gets a friendly reminder and does not count as wrong.
6. **Next card.** The partner's next introduction may refer to the last answer, so the round sounds like a conversation.

**End practice** is on every step. The last page lists the words known, the words to practise and the sentences
corrected.

### Natural presentation

- The live model writes the introduction from the word, its meaning, the learner's level and the last result, with a new
  section in `prompts/`. It is asked for the next card while the learner works on the current one, so there is no wait.
- The introduction must not contain the word or any of its forms. This is checked in code. If it does, or the model fails,
  a fixed sentence is used: "Was siehst du auf dem Bild?"
- The model never decides whether a **word** is right. That is a comparison with the card's data.

### Data

- `languages/de/cards.toml`, `[[cards]]` entries: `emoji`, `word`, `article`, `plural`, `english`, `level`, `example`,
  `forms` (forms that give the word away) and `accept` (other right answers with their article, such as "die Möhre" for
  "die Karotte"). The override folder and `config --init --languages` work as for the other files.
- The first list is about 150 concrete A1 to B1 nouns with a clear picture, drafted from `cues.toml` and **checked by the
  owner**, since a wrong article would teach a mistake.
- Results are stored in RFC-006's tables: `kind = 'flashcards'`, `card_key` is the word, and `step` is `word`, `repeat`
  or `sentence`. No further migration if both ship together.

### Which cards

A round has 10 cards at or below the learner's level: words whose last answer was wrong first, then new ones, then those
not seen for longest. This comes from the stored attempts. There are no due dates yet.

### Mistakes in sentences

They are shown during the round but not added to the mistake log in the first version. A logged mistake belongs to a turn
of a session and must be accepted by the learner (FR3.2), and neither exists here.

## Alternatives considered

| Option | Pros | Cons | Why not |
|--------|------|------|---------|
| Fixed steps, model writes the introductions (proposed) | Natural, yet word checks are exact | A new data file to check | - |
| The live model runs the whole round | Most natural | May say the word, accept a wrong article or skip the repeat | Unreliable feedback |
| Fixed sentences only | Simplest, no waiting | The plain flashcard drill the owner does not want | - |
| Add article and meaning to `cues.toml` | One file | Its entries mix synonyms with different articles, and learners' own copies would lack the fields | - |
| An icon set instead of emoji | Consistent look | Files and a licence to manage (rejected in RFC-004) | - |

## Risks and trade-offs

- **Whisper is weaker on single words**, and short articles (*der*, *den*) are easily misheard. This is the main risk.
  Measure it first: 30 words with right and wrong articles, spoken by the owner. If the article is often misheard, accept
  the word alone when spoken and check the article only when typed. "I said it right" is there as in RFC-006.
- **An emoji can mean several things** (a cup: *Tasse* or *Kaffee*?). The introduction makes it clear, `accept` lists
  synonyms, and unclear pictures are left out.
- **Emoji only suit concrete nouns.** Verbs and adjectives stay out for now.

## Security, privacy and cost

Everything stays on the computer. One short model call per card and one per sentence. Recordings are deleted once
transcribed.

## Testing and rollout

- **Test plan:** card loader tests (valid, broken, override, missing article), answer check (the table above, synonyms,
  umlauts), introduction check (word or form present, model failure), choice of cards, route tests for each step, skip
  and end.
- **Rollout:** after RFC-006. The microphone test above comes first.
- **Rollback:** revert the change. The stored rounds do no harm.
- **PRD:** suggest FR11 (Should): "The system should offer vocabulary rounds with picture cards presented by the partner,
  answered by speaking or typing, with an optional sentence that is checked at once." The owner makes that edit.

## Open questions

- [ ] Is a word without its article right? Proposed: yes, and the partner adds the article. (owner: Richard Gledhill)
- [ ] Should sentence mistakes be offered for the mistake log at the end of the round? Proposed: not in the first version.
      (owner: Richard Gledhill)
- [ ] Who checks the card list? Proposed: the owner, against a dictionary. (owner: Richard Gledhill)

## Decision

Open.
