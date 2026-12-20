# To do: Fehlerheft MVP

Task list for [`plan.md`](plan.md). Tick a task when its check passes and its checkpoint PR is merged into the
phase branch. **NEEDS YOU** marks a step only the owner can do.

Owner answers (Task 9; SPEC.md §11 open questions):
- QU-6: keep MIT. Nothing GPL is imported and Piper runs as a separate process (ADR-003); the owner would change the
  licence if ever needed.
- QU-7: yes, the orchestrator merges checkpoint PRs into the phase branch.
- QU-8: gemma4:12b for both the live and review model, thinking off (ADR-005).
- QU-9: no `fable` model; Opus is the top of the escalation ladder. A task Opus cannot fix is marked NEEDS YOU.

## Phase 0: Foundations and spike

### Checkpoint 1: Project bootstrap (`chore/phase-0-bootstrap`)

- [x] Task 1: Rename the package to `fehlerheft` (PRD QU-4, NFR7). Check: no template names left; `import fehlerheft`; `make docs-test`.
- [x] Task 2: `AGENTS.md`, `README.md` and `CONTEXT.md` filled for Fehlerheft (FR3, FR4, FR4.1, FR3.3 terms). Check: `make docs-test`; docs layout test.
- [x] Task 3: CLI skeleton with `doctor` (FR7, NFR2, NFR7). Check: `fehlerheft doctor` runs; every check's ok/fail path tested.
- [x] Task 4: **NEEDS YOU** — fill the placeholders in `docs/development/conventions.md`. The proposed text is in
  the Checkpoint 1 PR description. Copy it in (or edit it) and commit it on `phase-0` or `main`. Nothing waits on it.

### Checkpoint 2: Spike harness and model choice (`feat/phase-0-spike-harness`)

- [x] Task 1: ADR-001 to ADR-004 (FR7, FR9, NFR1, NFR7, NFR8). Check: docs layout test.
- [x] Task 2: `ChatModel` protocol, `OllamaChatModel`, fake, hardware markers (FR7, FR7.1, NFR1, NFR2). Check: mock-transport tests.
- [x] Task 3: `Transcriber` protocol, `FasterWhisperTranscriber`, fake, `doctor` GPU/CUDA checks (FR1, FR7, NFR2, NFR4, NFR7). Check: stand-in model tests.
- [x] Task 4: `eval-stt` (riskiest assumption, FR2, NFR3). Check: fake-transcriber tests.
- [x] Task 5: Review slice: categories, `Mistake`, `review_sentence`, review prompt (FR3, FR3.1, FR7.3 all partial; NFR6). Check: fake-model tests; wheel contains data files.
- [x] Task 6: `tests/data/corrections_de.toml`, ≥50 mistakes + ≥15 correct (NFR6, FR3.1). Check: schema test.
- [x] Task 7: `eval-corrections` (NFR5, NFR6, FR7.1). Check: fake-model tests; report file.
- [x] Task 8: `eval-live`: STT + live-model latency and VRAM per candidate (NFR3, NFR4, FR7.1). Check: fake tests.
- [x] Task 9: **NEEDS YOU** — environment, recordings, evaluations, model choice. Steps:
  1. Install Ollama for Windows from <https://ollama.com/download> if it is not installed, and start it.
  2. Check the current tags of the QU-8 candidates on <https://ollama.com/library>, then pull them, for example
     `ollama pull gemma4:12b`, `ollama pull qwen3.5:9b`, `ollama pull mistral-small`, `ollama pull gpt-oss:20b`.
  3. In the repository: `uv sync`, then
     `uv run fehlerheft doctor --model <live candidate> --model <review candidate>`. Fix each failed line using
     the fix it prints (a CUDA 12.8+ driver; on Windows `uv sync` installs the `nvidia-cublas-cu12` wheel that
     CTranslate2 needs, and Fehlerheft registers its DLL folder itself, so nothing goes on PATH).
     Rerun until only the TTS and voice-file lines warn.
  4. Record about 20 sentences, each with one or two deliberate A1/A2 mistakes, as `01.m4a` … `20.m4a` (Windows
     Sound Recorder's default is fine; `.wav` also works) in a folder outside the repository, for example
     `C:\Users\rich_\fehlerheft-eval-stt\`. Next to each, write `NN.txt` with exactly what you said, each deliberate
     mistake in square brackets: `Gestern [habe] ich ins Kino [gegeht].`
  5. Run the hardware tests: `$env:FEHLERHEFT_TEST_AUDIO = "C:\Users\rich_\fehlerheft-eval-stt\01.m4a"` then
     `$env:FEHLERHEFT_TEST_MODEL = "<live candidate>"` then `uv run pytest -m "gpu or ollama"`.
  6. `uv run fehlerheft eval-stt C:\Users\rich_\fehlerheft-eval-stt --json stt-results.json`
  7. `uv run fehlerheft eval-live --model <live candidate 1> --model <live candidate 2> C:\Users\rich_\fehlerheft-eval-stt`
  8. `uv run fehlerheft eval-corrections --model <review candidate 1> --model <review candidate 2> --model <live candidate> --out corrections-report.md`
     Mark each row in the report's "unmatched suggestions" table right or wrong.
  9. Spot-check about 15 entries of `tests/data/corrections_de.toml` and note any wrong expected correction.
  10. Tell the orchestrator: the `eval-stt` totals, the `eval-live` medians and VRAM per model, the `eval-corrections` summary per model (with your judgement of
     the unmatched rows), your chosen live and review models (QU-8), and your answers to QU-6, QU-7 and QU-9.
- [x] Task 10: Record the spike results and write ADR-005 (NFR3, NFR5, NFR6, FR7.1). Waits on Task 9. Then the
  acceptance-verifier and the phase PR to `main`.

### Outcomes

| Task | Result | PR | Notes |
|---|---|---|---|
| Phase 0 Checkpoint 1, Tasks 1–3 | Done: package `fehlerheft`, docs, CLI with `doctor`; 127 tests, 100% coverage | #3 | Template docs-layout test rewritten (plan files now expected). Task 4 (conventions.md) waits on the owner. |
| Phase 0 Checkpoint 2, Tasks 1–8 | Done: ADR-001–004 (Proposed), ChatModel/Transcriber seams, `eval-stt`, `eval-live`, `eval-corrections`, review slice, 78 + 20 sentence evaluation set; 590 tests, 99.7% coverage | #4 | For Phase 1: `OllamaChatModel` needs `close()`; `_overlap` in eval_corrections uses the first occurrence only; pin hatchling the same in build-system and dev group. `av` wheels bundle LGPL FFmpeg (dynamic, acceptable under ADR-003). |
| Phase 0 Checkpoint 2, Tasks 9–10 | Done: spike results recorded, ADR-005 (Accepted): gemma4:12b for live and review, thinking off | #7, #8 | See "Phase 0 spike results" below. |

### Phase 0 spike results

Owner's PC, Windows 11, 16 GB VRAM GPU, 64 GB RAM. Raw outputs: run 1 before the fixes (thinking on), run 2 after PR #7
(thinking off, case-sensitive region matching). Figures are run 2 unless stated.

- **STT (`eval-stt`, 23 deliberate mistakes):** 14/23 survived transcription (61%), below the PRD's 70% target.
  Mistakes in word endings are lost most often (Whisper writes the expected form), but survival is mixed across
  categories: two conjugation mistakes survived and one word-order mistake was lost. Word error rate 11.8%; warm transcription median 131 ms, cold 2.3 s.
- **Live (`eval-live`):** gemma4:12b STT+LLM median 316 ms, 12.8 / 15.9 GB (nvidia-smi); qwen3.5:9b 330 ms (about
  18 s in run 1 with thinking on); gemma4:26b about 2.2 s, 21% on CPU, 15.6 / 15.9 GB, slowed STT to 841 ms: it fits only
  by putting 21% on the CPU, with 0.3 GB spare, so it is unsuitable as a live model. Ollama under-reports size and size_vram: trust nvidia-smi.
- **Review (`eval-corrections`, 86 expected mistakes, 20 correct sentences):** gemma4:12b recall 94%, 0/20 false
  positives, 16 s per 20 turns; gemma4:26b 99%, 0/20, 22 s; gpt-oss:20b 80%, 2/20, 19 s. Run 1 (thinking on):
  gemma4:12b recall 98% but 69 s; mistral-small3.2 failed NFR6 (about 88% precision) and NFR5 (about 138 s). Estimated precision after the orchestrator's judgement
  of the unmatched rows (not hand-labelled): 26b about 99%, 12b about 96%, gpt-oss about 94%.
- **Decision (ADR-005):** gemma4:12b for both roles, thinking off. gemma4:26b reviews better but the owner finds the
  speed cost not worth it for now; it is the measured upgrade path for review (the live model is unloaded first, so it
  can run partly offloaded).

Carry-over for Phase 1 and 2:
- The STT survival rate is below target. Transcript editing (FR2) is the main mitigation. Follow-ups to try: low-confidence
  word highlighting; non-turbo `large-v3` or an `initial_prompt` via `eval-stt`; a case-insensitive fallback in
  `eval_corrections._occurrences`.
- Review prompt: gemma4:12b duplicated "geschrieben" (pa-05), misread vo-01 and changed tense in tw-07; look at these when tuning the prompt.
- Spot-check of `corrections_de.toml` (Task 9 step 9): not reported by the owner yet. Reviewing the runs found one ambiguous item (ok-10), replaced in PR #7; the owner's spot-check is still open.
- The SPEC.md open-questions list (QU-6, QU-7, QU-8, QU-9) and any model default in SPEC.md need the owner to update them.

## Phase 1: Text tutor

### Checkpoint 1: Foundations (`feat/phase-1-foundations`)

- [x] Task 1: `config`: settings, `config.toml`, environment overrides, `fehlerheft config [--init [--languages]]`; Phase 0
  commands default to it (FR7, FR7.1, FR3.1, NFR1, NFR2).
- [x] Task 2: `store`: schema and migrations, all SQL, mastery, category counts (FR2, FR4, FR4.2, NFR8).
- [x] Task 3: `scenarios.toml` and user-folder overrides for language data (FR1.3, FR3.1, FR7.3).
- [x] Task 4: Phase 0 carry-overs: `OllamaChatModel.close()`, hatchling pin, stale RFC README link (FR7).
- [x] Task 5: Docs for config and language overrides.

### Checkpoint 2: Text tutor (`feat/phase-1-text-tutor`)

- [x] Task 1: Partner prompt and `tutor` (FR1.2, FR1.3, FR1.4, FR3.3, FR4.1).
- [x] Task 2: Web app foundation and `fehlerheft serve` (FR9, NFR1, NFR2, NFR7).
- [x] Task 3: Sessions and typed turns end to end, edit, help (FR1.2, FR1.3, FR1.4, FR2, FR2.1, FR3.3, FR9).
- [x] Task 4: Docs for `serve` and typed sessions.

### Checkpoint 3: Review and memory (`feat/phase-1-review-memory`)

- [x] Task 1: Session review with pattern identity and correct uses (FR3, FR3.1, FR4, FR4.2, NFR5, NFR6).
- [x] Task 2: `memory`: focus selection (FR4, FR4.1).
- [x] Task 3: Review flow in the web app, patterns page, focus at session start (FR3, FR3.2, FR4, FR4.1, FR4.2,
  FR7.1, NFR4, NFR5).
- [x] Task 4: `eval-corrections` on the shipped prompt, and the NFR6 run with `gemma4:12b` (NFR5, NFR6).
- [x] Task 5: Docs for review, patterns, focus and mastery.
- [x] Task 6: **NEEDS YOU**: two real typed sessions. Steps:
  1. `git pull` on `phase-1`, then `uv sync`.
  2. `uv run fehlerheft doctor` shows no failures (TTS warnings are expected until Phase 2).
  3. `uv run fehlerheft serve`; the browser opens at `http://127.0.0.1:8765`.
  4. Session 1: your level, any scenario, recasts on, about 10 typed turns; try one edit and both help buttons.
     Check that replies fit your level, the partner keeps the scenario role, and recasts appear. End it, make any
     last edits, start the review.
  5. On the review page note how long the review took; accept or reject every mistake; note any wrong correction.
  6. Session 2 (same day is fine), recasts off: note whether the partner gave you chances to use session 1's
     patterns, and that it no longer recasts.
  7. Report the review times, the wrong corrections (if any), and what you saw in steps 4 and 6.

### Outcomes

| Task | Result | PR | Notes |
|---|---|---|---|
| Phase 1 Checkpoint 1, Tasks 1–5 | Done: `config`, `store`, scenarios and overrides, carry-overs, docs; 759 tests, 99.95% coverage | #12 | Schema additions to SPEC.md §4 for the owner (see plan Decisions). A re-run review keeps decided mistakes but does not de-duplicate new proposals against them; reachable only if re-review from `reviewed` is ever allowed (today only `review_failed` retries, which store nothing). |
| Phase 1 Checkpoint 2, Tasks 1–4 | Done: partner prompt and `tutor`, web app with Host/Origin guards and vendored HTMX 2.0.11, typed sessions with edits, help and retry, `fehlerheft serve`; 892 tests, 99.89% coverage | #13 | Smoke run on gemma4:12b (A2, café): in role, natural recast, 0.24–0.3 s replies. Prompt notes: not every mistake is recast; "say it more simply" barely simplifies simple lines. `opentelemetry-api` (Apache-2.0, API only, no exporter) arrives with fastapi; note in the phase PR. deptry ignores `python-multipart` (runtime import by FastAPI). |
| Phase 1 Checkpoint 3, Tasks 1–5 | Done: whole-session review with pattern identity and correct uses, focus selection, review flow with decisions and the patterns page, `eval-corrections` on the shipped prompt, docs; 993 tests, 99.64% coverage | #14 | NFR6 on gemma4:12b (shipped prompt, `.temp/phase-1-corrections-r2.md`): matched precision 96% (81/84), judged about 98% (vo-01 *zum Arzt gehen* right; pa-08 misses *bin→habe*, tw-07 changes tense: wrong), recall 94% (81/86), 0/20 false positives, median 1.0 s per turn, about 20 s per 20 turns, 0 suggestions dropped for a bad pattern key. Pattern identity changed from the plan's difflib ≥ 0.85 to an exact word multiset (any order, no typo tolerance): the ratio and typo rules merged opposite rules (sein/haben, einen/einem, separable/inseparable). The live model is unloaded at review start, not at session end. |
| Phase 1 Checkpoint 3, Task 6 | Done by the owner (2026-12-20): two real typed sessions on gemma4:12b | — | Review 1 took 11 s, review 2 (shorter) 6 s, well inside NFR5. Owner found it quick and responsive; no wrong corrections reported. Feature request (in-session review of a turn) recorded in [backlog.md](../backlog.md). |
