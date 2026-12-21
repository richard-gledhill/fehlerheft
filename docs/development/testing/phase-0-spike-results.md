# Phase 0 spike results

This file records the Phase 0 spike tests: what was run, on which machine, and what was found. The model choice that
followed is in [ADR-005](../adr/ADR-005-live-and-review-models.md). The carry-over items for later phases are in
[`plan/archive/2026-12-mvp/todo.md`](../plan/archive/2026-12-mvp/todo.md), in the section "Phase 0 spike results".

- **Date:** 2026-12-19
- **Machine:** the owner's PC, Windows 11, 16 GB VRAM GPU, 64 GB RAM. Ollama runs locally.
- **Speech-to-text:** faster-whisper `large-v3-turbo` on CUDA, float16, language `de`.
- **Evaluation set:** `tests/data/corrections_de.toml`, with 78 sentences containing 86 mistakes and 20 correct
  sentences. After the runs, ok-10 was replaced in PR #7 and vo-02 was corrected by the owner.
- **Recordings:** 20 owner recordings with 23 deliberate mistakes. They are kept outside the repository.

## Runs

| Run | Code | Thinking | Report |
|---|---|---|---|
| 1 | after PR #6 | on (the models' default) | [corrections-report.md](corrections-report.md) |
| 2 | after PR #7: matching fixes, `think` switch, memory reporting | off | [corrections-report2.md](corrections-report2.md) |

Run 1 measured reasoning time as part of each answer, and its matching missed correct fixes whose span was wider or
narrower than expected. Use run 2 figures unless a run-1 figure is quoted.

## Speech-to-text (`eval-stt`)

| Measure | Result | Target |
|---|---|---|
| Mistakes kept in the transcript | 14 of 23 (61%) | PRD: 70% |
| Word error rate | 11.8% | — |
| Transcription, warm median / cold first file | 131 ms / 2.3 s | — |

Whisper most often loses mistakes in word endings, because it writes the expected form (*komme → kommen*,
*Jahre → Jahren*). Survival is mixed across the other categories. The owner accepted transcript editing (FR2) as the
main path.

## Live turn (`eval-live`, run 2)

The time below covers speech-to-text plus the model's reply. Text-to-speech is not included yet, so the time is a
lower bound for NFR3. GPU memory is the reading from `nvidia-smi`, because Ollama under-reports it.

| Model | Median time | GPU memory | Verdict |
|---|---|---|---|
| gemma4:12b | 316 ms | 12.8 / 15.9 GB | chosen |
| qwen3.5:9b | 330 ms | 10.5 / 15.9 GB | passes; took 18 s per turn with thinking on |
| gemma4:26b | 2.2 s | 15.6 / 15.9 GB | unsuitable: 21% runs on the CPU, and speech-to-text slowed to 841 ms |

## Review (`eval-corrections`)

"Precision, estimated" comes from the orchestrator judging each unmatched suggestion by hand. The owner has not
marked these rows. "Time for 20 turns" is the warm median per sentence × 20.

| Model | Run | Recall | False positives (of 20) | Matched precision (lower bound) | Precision, estimated | Time for 20 turns |
|---|---|---|---|---|---|---|
| gemma4:12b | 2 | 94% | 0 | 95% | ~96% | 16 s |
| gemma4:26b | 2 | 99% | 0 | 99% | ~99% | 22 s |
| gpt-oss:20b | 2 | 80% | 2 | 90% | ~94% | 19 s |
| gemma4:12b | 1 | 98% | 0 | 99% | — | 69 s |
| mistral-small3.2 | 1 | 76% | 1 | 81% | ~88% (fails NFR6) | 138 s |

## Outcome

- **Model choice:** gemma4:12b for both the live and the review model, with thinking off (ADR-005). gemma4:26b reviews
  better, but it is slower, so the owner chose speed for now. It is the measured upgrade path for review.
- **Phase 0 limits:** NFR3, NFR4, NFR5 and NFR6 are met within what Phase 0 can measure.
- **Missed target:** speech-to-text keeps 61% of mistakes, below the 70% target. Transcript editing (FR2) mitigates
  this.
- **Hardware tests:** `uv run pytest -m "gpu or ollama"` passed on the owner's machine.
- **Default suite:** 661 tests at 99.94% coverage.
