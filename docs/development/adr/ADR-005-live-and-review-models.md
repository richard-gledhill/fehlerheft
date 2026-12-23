---
title: ADR-005 Live and review models
status: Accepted
owner: Richard Gledhill
created: 2026-12-19
updated: 2026-12-19
links:
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs:
  adrs: ADR-002
  supersedes:
  superseded-by:
---

# ADR-005 Use gemma4:12b for both the live and the review model, thinking off

## Context and problem
SPEC.md QU-8 left the live model (the conversation partner) and the review model (post-session correction) open.
The Phase 0 spike measured the candidates on the owner's machine (Windows 11, 16 GB VRAM GPU, 64 GB RAM) with
`eval-live` (latency, VRAM) and `eval-corrections` (the evaluation set: 78 sentences with 86 mistakes, plus 20 correct sentences). Run 1 left
thinking on, which the models use by default; run 2, after PR #7, runs with thinking off and case-sensitive span
matching. Figures below are run 2 unless stated. Ollama under-reports `size` and `size_vram`; the `nvidia-smi` line is
the trusted VRAM figure.

## Decision drivers
- Reply latency: STT + LLM is a lower bound for the PRD's 3-second target (NFR3).
- Whisper and the live model fit in 16 GB together (NFR4).
- Review quality: high recall, no false positives on correct sentences (NFR6); a review within the PRD's budget (NFR5).
- Everything local (NFR1).

## Options considered
1. gemma4:12b for both roles.
2. gemma4:12b live, gemma4:26b review.
3. gpt-oss:20b for review.
4. mistral-small3.2 or qwen3.5:9b as live or review model.

## Decision
**Deciders:** Richard Gledhill (QU-8).

Chosen: **gemma4:12b for both the live and the review model, with thinking off.** The owner judges that gemma4:26b
reviews better but that its speed cost is not worth it for now. gemma4:26b stays the measured upgrade path for
review: the live model is unloaded before the review runs (NFR4), so the 26b model can run partly offloaded to the CPU
at review time without touching live latency.

## Measurements

Live (`eval-live`, 4 warm turns; cold turn excluded):

| Model | STT+LLM median | nvidia-smi GPU memory | Notes |
|---|---|---|---|
| gemma4:12b | 316 ms | 12.8 / 15.9 GB | fits (NFR4) |
| qwen3.5:9b | 330 ms | 10.5 / 15.9 GB | run 1: about 18 s per turn with thinking on |
| gemma4:26b | about 2.2 s | 15.6 / 15.9 GB | fits only with 21% on the CPU and 0.3 GB spare; STT slowed to 841 ms; unsuitable for live turns |

Review (`eval-corrections`, 86 expected mistakes, 20 correct sentences):

| Model | Recall | False positives | Time, 20 turns (est.) | Matched precision (lower bound) | Est. precision after judging unmatched rows |
|---|---|---|---|---|---|
| gemma4:12b | 94% (81/86) | 0/20 | 16 s | 95% | about 96% |
| gemma4:26b | 99% (85/86) | 0/20 | 22 s | 99% | about 99% |
| gpt-oss:20b | 80% (69/86) | 2/20 | 19 s | 90% | about 94% |

Run 1 (thinking on): gemma4:12b recall 98% but 69 s per 20 turns; mistral-small3.2 matched precision 81% (lower bound, unmatched rows judged mostly wrong), recall 76% (27% on Perfekt auxiliary), 1/20 false positives, about 138 s per 20 turns, so it fails NFR6 and NFR5.

The precision estimates are the orchestrator's judgement of the unmatched suggestions, not a hand-labelled gold
standard. gemma4:26b: wo-03 half right (verb fixed, word order not). gemma4:12b: ca-07 wrong, pa-05 wrong (duplicates
"geschrieben"), vo-01 wrong reading, tw-07 half right (tense changed). gpt-oss:20b: ag-09, pa-05, pr-08 right; ca-01,
ag-04, vo-01 and ok-02 (false positive) wrong; ok-08 debatable.

## Consequences
- Good: one model to pull, one to keep loaded in the live phase; the live model and Whisper fit in 16 GB with 3 GB spare.
- Good: the review is fast (about 16 s for 20 turns) and has no false positives on the evaluation set.
- Bad: gemma4:12b misses about 6% of mistakes and misreads a few; the learner's accept/reject step (FR3.2) is the safety net.
- Neutral: the review model setting stays separate from the live one in configuration, so switching review to
  gemma4:26b is a one-line change; it needs about 22 s per 20 turns and partial CPU offload.
- Neutral: thinking is off for every call (`think=false`); reasoning models are not used.

## Confirmation
Rerun `eval-live` and `eval-corrections` when a model default changes or a new candidate appears. Revisit if Phase 1
real sessions show review recall problems (switch review to gemma4:26b) or if live latency with TTS exceeds NFR3.
`fehlerheft benchmark` ([RFC-005](../rfcs/RFC-005-model-benchmark.md)) measures the same against these figures.

## Options in detail
### gemma4:26b for review
- Pro: best recall (99%) and precision, 0 false positives.
- Con: 21% of the model on CPU when loaded alone with Whisper; too slow and over the VRAM headroom as a live model;
  slower review. Kept as the upgrade path.
### gpt-oss:20b
- Con: precision about 94% meets NFR6, but recall 80%, 2 false positives on correct sentences, several wrong rewrites; it cannot be fully switched off (lowest reasoning level only).
### mistral-small3.2
- Con: in run 1, precision about 88% after judging (NFR6 needs 90%), recall 76%, about 138 s per 20 turns (NFR5 allows 2 minutes).
### qwen3.5:9b
- Pro: fast with thinking off (330 ms) and 10.5 GB.
- Con: not measured for review; with thinking on it needed about 18 s per turn. No advantage over gemma4:12b, which is
  also the review model, so a single model is simpler.
