---
title: RFC-005 Repeatable model benchmark
status: Implemented
owner: Richard Gledhill
created: 2026-12-24
updated: 2026-12-24
links:                   # leave blank any that don't apply
  issue: https://github.com/richard-gledhill/fehlerheft/issues/21
  prd: requirements/speaking-tutor-prd.md
  rfcs:
  adrs: ADR-002, ADR-005, ADR-010
  supersedes:
  superseded-by:
---

# RFC-005 Repeatable model benchmark

**Reviewers:** Richard Gledhill. **Decided:** 2026-12-24.

## Summary

Add `fehlerheft benchmark`, a command for learners and developers that measures language and Whisper models on their own
computer with the same inputs each time, and shows each one beside the ADR-005 baseline with a verdict against NFR3 to
NFR6.

## Context

Phase 0 chose gemma4:12b with three separate commands, recordings that exist only on the owner's PC, and checks done by
hand. The owner wants users with other hardware to be able to compare models. FR7.4 now covers it.

## Proposal

- **Command.** `fehlerheft benchmark [--model NAME]... [--whisper-model NAME]... [--role live|review|both]
  [--recordings FOLDER]`, plus `--ollama-url` and `--think` as in the eval commands. Without `--model` it measures the
  configured live and review models. To compare on one computer, name several models.
- **Review data.** The evaluation set moves into the package as `languages/de/corrections.toml`, so the command works
  from an installed wheel. `eval-corrections` uses it by default too.
- **Synthetic speech.** The sentences of that set are also the script: the known mistakes give the brackets that
  `eval-stt` needs. Spelling mistakes are left out because they cannot be heard. Piper speaks each sentence with the
  configured voice, once; the files stay in `<data folder>/eval/synthetic/<voice>/` and a sentence is spoken again only
  when its text changes. If Piper is not available, the speech part is skipped with a message.
- **Private recordings.** `<data folder>/eval/recordings/`, or `--recordings`, holds the user's own `NN.<audio>` and
  `NN.txt` pairs. When there are any, they are scored as a second set, never mixed with the synthetic one. `doctor` says
  whether they are present. They are never in git.
- **Parts.** It calls `eval_stt.evaluate`, `eval_live.evaluate` and `eval_corrections.evaluate`; it adds the data, the
  baseline and the verdicts, and measures nothing in a new way.
- **Baseline.** `languages/de/benchmark_baseline.toml` holds the ADR-005 figures with their date, hardware and, for
  speech, the set they were measured on. A figure is only shown beside one from the same set.
- **Verdicts.** *Pass*, *fail*, *not measured* or *check*:
  - NFR3: median speech-to-text plus model time of at most 3 s. It leaves out the voice, so a pass says so.
  - NFR4: GPU memory from `nvidia-smi` of at most 16 GB; not measured without it.
  - NFR5: the estimate for a 20-turn review, at most 2 minutes.
  - NFR6: matched precision of at least 90% passes. Below that it says *check*, not *fail*, because matched precision is
    a lower bound; the unmatched suggestions are listed for a person to judge.
- **Results.** One dated JSON file and one Markdown file in `<data folder>/eval/results/`; the summary is also printed.

## Alternatives considered

| Option | Pros | Cons | Why not |
|--------|------|------|---------|
| Synthetic speech and private recordings (chosen) | Anyone can run it; real accents can be added | Two sets to explain | - |
| Synthetic speech only | Simplest | Says nothing about a learner's accent | Loses the riskiest measurement |
| Private recordings only | Real speech | Every user must record a set first | Too much work to start |
| Documented steps, no command | No code | Not usable by learners | The owner wants a command |

## Risks and trade-offs

- **Synthetic speech is easier to transcribe** than a learner's, so its figures are not a claim about real use. The
  report labels the set.
- **The baseline is from one computer.** Times and memory differ on others; the report names the hardware.

## Security, privacy and cost

Only local services are called (NFR1). Recordings and results stay in the data folder. The results name models and
measurements, not the user or the computer.

## Testing and rollout

- **Test plan:** unit tests with the fakes at the three seams; a real run on the owner's PC.
- **Rollout and rollback:** a normal release; no schema change.

## Decision

Accepted on 2026-12-24 by Richard Gledhill: a learner-facing command, with synthetic speech and private recordings.
Recorded in [ADR-010](../adr/ADR-010-benchmark-on-synthetic-and-private-speech.md).
