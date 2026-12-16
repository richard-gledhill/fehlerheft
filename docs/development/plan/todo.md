# To do: Fehlerheft MVP

Task list for [`plan.md`](plan.md). Tick a task when its check passes and its checkpoint PR is merged into the
phase branch. **NEEDS YOU** marks a step only the owner can do.

Standing answers (SPEC.md §11 defaults, until the owner says otherwise):
- QU-7: the orchestrator merges checkpoint PRs into the phase branch.
- QU-9: `fable` is **not** allowed. A task Opus cannot fix is marked NEEDS YOU.

## Phase 0: Foundations and spike

### Checkpoint 1: Project bootstrap (`chore/phase-0-bootstrap`)

- [x] Task 1: Rename the package to `fehlerheft` (PRD QU-4, NFR7). Check: no template names left; `import fehlerheft`; `make docs-test`.
- [x] Task 2: `AGENTS.md`, `README.md` and `CONTEXT.md` filled for Fehlerheft (FR3, FR4, FR4.1, FR3.3 terms). Check: `make docs-test`; docs layout test.
- [x] Task 3: CLI skeleton with `doctor` (FR7, NFR2, NFR7). Check: `fehlerheft doctor` runs; every check's ok/fail path tested.
- [ ] Task 4: **NEEDS YOU** — fill the placeholders in `docs/development/conventions.md`. The proposed text is in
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
- [ ] Task 9: **NEEDS YOU** — environment, recordings, evaluations, model choice. Steps:
  1. Install Ollama for Windows from <https://ollama.com/download> if it is not installed, and start it.
  2. Check the current tags of the QU-8 candidates on <https://ollama.com/library>, then pull them, for example
     `ollama pull gemma4:12b`, `ollama pull qwen3.5:9b`, `ollama pull mistral-small`, `ollama pull gpt-oss:20b`.
  3. In the repository: `uv sync`, then
     `uv run fehlerheft doctor --model <live candidate> --model <review candidate>`. Fix each failed line using
     the fix it prints (CUDA 12.8+ driver; on Windows possibly `uv pip install nvidia-cublas-cu12 nvidia-cudnn-cu12`
      inside the project environment; `uv sync` and `make install` remove these again, so rerun that
     install after either). Rerun until only the TTS and voice-file lines warn.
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
- [ ] Task 10: Record the spike results and write ADR-005 (NFR3, NFR5, NFR6, FR7.1). Waits on Task 9. Then the
  acceptance-verifier and the phase PR to `main`.

### Outcomes

| Task | Result | PR | Notes |
|---|---|---|---|
| Phase 0 Checkpoint 1, Tasks 1–3 | Done: package `fehlerheft`, docs, CLI with `doctor`; 127 tests, 100% coverage | #3 | Template docs-layout test rewritten (plan files now expected). Task 4 (conventions.md) waits on the owner. |
| Phase 0 Checkpoint 2, Tasks 1–8 | Done: ADR-001–004 (Proposed), ChatModel/Transcriber seams, `eval-stt`, `eval-live`, `eval-corrections`, review slice, 78 + 20 sentence evaluation set; 590 tests, 99.7% coverage | #4 | For Phase 1: `OllamaChatModel` needs `close()`; `_overlap` in eval_corrections uses the first occurrence only; pin hatchling the same in build-system and dev group. `av` wheels bundle LGPL FFmpeg (dynamic, acceptable under ADR-003). |
