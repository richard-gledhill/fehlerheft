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
| Phase 1 Checkpoint 3, Task 6 | Done by the owner (2026-12-20): two real typed sessions on gemma4:12b | — | Review 1 took 11 s, review 2 (shorter) 6 s, well inside NFR5. Owner found it quick and responsive; no wrong corrections reported. Feature request (in-session review of a turn) recorded in [backlog.md](../../../backlog.md). |

## Phase 2: Voice

Owner decisions (2026-12-20; plan.md "Proposals for the owner"): all four approved.
- Audio is kept until the review starts, then deleted unless `keep_audio` is on. Applied to SPEC.md §5.1 and §5.2
  and to PRD FR2.2 and QU-2 (d931ae3).
- SPEC.md is updated for the rest: `turn.reply_ms` (§4), kept recordings beside the database (§2.4), Ogg and MP4
  uploads (§3), the cache working folder (§5.1), and Whisper unloaded at review start when the models differ (§2.6).
- Piper is installed: piper-tts 1.9.2 with `uv tool`, and the voice `de_DE-thorsten-high` is in
  `C:\Users\rich_\AppData\Local\fehlerheft\voices` (Checkpoint 2 Task 7).

### Checkpoint 1: Voice turns (`feat/phase-2-voice-turns`)

- [x] Task 1: `audio` module: session folders (cache dir with `appauthor=False`), upload sniffing and size cap, safe
  paths, cleanup at review start, orphans; `Store.clear_audio_paths` (FR2.2, NFR1, NFR8).
- [x] Task 2: `Transcriber.load`/`unload`, a lock in `FasterWhisperTranscriber`, `whisper_*` settings; `gpu` test for
  PyAV-encoded browser formats (FR1, FR7, NFR4). After Task 1: both change `config.py`.
- [x] Task 3: Voice upload route and the multipart size guard for every multipart request; STT success and failure
  (FR1, FR2, NFR1).
- [x] Task 4: Replay route, audio deleted at review start unless kept, orphans, keep-audio checkbox, "Heard: …"
  (FR2, FR2.2, NFR1).
- [x] Task 5: Push-to-talk in the browser, `static/ptt.js` (FR1, FR1.1, FR2.1).
- [x] Task 6: Docs for speaking, replay, correcting what was heard and keeping audio.
- [x] After merge: the orchestrator runs `uv run pytest -m gpu -k browser_formats` if this machine has the GPU stack;
  otherwise it joins Checkpoint 3 Task 5.

### Checkpoint 2: Spoken replies (`feat/phase-2-spoken-replies`)

- [x] Task 1: `Synthesizer` seam: `HttpSynthesizer`, `FakeSynthesizer`, `tts_*` settings (FR1, FR7, NFR1, NFR2).
- [x] Task 2: `services`: start, check and stop the Piper server. The whole process tree is covered: on Windows a
  suspended start, assigned to a kill-on-close Job object, then resumed; on Linux a process group. A pid file lists
  the launcher and the interpreter, for a hard-killed `serve` (FR1, FR7, NFR1, NFR2, NFR7).
- [x] Task 3: `doctor` TTS checks: Piper tool, voice file, TTS server (FR1, FR7, NFR2, NFR7).
- [x] Task 4: Spoken replies, partner replay and playback speed (FR1, FR1.5, FR2.2).
- [x] Task 5: Spoken help: repeat more slowly, spoken "simpler", hide or show partner text (FR1.4).
- [x] Task 6: Docs for installing Piper and the voice, spoken replies, playback speed and help.
- [x] Task 7: Piper and the German voice installed by the owner (2026-12-20). `uv tool install "piper-tts[http]"` gave
  piper-tts 1.9.2, and `de_DE-thorsten-high` (114 MB) is in `C:\Users\rich_\AppData\Local\fehlerheft\voices`, the
  default `voice_dir`.
- [x] After merge: the orchestrator runs `uv run pytest -m tts` on this machine, including the tests that check the
  server stops (after `stop()` and after a hard-killed parent), and records whether the uv launcher already kills
  its child without our Job object (the **[Inf]** in plan.md). Then `uv run fehlerheft doctor` should show the Piper
  and voice lines as ok.

### Checkpoint 3: Latency, VRAM and `serve` (`feat/phase-2-latency-serve`)

- [x] Task 1: Latency instrumentation: `turn.reply_ms` (migration 2), the browser timing post, the Timing section
  (NFR3, NFR5).
- [x] Task 2: VRAM handover in `services`: warm-up (cancelled and joined inside the background review job before
  unloading), `keep_alive`, unloading around the review; the NFR4 test also checks `size_vram == size` (NFR3, NFR4,
  FR7.1). After Task 1, because both change `web/sessions.py`.
- [x] Task 3: `fehlerheft serve` starts and stops everything; `--no-tts` (NFR3, NFR4, FR9, NFR7).
- [x] Task 4: Docs for `serve`, timing, GPU memory and the review handover.
- [x] Task 5: **NEEDS YOU**: hardware tests and one 15-minute voice session. Steps (PowerShell, in the repository):
  1. `git pull` on `phase-2`, then `uv sync`.
  2. `uv run fehlerheft doctor` shows no failures. The TTS server line may warn ("`fehlerheft serve` starts it").
  3. Hardware tests (skip any the orchestrator reports as already passed). The tests that need a recording or a
     second model skip with a reason if the variable is unset or the file is missing.
     `$env:FEHLERHEFT_TEST_AUDIO = "C:\Users\rich_\local\fehlerheft-eval-stt\01.m4a"` then
     `$env:FEHLERHEFT_TEST_MODEL = "gemma4:12b"` then
     `uv run pytest -m "gpu or ollama or tts" -rs` (`-rs` lists any skips and their reasons). To also test the review
     handover, first set `$env:FEHLERHEFT_TEST_REVIEW_MODEL = "gemma4:26b"` (only if that model is pulled).
  4. `uv run fehlerheft serve`. The console says the TTS server started; the browser opens at
     `http://127.0.0.1:8765`. Allow the microphone when the browser asks.
  5. In a second PowerShell window, run `nvidia-smi` once the first reply has played, and note the memory used
     (NFR4: at most 16 GB).
  6. On the start page, tick "Keep my recordings after the review starts". Start a session at your level with a
     scenario and recasts on. Speak for about 15 minutes (aim for 20 or more turns) by holding "Hold to talk" (or
     Space). Along the way, try each of these once:
     - replay one of your turns, and correct one heard text;
     - change the playback speed;
     - "Repeat more slowly", "Say it more simply" and "Explain in English";
     - hide the partner text, then show one reply;
     - send one typed turn.
  7. Open the Timing section on the session page. Note the end-to-end median and maximum (NFR3: median at most 3 s
     from releasing the button to the start of the spoken reply) and the STT, LLM and TTS medians.
  8. Press "End session". On the transcript page, replay one of your turns (audio is kept until the review starts),
     make any last edits, press "Start review", and note the review time the review page shows (NFR5: at most
     2 minutes). Accept or reject every mistake.
  9. Check the audio folders. `C:\Users\rich_\AppData\Local\fehlerheft\Cache` is `user_cache_dir("fehlerheft",
     appauthor=False)`, and `...\Local\fehlerheft` is the data folder.
     - `Get-ChildItem "$env:LOCALAPPDATA\fehlerheft\Cache\audio" -Recurse` lists nothing for that session (the working
       folder is gone).
     - `Get-ChildItem "$env:LOCALAPPDATA\fehlerheft\audio" -Recurse` lists only `rec-*` files for that session (your
       recordings, kept; no `reply-*` files). Note their extension (`.webm`, `.ogg` or `.mp4`).
  10. Decode one kept browser recording with faster-whisper. This is the evidence that real `MediaRecorder` output
      decodes (SPEC.md §3). Put one file's full path in the first line, then run the second:
      `$rec = (Get-ChildItem "$env:LOCALAPPDATA\fehlerheft\audio" -Recurse -Filter "rec-*" | Select-Object -First 1).FullName`
      `uv run python -c "import sys; from faster_whisper import decode_audio; a = decode_audio(sys.argv[1]); print(len(a) / 16000, 's decoded')" $rec`
      It should print a length in seconds and no error.
  11. Stop `serve` with Ctrl+C. Check that the TTS server stopped. It has stopped if either of these holds:
      - `Invoke-WebRequest http://127.0.0.1:5000/health -TimeoutSec 3` fails (cannot connect);
      - `Get-NetTCPConnection -LocalPort 5000 -State Listen -ErrorAction SilentlyContinue` prints nothing.

      If the server is still answering, note it: the Piper process tree was orphaned.
      Also check that the pid file is gone: `Test-Path "$env:LOCALAPPDATA\fehlerheft\Cache\tts.pid"` should print
      `False`. This is the only check of the graceful Ctrl+C path (the pid file is removed only on a normal stop).
  12. Optional: turn "Keep my recordings" off again on the start page, and delete the kept folder if you don't want
      the recordings: `Remove-Item "$env:LOCALAPPDATA\fehlerheft\audio" -Recurse`.
  13. Tell the orchestrator:
      - the hardware test result, and any skips;
      - the end-to-end median and maximum, and the three stage medians;
      - the `nvidia-smi` figure and the review time;
      - whether the voice is good enough (keep Piper, or try Kokoro, per ADR-003);
      - the kept recordings' extension and whether step 10 decoded;
      - whether the TTS server stopped in step 11;
      - anything in the browser that did not work (push-to-talk, autoplay, replay, speed, help).
  14. Review the phase PR from `phase-2` to `main` when it is opened.
- [x] Task 6: Record the outcomes (NFR3, NFR4, NFR5). Waits on Task 5. Then the acceptance-verifier and the phase PR
  to `main`.
- [x] **NEEDS YOU, later, owner-approved (not part of this phase's run):** approved and done 2026-12-21. Once the phase PR is merged and the MVP is
  accepted, approve archiving this spec per [`plan/README.md`](../../README.md): move `SPEC.md`, `plan.md` and `todo.md`
  together into `plan/archive/<YYYY-MM>-mvp/`, set SPEC.md's status to `Done` and fill its Delivery section, and set
  the PRD's Status to `Done` and fill its Delivery section (the PRD is edited only with your approval).

### Outcomes

| Task | Result | PR | Notes |
|---|---|---|---|
| Phase 2 Checkpoint 1, Tasks 1–6 | Done: `audio` module, transcriber load/unload and whisper settings, voice upload with the multipart size guard, replay and recordings deleted at review start unless kept, push-to-talk (`ptt.js`), docs; 1078 tests, 99.56% coverage | #18 | `gpu` browser-format decode test passed 3/3 here (PyAV-encoded; real `MediaRecorder` evidence comes from the owner session). Tests now run with cache, data and config folders under `tmp_path` and no stray `FEHLERHEFT_*` variables. `ptt.js` has no unit tests (no Node); its behaviour is checked in the owner session. |
| Phase 2 Checkpoint 2, Tasks 1–6 | Done: `Synthesizer` seam and `HttpSynthesizer`, `services` (Piper start, check and stop with the whole process tree; pid file for a hard-killed `serve`), `doctor` TTS checks, spoken replies with replay and playback speed, spoken help (repeat more slowly, spoken simpler, hide partner text), docs; 1174 tests, 97.4% coverage | #19 | `tts` tests on this machine pass: synthesis about 150–215 ms per sentence; `length_scale` 1.5 is about 1.4× longer; `/health` stops after `stop()` and after a hard-killed parent. **[Test]**: the uv launcher already kills its child on `terminate()`; the Job object stays for a hard-killed `serve`. `serve` does not start Piper yet (Checkpoint 3). Follow-ups for CP3 Task 1: remove an empty work folder after a discarded reply, comment the status re-checks in `_save_reply`, set the hide-text class from the stored value. |
| Phase 2 Checkpoint 2, Task 7 | Done by the orchestrator with the owner's approval (2026-12-20): piper-tts 1.9.2 (`uv tool`), voice `de_DE-thorsten-high` in the default `voice_dir` | — | — |
| Phase 2 Checkpoint 3, Tasks 1–4 | Done: `turn.reply_ms` (migration 2) and the Timing section, `services.Handover` (warm-up at session start, `live_keep_alive`, unloading around the review when the models differ), `serve` starts and stops Piper with `--no-tts` and a text-only fallback, docs; 1253 tests, 97.5% coverage | #20 | `gpu`+`ollama` handover test passed here: gemma4:12b plus Whisper 12.7 GB, fully on the GPU; with a different review model `before_review` freed it to 1.9 GB. Ollama rejects a unitless `keep_alive` string (400), so a bare number is sent as an int. A `serve` smoke run started Piper and the app and left nothing running after stop (via the Job object); the graceful Ctrl+C path is checked in Task 5 step 11. Reply timing (`ptt.js`) has not run in a browser yet. |
| Phase 2 Checkpoint 3, Tasks 5–6 | Done by the owner (2026-12-21) in Firefox, then recorded; feedback fixes merged | #25 | **NFR3:** end to end median 1.0 s, longest 1.2 s (speech to text 0.3 s, model 0.2 s, voice 0.2 s, other 0.2 s). **NFR4:** `nvidia-smi` 12,853 of 16,303 MiB during the session. **NFR5:** review under 30 s (short session). Hardware tests: 7 passed, 3 skipped (`FEHLERHEFT_TEST_MODEL` and `FEHLERHEFT_TEST_AUDIO` unset; the Phase 0–1 runs cover them); the 2 synthesizer `tts` tests failed only because no Piper was running, and passed here once started; they now start their own Piper (`uv run pytest -m tts -rs`: 5 passed). Kept recordings are `.webm` and moved to `<data dir>/audio/session-9` at review start; partner audio deleted; one recording decoded (3.49 s). Ctrl+C stopped Piper and removed `tts.pid`. Voice: keep Piper. Fixed in #25: default speed 0.8, replay (one audio at a time, restart from 0, `Cache-Control`), goodbye without a question (prompt version 2), opening line autoplays after 0.7 s (start form posts with HTMX), a second `serve` exits instead of stopping the first one's Piper. Backlog: re-record (#22), voice choice (#23), grouped review (#24). The replay and autoplay fixes are not yet tried in Firefox. |
