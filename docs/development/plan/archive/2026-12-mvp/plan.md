# Plan: Fehlerheft MVP

Implementation plan for [`SPEC.md`](SPEC.md) (Fehlerheft MVP, Phases 0–2). Requirements are cited as `FR…`/`NFR…`
from [`speaking-tutor-prd.md`](../../../requirements/speaking-tutor-prd.md). Code style and gates:
[`conventions.md`](../../../conventions.md), [`constraints.md`](../../../constraints.md). Build rules: SPEC.md §9.

This file is written one phase at a time. Task state lives in [`todo.md`](todo.md).

Every task's check ends with the full gates (`make check`, `make test`, run through `gate-runner`) unless it says
"docs only"; the check column names only what is specific to the task.

## Phase 0: Foundations and spike

Goal (SPEC.md §8): a renamed, documented package with a working `fehlerheft` command; the two spike evaluations
(`eval-stt`, `eval-corrections`) ready for the owner to run on the reference hardware; ADR-001 to ADR-004 written.
Exit: STT survival measured, live and review models chosen, ADRs accepted.

### Decisions for this phase

- **CLI library: `argparse`** (SPEC.md §3 prefers it when it keeps dependencies down; it does).
- **Pulled forward from Phase 1 to avoid throwaway spike code.** The evaluations need real model calls, a review
  prompt, a mistake schema and the category list, so Phase 0 builds the first slice of each, and Phase 1 extends
  rather than replaces them:
  - `models`: the `ChatModel` and `Transcriber` protocols with `OllamaChatModel` and `FasterWhisperTranscriber`,
    plus their test fakes. (`Synthesizer` stays in Phase 2.)
  - `review`: the `Mistake` model, the review prompt file and `review_sentence()` for one sentence. Context from
    earlier turns, pattern keys, storage and focus-pattern use stay in Phase 1 Checkpoint 3.
  - `languages`: `languages/de/categories.toml` and a loader for it. `scenarios.toml` and user-folder overrides
    stay in Phase 1 Checkpoint 1.
- **No `config` module yet.** Phase 0 commands take service URLs and model names as command-line options with
  local defaults (`http://127.0.0.1:11434` for Ollama). Phase 1 Checkpoint 1 adds `config` and points the options'
  defaults at it.
- **Untyped third-party packages.** `faster-whisper` and `ctranslate2` may ship no type hints. constraints.md
  forbids `# type: ignore` and loosening mypy, so the builder writes minimal typed stub files for the parts used,
  in `typings/<package>/__init__.pyi`, and adds `mypy_path = "typings"` to `[tool.mypy]`. This adds type
  information and weakens no check. If stubs prove unworkable, the task stops as NEEDS YOU.
- **Python 3.15.** `ctranslate2` has no Python 3.15 wheels (checked 2026-12-16 with `uv pip compile`), and CI tests
  3.12 and 3.15. `faster-whisper` is therefore added with the marker `python_version < "3.15"`; imports stay inside
  the functions that need them and tests inject stand-ins, so the 3.15 CI job still passes. Fehlerheft's own
  interpreter is 3.12 (`.python-version`). The phase PR tells the owner.
- **Hardware test markers** `gpu`, `ollama` and `tts` are registered in `pyproject.toml` and excluded by default
  through `addopts` (SPEC.md §7).
- **Branches.** Phase branch `phase-0`. Checkpoint branches follow `conventions.md`:
  `chore/phase-0-bootstrap` and `feat/phase-0-spike-harness`, each merged into `phase-0` by PR.
- **Open questions** QU-6, QU-7 and QU-9 had no answer at planning time, so their SPEC.md defaults applied (owner answers are in `todo.md`): Piper runs as a
  separate process (ADR-003); the orchestrator merges checkpoint PRs into the phase branch; `fable` is not used.

### Checkpoint 1: Project bootstrap

Branch `chore/phase-0-bootstrap`. One PR into `phase-0`.

| Task | What | Requirements | Check |
|---|---|---|---|
| 1 | **Rename the package** `python_uv_template` → `fehlerheft`. In `pyproject.toml`: `name = "fehlerheft"`, a one-line description from the PRD title, `keywords`, project URLs pointing at `richard-gledhill/fehlerheft` (GitHub Pages URL `https://richard-gledhill.github.io/fehlerheft/`), hatch wheel/sdist paths. Keep the `Private :: Do Not Upload` classifier (SPEC.md §8: remove only if the owner asks). Delete `foo.py` and `tests/test_foo.py`. `src/fehlerheft/__init__.py`: module docstring, `__version__` from package metadata, and a `NullHandler` on the package logger (conventions.md). Keep `py.typed`. Update every remaining reference (`mkdocs.yml`, `docs/modules.md`, `docs/how-to-use.md`, `CONTRIBUTING.md`, `tox.ini` if any); leave `.idea/` and `uv.lock` to tools (`uv lock` regenerates the lock). Confirm `LICENSE` is MIT with "Richard Gledhill" as holder (PRD QU-4). | PRD QU-4, NFR7 | `grep -rn "python_uv_template\|python-uv-template"` outside `.venv`, `.git`, `site`, `.idea` and caches finds nothing; `uv run python -c "import fehlerheft"`; `make docs-test` |
| 2 | **Project docs.** In `AGENTS.md` replace the placeholders in "What this is", "Commands" and "Architecture" with this project's facts from SPEC.md §2–§5 (single package `src/fehlerheft`, modules of §5.1, main flows of §5.2, model seams, config plan, CLI of §5.4); delete any "Template mode" section and any leftover template placeholder in `AGENTS.md` and `README.md`; fill the README's Usage section for the commands that exist after this checkpoint. Replace `CONTEXT.md`'s template with Fehlerheft's domain language: **turn**, **session**, **mistake**, **pattern**, **focus pattern**, **recast**, **review**, plus **learner**, **partner**, **level**, **scenario**, **category**, **heard text** / **final text**, each with a one-sentence definition and an _Avoid_ line. | FR3, FR4, FR4.1, FR3.3 (terms only) | Docs only: `make docs-test`; `uv run pytest tests/test_dev_docs_layout.py` |
| 3 | **CLI skeleton with `doctor`.** `src/fehlerheft/cli.py` (`main(argv) -> int`, `argparse` subcommands) and `[project.scripts] fehlerheft = "fehlerheft.cli:main"`. `src/fehlerheft/doctor.py`: a list of independent checks, each returning a result (name, ok/warn/fail, detail, fix text). Checks in this task: Python version and platform (Windows 11 or Linux, NFR7); Ollama reachable at `--ollama-url` (`GET /api/tags` via `httpx`) and each `--model` pulled; TTS server reachable at `--tts-url` (warn, not fail: TTS arrives in Phase 2); free disk space in the user data folder (`platformdirs`). Prints one line per check plus its fix, exits non-zero if any check fails. Checks take their HTTP client and probes as parameters so tests use `httpx.MockTransport` and stand-ins: no network in tests. GPU/CUDA and voice-file checks are added in Checkpoint 2, Task 3. Add `httpx` and `platformdirs` with `uv add` (check licence and Windows support first). | FR7 (local defaults), NFR2, NFR7 | `uv run fehlerheft doctor --help`; `uv run fehlerheft doctor` runs and reports (Ollama may be absent on CI); tests cover every check's ok and fail path |
| 4 | **NEEDS YOU: fill `conventions.md` placeholders.** The file is protected. The orchestrator writes the proposed replacement text for each placeholder (`<entry-point package>`, `<library package>`, `<the swappable parts…>`, `<fixture dir>`, `<external tools>`, `<CLI / public interface>`, `<roadmap>`, `<user guide>`, `<backlog>`, `<.temp/>` …) in the Checkpoint 1 PR description; the owner applies or edits it. | — | Owner applies; nothing else depends on it |

### Checkpoint 2: Spike harness and model choice

Branch `feat/phase-0-spike-harness`. One PR into `phase-0`.

| Task | What | Requirements | Check |
|---|---|---|---|
| 1 | **ADR-001 to ADR-004** in `docs/development/adr/` from `ADR-000-template.md`, one per SPEC.md §2 decision 1–4: web stack (FastAPI + Jinja2 + HTMX), model seams (`Protocol` + adapter + fake), TTS as a separate process over HTTP (GPL isolation; cites QU-6 and its default), SQLite via `sqlite3`. Options and reasons from SPEC.md §2–§3. Status `Proposed`; the owner accepts them when merging the phase PR. Update `docs/development/adr/README.md`'s index if it has one, and SPEC.md's `adrs` link is left alone (SPEC.md is not edited). | FR7, FR9, NFR1, NFR7, NFR8 | Docs only: `uv run pytest tests/test_dev_docs_layout.py`; files follow the template's headings |
| 2 | **`ChatModel` seam.** `src/fehlerheft/models/` package: `ChatModel` `Protocol` (send messages, optional JSON schema for structured output, returns text; model name and `keep_alive` as parameters), `OllamaChatModel` over `httpx` calling Ollama's `/api/chat` with `stream: false` and the schema in `format`. Errors (connection refused, non-200, malformed JSON) raise one module error type with a readable message. Scriptable `FakeChatModel` in `tests/fakes.py`. Register pytest markers `gpu`, `ollama`, `tts` in `pyproject.toml` and exclude them by default via `addopts`. One `ollama`-marked smoke test against a real server. Verify the **[Inf]** claim that `format` accepts a JSON schema against Ollama's current API docs before relying on it; note the evidence in the module docstring. | FR7, FR7.1, NFR1, NFR2 | Unit tests with `httpx.MockTransport` cover success, structured output, and each error path; `uv run pytest -m ollama` listed as a NEEDS YOU run |
| 3 | **`Transcriber` seam.** `Transcriber` `Protocol` (audio file path → text, plus timing; any format faster-whisper's own decoder reads: `.wav`, `.m4a`, `.mp3`, `.ogg`, `.webm`), `FasterWhisperTranscriber` (model `large-v3-turbo`, `device="cuda"`, `compute_type="float16"`, `language="de"`; the `WhisperModel` is created lazily and can be injected), `FakeTranscriber` in `tests/fakes.py`. Add `faster-whisper` (marker `python_version < "3.15"`, see Decisions) and `ctranslate2` (imported directly by `doctor`, so deptry needs it declared) with `uv add`, after checking licences (both MIT), the CTranslate2 version (4.5+ for Blackwell, SPEC.md §3 **[Doc]**) and Windows wheels. Write stubs as in Decisions if mypy needs them. Import it inside the function that needs it so the CLI starts fast. Extend `doctor` with: CUDA devices visible to CTranslate2 (`ctranslate2.get_cuda_device_count()`), CUDA runtime DLLs loadable on Windows (`nvidia-cublas-cu12`/`nvidia-cudnn-cu12` hint as the fix, **[Inf]**), the Whisper model cached or downloadable, and a Piper voice file present (warning only, Phase 2 needs it; path from `--voice-file`). One `gpu`-marked test transcribing the audio file named by the environment variable `FEHLERHEFT_TEST_AUDIO` (one of the owner's Task 9 recordings) and skipping with a clear reason if it is unset. | FR1, FR7, NFR2, NFR4, NFR7 | Unit tests with an injected stand-in model; `doctor` tests for the new checks; `uv run pytest -m gpu` listed as a NEEDS YOU run |
| 4 | **`eval-stt <folder>`.** `src/fehlerheft/eval_stt.py` + CLI subcommand. Input: `NN.<audio>` (any format the `Transcriber` reads) + `NN.txt` pairs. In `NN.txt` each deliberate mistake is wrapped in square brackets, e.g. `Gestern [habe] ich ins Kino [gegeht].`; the brackets are stripped to get the reference text. Texts are normalised (case-folded, punctuation removed) and the reference is aligned word by word with the transcript (the same Levenshtein alignment that gives the word error rate). A mistake *survives* only if every reference word inside its brackets is aligned to an identical transcript word at that position; the same word appearing elsewhere does not count. Reports per file and in total: transcript, survived/total mistakes, word error rate (word-level Levenshtein, hand-written: no new dependency), and STT time. Plain-text table on stdout; `--json PATH` writes the same data. Missing or unpaired files are reported, not fatal. Document the folder format in `docs/how-to-use.md`. | PRD riskiest assumption, FR2, NFR3 (STT share) | Tests with `FakeTranscriber` and `tmp_path` folders: bracket parsing, survival, a mistake word that reappears elsewhere in the transcript but is corrected in place counts as *not* surviving, WER on known pairs, unpaired files, JSON output |
| 5 | **Review slice** (implementer override `opus`/`medium`, SPEC.md §9.1). `src/fehlerheft/languages/de/categories.toml` (keys and English names: word order, case, article/gender, verb conjugation, Perfekt auxiliary, vocabulary, prepositions, spelling, other) and a small loader in `src/fehlerheft/languages/__init__.py`. `src/fehlerheft/review.py`: `Mistake` model (pydantic: `original_span`, `corrected_span`, `corrected_sentence`, `category_key`, `explanation_en`, `confidence`; `pattern_key` optional, filled in Phase 1), its JSON schema, and `review_sentence(chat_model, sentence, level, categories, threshold) -> list[Mistake]` that drops results below the threshold and accepts "no mistakes". A suggestion whose `category_key` is not in the category list is dropped and logged (not raised), so one bad item does not lose the rest. Prompt in `src/fehlerheft/prompts/review.md` with a header naming the requirements it serves and the SPEC.md §6 review behaviour. Package data (TOML, prompt) is included in the wheel. | FR3 (partial), FR3.1 (partial: learner editing in Phase 1), FR7.3 (partial), NFR6 | Tests with `FakeChatModel`: valid output, empty list, below-threshold filtering, unknown category dropped, malformed JSON raises the module error; `uv build` wheel contains the data files |
| 6 | **Evaluation set** (implementer override `opus`/`medium`). `tests/data/corrections_de.toml`: at least 50 learner sentences at A1/A2 with known mistakes (each with the original span, one or more accepted corrected spans, an accepted corrected sentence and a category key from Task 5) and at least 15 correct sentences. Spread across all categories, with several Perfekt-auxiliary and article/gender items. A schema test checks counts, category keys and that every original span occurs in its sentence. | NFR6, FR3.1 (partial) | Schema test passes; owner spot-check is Task 9 |
| 7 | **`eval-corrections [--model …]`.** `src/fehlerheft/eval_corrections.py` + CLI subcommand. Runs `review_sentence` over the evaluation set with `OllamaChatModel` (or an injected model in tests). A suggestion is *matched* when its normalised `corrected_span` equals an accepted corrected span of an expected mistake in that sentence. Reports: matched precision (a lower bound: unmatched suggestions are listed for the owner to judge), recall, false positives on the correct sentences, per-category counts, total and per-sentence time (NFR5 proxy). `--out PATH` writes a Markdown report with an "unmatched suggestions" table the owner can mark right or wrong. `--model` may be repeated to compare candidates in one run, unloading each (`keep_alive: 0`) before the next (NFR4). | NFR5, NFR6, FR7.1 | Tests with `FakeChatModel` on a small `tmp_path` set: precision, recall, false positives, timing, report file; an `ollama`-marked run on three sentences |
| 8 | **`eval-live --model … <audio folder>`.** `src/fehlerheft/eval_live.py` + CLI subcommand: the data for choosing the live model (NFR3, NFR4). Loads `FasterWhisperTranscriber`, then for each candidate model runs about 5 turns: transcribe one recording from the folder, send it to the model with a short placeholder A2 partner prompt, time STT and LLM separately. Reports per model: median and maximum STT + LLM time (TTS is added in Phase 2, so this is a lower bound for NFR3), and the memory Ollama reports for the loaded model (`GET /api/ps`, `size` and `size_vram`; it under-reports, so treat it as a hint), plus total GPU memory used from `nvidia-smi` if it is on `PATH` (the trusted figure; missing is reported, not fatal). Unloads each model (`keep_alive: 0`) before the next. | NFR3, NFR4, FR7.1 | Tests with `FakeTranscriber`, `FakeChatModel` and `httpx.MockTransport` for `/api/ps`; the `nvidia-smi` probe is injected |
| 9 | **NEEDS YOU: environment, recordings, evaluations, model choice.** Exact steps are in `todo.md`. Owner fixes everything `fehlerheft doctor` reports; records about 20 sentences with deliberate mistakes; runs `eval-stt`, `eval-live` and `eval-corrections` for the QU-8 candidates; spot-checks `corrections_de.toml`; confirms the live and review models (QU-8) and answers QU-6, QU-7, QU-9. | QU-6, QU-7, QU-8, QU-9 | Owner reports the numbers |
| 10 | **Record the spike results** (after Task 9). Add the STT survival rate, word error rate, correction precision/recall and timings, and the chosen models, to the Phase 0 section of `todo.md`'s Outcomes; write ADR-005 "Live and review models" from the results. | NFR3, NFR5, NFR6, FR7.1 | Docs only |

### Order and dependencies

- Checkpoint 1 Tasks 1 → 3 are sequential (rename first). Task 2 can follow Task 1. Task 4 blocks nothing.
- Checkpoint 2: Task 1 is independent. Task 2 before Tasks 5, 7 and 8; Task 3 before Tasks 4 and 8; Task 5
  before Tasks 6 and 7. Tasks 1–8 form the Checkpoint 2 PR. Task 9 stops the unattended run.
- After the owner reports Task 9: Task 10 (on a small checkpoint branch `docs/phase-0-spike-results`), then the
  acceptance-verifier, then the phase PR to `main`. The verifier does not run before Task 10, because the exit
  criteria depend on the owner's measurements.
- The PR from `phase-0` to `main` fails the advisory branch-naming check (SPEC.md names the phase branch
  `phase-N`); its description says so.

## Phase 1: Text tutor (the core)

Goal (SPEC.md §8): a learner opens Fehlerheft in the browser, holds a typed conversation with a partner at their
level, ends the session, reviews the proposed mistakes, accepts or rejects each, and the next session steers
towards their most frequent unmastered patterns. No audio yet (Phase 2). Exit: acceptance-verifier passes the
Phase 1 requirements; **NEEDS YOU**: two real typed sessions, then review the phase PR.

### Decisions for this phase

- **Models.** Defaults come from ADR-005: `gemma4:12b` for both roles, thinking off. Because the two roles may share
  one model, the live model is unloaded when the review starts (not at session end) only when the review model differs (NFR4 forbids them
  sharing VRAM, not the same model staying loaded).
- **Config file.** `config.toml` in `platformdirs.user_config_dir("fehlerheft")`, read with `pydantic-settings`
  (its TOML source), environment variables `FEHLERHEFT_<FIELD>` override the file, and both override the defaults.
  A missing file means defaults. The Phase 0 commands' option defaults now come from config; explicit options still
  win.
- **Language data overrides (FR3.1, FR7.3).** A `categories.toml` or `scenarios.toml` in the config folder's
  `languages/de/` replaces the packaged file of the same name. This is how the learner edits the category list;
  `fehlerheft config --init --languages` copies both files there for editing (only on request, because a copy no
  longer follows package updates). A category key that existing mistakes use but the
  override drops is shown by its key and logged, never an error.
- **Store.** One `Store` object wrapping the database path; each public function opens a short-lived connection
  (`sqlite3`, WAL mode, foreign keys on) and always closes it (`contextlib.closing`: `with sqlite3.connect()`
  commits but does not close, and open files break `tmp_path` cleanup on Windows), so web requests and the
  background review never share a connection.
  Migrations are an ordered list of SQL scripts applied by `schema_version`. Database file:
  `platformdirs.user_data_dir("fehlerheft")/fehlerheft.db`, overridable in config (NFR8).
- **Schema additions to SPEC.md §4** (additions only; proposed to the owner in the phase PR so SPEC.md can be
  updated): `session.review_started_at`, `session.review_ended_at` (NFR5 evidence) and `session.review_error`;
  `pattern_use.mistake_id` (nullable: set for an incorrect use from an accepted mistake, so rejecting it removes
  exactly that row) and `pattern_use.created_at` (orders uses for the mastery rule); a `session_focus(session_id,
  pattern_key)` table holding the focus patterns given to the session at its start, which the review reads, so a
  ranking change between start and review never changes which correct uses count.
- **Opening line.** Starting a session asks the live model for the partner's first line, stored as partner turn 0,
  so the learner never faces an empty page.
- **Help commands (FR1.4, text parts).** Buttons on the conversation page, not parsed from the learner's text:
  *explain the last reply in English* (one live-model call) and *say it more simply* (a simpler German rephrase;
  "slower" speech is Phase 2). The reply is already shown as text. Help answers are shown inline and are not turns:
  they are not conversation and are never reviewed.
- **Security of the local server (NFR1).** Binds to `127.0.0.1`. Because any web page the learner visits can send
  requests to localhost, the app rejects requests whose `Host` is not `127.0.0.1`/`localhost` with the configured
  port (DNS rebinding) and state-changing requests whose `Origin` is present and not the app's own, including
  `Origin: null` (CSRF). Templates
  autoescape.
- **HTMX** is vendored as one static file (`static/htmx.min.js`, Zero-Clause BSD) from the official release, with
  its version and SHA-256 recorded in `static/README.md`. No Node, no CDN at runtime (NFR2).
- **Pattern identity (SPEC.md §4).** The review prompt receives the existing patterns per category and must pick a
  `pattern_key` or propose a new one with a description. A proposed key is slugified, then compared with the
  category's existing keys (key against key) and, separately, the proposed description against existing
  descriptions. Two strings match only when they have the same words in any order (keys split on `-`, descriptions on
  non-letters, NFC-normalised and case-folded) and each word is equal: exact word multiset, no typo tolerance,
  because one-letter case endings and negating prefixes are opposite rules (`einen`/`einem`, `dieser`/`diesen`,
  separable/inseparable, regular/irregular, definite/indefinite, formal/informal). A match on either
  reuses the existing key. A `difflib` ratio of 0.85 was tried first and rejected: opposite rules scored above it
  (`perfekt-sein-movement` and `perfekt-haben-movement` 0.88, `two-way-preposition-dative` and `-accusative` 0.89,
  "the preposition mit always takes the dative." and the same with von 0.93), so mistakes would have merged into the
  wrong pattern. The check covers every stored pattern of the category, zero-count ones included, and the keys proposed
  earlier in the same review. A key that is empty after slugifying makes the suggestion invalid: it is dropped and
  logged (the corrections evaluation reports how many). A key that names a stored pattern of another category keeps
  that pattern's category and is logged, so the mistake is not lost. Pattern rows are created when a mistake is proposed, with zero counts; only accepting a mistake changes
  counts. The prompt lists only patterns with at least one accepted mistake.
- **Accept and reject (FR3.2).** The learner can change a decision; the store applies the count change (and its
  `pattern_use` row) in one transaction, so counts always equal the accepted mistakes.
- **Correct uses and mastery (FR4.2).** The review reports correct uses of the session's focus patterns; each adds a
  `pattern_use` row (`correct = 1`) and `times_right += 1` when the review completes. A pattern is mastered when its
  correct uses since its last incorrect use reach `mastery_threshold` (config, default 3); a later accepted mistake
  clears `mastered_at`. **`store` owns `mastered_at`:** every transaction that changes a pattern's uses
  (`record_review`, `set_mistake_status` in either direction) recomputes it inside the same transaction, taking the
  threshold as a parameter, so counts and mastery never disagree. `memory` only reads.
- **Focus selection (FR4.1).** `focus_count` (default 3) unmastered patterns with at least one accepted mistake,
  ranked by `times_wrong × 0.5^(days since last_seen_at / recency_half_life_days)` (default 14 days), ties by most
  recent.
- **Ending, last edits, then review (FR2).** `POST /sessions/{id}/end` sets `ended` and shows the transcript page,
  where the learner can correct any learner turn before pressing *Start review*. Edits (`PATCH /turns/{id}`) are
  allowed while the session is `active`, `ended` or `review_failed`, and refused with 409 while `reviewing` or
  `reviewed`, so a mistake's `original_span` always matches the text that was reviewed.
- **Review run.** `POST /sessions/{id}/review` starts a background thread; status `reviewing` → `reviewed` or
  `review_failed` (with the reason and a retry button). `store.record_review` stores the results and sets `reviewed` in one
  transaction, and a retry replaces the earlier attempt's proposed mistakes and correct uses, so a crash never
  leaves duplicates. Decisions on mistakes are allowed only once the session is `reviewed`. The review page polls with HTMX until done. One review at a
  time; the store's status guard refuses a second start. While a review runs, starting a new session is refused
  with a message (NFR4: the live model would load beside the review model), and a review cannot start while another
  session is `active` (the learner ends it first); after the review, the review model is
  unloaded if it differs from the live model. On app start, any session left `reviewing` (server stopped mid-review)
  moves to `review_failed` with the reason "interrupted", so it can be retried.
- **Review per turn, with context.** Each learner turn's `text_final` is reviewed with the partner turn before it as
  context, through the same code path that `eval-corrections` measures, so the NFR6 number is the shipped prompt's.
- **Branches.** Phase branch `phase-1`. Checkpoints: `feat/phase-1-foundations`, `feat/phase-1-text-tutor`,
  `feat/phase-1-review-memory`.

### Checkpoint 1: Foundations

Branch `feat/phase-1-foundations`. One PR into `phase-1`.

| Task | What | Requirements | Check |
|---|---|---|---|
| 1 | **`config`.** `src/fehlerheft/config.py`: a `Settings` model (`pydantic-settings`) with `ollama_url`, `live_model`, `review_model`, `think`, `review_threshold` (0.7), `focus_count` (3), `mastery_threshold` (3), `recency_half_life_days` (14), `host` (`127.0.0.1`, fixed: a different value is rejected, NFR1), `port` (8765), `database_path`, `language` (`de`), and the config and data folder paths. `load_settings(config_dir=…)` with an injectable folder for tests (environment overrides are tested with `monkeypatch.setenv`). Point the defaults of `doctor`, `eval-live` and `eval-corrections` options at `Settings`. Add `fehlerheft config` (prints the effective settings and file paths) and `fehlerheft config --init [--languages]` (writes a commented `config.toml`; with `--languages` also copies `categories.toml` and `scenarios.toml`; never overwrites an existing file). Add `pydantic-settings` with `uv add` after checking licence and Windows support. | FR7, FR7.1, FR3.1, NFR1, NFR2 | Tests: defaults, file values, environment override, bad values rejected, a non-localhost host rejected, `--init` writes once and never overwrites |
| 2 | **`store`.** `src/fehlerheft/store.py`: schema from SPEC.md §4 plus the Decisions' schema additions as migration 1 (`learner_profile` row 1 created with defaults: level A2, recasts on, keep_audio off, playback 1.0), `schema_version`, and the public functions the later tasks need: profile get/update; `start_session`, `get_session`, `list_sessions`, `set_session_status` (with an expected-current-status guard and an optional error reason), `end_session`, `fail_interrupted_reviews`, `active_review` (is any session `reviewing`), `active_session`, `set_session_focus` and `session_focus`; `add_turn`, `list_turns`, `edit_turn_text` (learner turns only; updates `text_final` only; refused unless the session is `active`, `ended` or `review_failed`); `record_review` (proposed mistakes, new patterns and correct uses in one transaction); `list_mistakes`, `set_mistake_status` (applies count and `pattern_use` changes, transaction); `list_patterns`, `get_pattern`, `pattern_history`, `category_counts` (accepted mistakes per category, FR4). Mastery is recomputed inside every count-changing transaction (Decisions). Every connection is closed. Typed return values (dataclasses), no SQL outside this module. | FR2, FR4, FR4.2, NFR8 | Tests on `tmp_path` databases: migration from empty and idempotent re-open, every function's normal and error path, status guard, edit of a partner turn rejected, edit refused while `reviewing`/`reviewed`, accept → reject → accept keeps counts, `pattern_use` rows and `mastered_at` consistent, mastery reached at the threshold and cleared by a later accepted mistake, category counts, interrupted reviews failed, foreign keys enforced |
| 3 | **Language data** (implementer override `opus`/`medium`: language quality). `languages/de/scenarios.toml`: free chat plus at least 8 everyday A1–B1 scenarios (key, English title, German setting line for the partner, the partner's role, suggested levels). Extend the loader: `load_scenarios()`, and both loaders take the user override folder (Decisions). Tests for parsing, validation errors and override precedence. | FR1.3, FR3.1, FR7.3 | Tests; the wheel contains `scenarios.toml` |
| 4 | **Carry-overs from Phase 0.** `OllamaChatModel.close()` and context-manager support, used by every command that creates one; pin `hatchling` to the same version range in `[build-system]` and the dev group; `docs/development/rfcs/README.md` stale `AGENTS.md#template-mode` link fixed or removed. | FR7 | Tests for `close()`; `make build` |
| 5 | **Docs.** `docs/how-to-use.md` and README Usage: `fehlerheft config`, the config file, environment variables and editing categories/scenarios. `AGENTS.md` module list: move `config`, `store`, `languages` to "exist now". | — | Docs only: `make docs-test` |

### Checkpoint 2: Text tutor

Branch `feat/phase-1-text-tutor`. One PR into `phase-1`.

| Task | What | Requirements | Check |
|---|---|---|---|
| 1 | **Partner prompt and `tutor`** (implementer override `opus`/`medium` for the prompt). `prompts/partner.md` per SPEC.md §6: German at the level (A1/A2: short sentences, high-frequency words, present tense and Perfekt; B1: wider), one question per turn, recasts only when enabled and never as explicit correction, English only when asked, scenario role and setting, focus patterns woven in without naming them. `src/fehlerheft/tutor.py`: `build_system_prompt(level, scenario, recasts, focus_patterns)`, `opening_line(...)`, `reply(chat_model, settings, session, turns)` (sends the system prompt plus the turn history; stores nothing), `help_reply(kind, last_partner_turn, level)` for *explain in English* and *say it more simply*. LLM time measured and returned for `turn.llm_ms`. | FR1.2, FR1.3, FR1.4 (text), FR3.3, FR4.1 | Tests with `FakeChatModel`: prompt content per level, scenario and recast setting; focus patterns included and never named as corrections; help kinds; history order; timing |
| 2 | **Web app foundation.** `src/fehlerheft/web/`: `create_app(settings, store, chat_model, …)` (everything injected, so tests build the app with fakes), Jinja2 templates with autoescape, a base layout, static files, vendored HTMX (Decisions), the Host and Origin checks, and error pages. `fehlerheft serve`: loads settings, opens the store, starts Uvicorn on `127.0.0.1:<port>`, opens the browser unless `--no-browser`. Add `fastapi`, `uvicorn`, `jinja2` and `python-multipart` with `uv add` after licence, Windows and Python 3.15 checks. | FR9, NFR1, NFR2, NFR7 | `TestClient` tests: start page renders, foreign Host rejected, foreign and `null` Origin on POST rejected, static HTMX served, templates and static files in the wheel (`make build`); `serve` tested with the server start and browser opening injected |
| 3 | **Sessions and typed turns end to end.** Routes: `GET /` (level, scenario, recast toggle, saved to the learner profile; sessions left `ended` or `review_failed` are listed with a link to their transcript and review), `POST /sessions` (starts a session, stores the opening line), `GET /sessions/{id}` (conversation with every learner turn's text editable), `POST /sessions/{id}/turns` (typed turn: store the learner turn with `input_mode = 'typed'`, `text_heard = text_final =` the text, get and store the partner reply with `llm_ms`; returns the HTMX fragment), `PATCH /turns/{id}` (edit `text_final`; never triggers a reply), `POST /sessions/{id}/help/{kind}`, `POST /sessions/{id}/end` (sets `ended` and shows the transcript for last edits; the review is wired in Checkpoint 3). Empty or over-long turns rejected with a message. A model error shows a readable message and keeps the learner's turn. | FR1.2, FR1.3, FR1.4 (text), FR2, FR2.1, FR3.3, FR9 | `TestClient` tests with `FakeChatModel` and a `tmp_path` store for each route's normal and error path, including edit-never-replies and model-down |
| 4 | **Docs.** how-to-use and README Usage: `fehlerheft serve`, a typed session walkthrough, help buttons, editing a turn. `AGENTS.md`: `tutor`, `web` exist now. `CONTEXT.md`: add any new term. | — | Docs only: `make docs-test` |

### Checkpoint 3: Review and memory

Branch `feat/phase-1-review-memory`. One PR into `phase-1`.

| Task | What | Requirements | Check |
|---|---|---|---|
| 1 | **Session review** (implementer override `opus`/`medium` for the prompt). Extend `review.py`: the reply schema gains `pattern_key` (existing or new, with `pattern_description` and `example_correct` for a new one) and `correct_uses` (focus pattern keys the learner used correctly). Near-duplicate new keys within one review are merged. `review_turn(chat_model, turn_text, previous_partner_text, level, categories, patterns_by_category, focus_patterns, threshold)`. Pattern identity per Decisions (slugify, near-duplicate reuse). `review_session(...)` runs every learner turn and returns everything `store.record_review` needs; one failed turn is retried once, then fails the review with a readable reason. Update `prompts/review.md`, using the Phase 0 carry-overs (pa-05 duplicated word, vo-01 misreading, tw-07 tense change) as prompt cases. | FR3, FR3.1, FR4, FR4.2, NFR5, NFR6 | Tests with `FakeChatModel`: existing key reused, near-duplicate merged, new key created, invalid key dropped, correct uses only for supplied focus patterns, context sent, retry then failure |
| 2 | **`memory`.** `src/fehlerheft/memory.py`: `top_focus_patterns(store, settings, now)` per Decisions; read-only logic over `store`, `now` injected (mastery itself is kept by `store`, Checkpoint 1 Task 2). | FR4, FR4.1 | Tests: ranking with recency weighting and ties, mastered and zero-count patterns excluded, fewer patterns than `focus_count` |
| 3 | **Review flow in the web app** (Decisions: ending, last edits, review run). `POST /sessions/{id}/review` unloads the live model if the review model differs, sets `reviewing` and starts the background review; afterwards the review model is unloaded if it differs; new sessions are refused while a review runs; interrupted reviews are failed on app start; `GET /sessions/{id}/review` shows progress, then each proposed mistake (original, corrected sentence, category name, explanation) with accept and reject; `PATCH /mistakes/{id}`; a retry for `review_failed`; `GET /patterns` (accepted mistakes per category, FR4, then each pattern: category, times wrong, times right, mastered). `POST /sessions` now stores `top_focus_patterns` as the session's focus and passes them to the tutor; the review reads the stored focus. The session's review time is stored (start and end) for NFR5 evidence. | FR3, FR3.2, FR4, FR4.1, FR4.2, FR7.1, NFR4, NFR5 | `TestClient` tests with fakes and an injected runner that runs the review synchronously: full typed session → end → last edit → review → accept/reject → counts → next session's prompt contains the focus pattern; edit refused during and after review; review failure and retry; a second review start refused; new session refused during a review; review refused while another session is active; correct uses follow the stored focus even when the ranking changes before the review; interrupted review failed on start; category totals shown |
| 4 | **`eval-corrections` on the shipped prompt.** Make `eval-corrections` call `review_turn` (no context, no patterns) so it measures the Phase 1 prompt; add the case-insensitive fallback for locating a span in `_occurrences` (comparisons stay case-sensitive). Then the orchestrator runs `uv run fehlerheft eval-corrections --model gemma4:12b --out .temp/phase-1-corrections.md` against the local Ollama (if it is unreachable, this step becomes NEEDS YOU) and records precision, recall, false positives and time in `todo.md`. The NFR6 figure is the judged precision, as in Phase 0: the matched precision is a lower bound, and the orchestrator judges each unmatched suggestion (the owner may confirm in the report). It measures single sentences without context or patterns, not the full session path; the owner's sessions (Task 6) cover that. If judged precision is below 90% the gap is reported in the phase PR (SPEC.md §8). | NFR5, NFR6 | Tests for the eval changes; the run's numbers in `todo.md` |
| 5 | **Docs.** how-to-use and README Usage: ending a session, the review page, accepting and rejecting, the patterns page, how focus and mastery work. `AGENTS.md`: `review`, `memory` updated. | — | Docs only: `make docs-test` |
| 6 | **NEEDS YOU: two real typed sessions.** Steps in `todo.md`. Owner runs `fehlerheft serve`, holds two typed sessions of about 10 turns at their level, reviews each, and reports the review time, any wrong correction, whether replies fit the level and the scenario role was kept, whether recasts appear when on and stop when off, and whether the second session steered towards the first session's patterns. | FR1.2, FR1.3, FR3, FR3.3, FR4.1, NFR5 | Owner reports |

### Order and dependencies

- Checkpoint 1: Tasks 1 and 2 first (independent modules, may run in parallel); Task 3 after Task 1 (override
  folder); Task 4 independent; Task 5 last.
- Checkpoint 2: Task 1 and Task 2 independent; Task 3 needs both and Checkpoint 1; Task 4 last.
- Checkpoint 3: Task 1 and Task 2 independent; Task 3 needs both; Task 4 needs Task 1; Task 5 last. Task 6 stops the
  unattended run, after the Checkpoint 3 PR is merged.
- Then the acceptance-verifier, the PR from `phase-1` to `main` (it fails the advisory branch-naming check, as in
  Phase 0), and stop.

## Phase 2: Voice

Goal (SPEC.md §8): the learner holds the Phase 1 conversation by voice. They hold push-to-talk, see and correct what
was heard, replay their turn, and hear the partner's reply at the speed they choose, with spoken help. Each turn's
stage times are stored and summarised. The live and review models never share VRAM, and `fehlerheft serve` starts
everything. Exit = MVP: the acceptance-verifier passes all MVP requirements (SPEC.md §1). **NEEDS YOU**: one 15-minute
voice session confirming latency, voice quality and review time, then review the phase PR. Archiving the spec comes
later and needs the owner's approval.

What exists to build on (checked on `phase-2` at planning time):

- **Schema.** `turn.input_mode`, `audio_path`, `stt_ms`, `llm_ms` and `tts_ms`, plus `learner_profile.keep_audio`
  and `playback_speed`, are all in migration 1. `Store.add_turn` already takes them, and `update_profile` already
  validates `playback_speed > 0`.
- **Transcriber.** `models.stt` has the `Transcriber` Protocol, `FasterWhisperTranscriber` (lazy model,
  `unload()`, cuBLAS DLL registration on Windows) and `FakeTranscriber` in `tests/fakes.py`.
- **Phase 0 measurements.** STT is 131 ms warm and 2.3 s cold. STT plus `gemma4:12b` has a median of 316 ms and uses
  12.8 / 15.9 GB of GPU memory per `nvidia-smi` (`phase-0-spike-results.md`). **No TTS has been measured:**
  `eval-live` times only STT and the LLM, and `doctor` only checks that something answers at `127.0.0.1:5000`. So
  the NFR3 budget left for TTS, upload and the start of playback is about 2.7 s.
- **Model unloading.** `web.reviews` unloads the live model when a review starts and the review model when it
  finishes, but only when the two differ. Every request passes through the guard middleware in `web.app`, which
  checks Host on all requests and Origin on state-changing ones.
- **Help.** Phase 1 has two help commands, `explain` and `simpler` (`tutor.HELP_KINDS`), shown as buttons that
  answer in text. Live calls pass no `keep_alive` (`tutor._ask`), so Ollama's 5-minute default applies.

### Decisions for this phase

- **Audio capture: `MediaRecorder`, not WAV** (SPEC.md §3). `static/ptt.js` (our own small script, no new vendored
  JS) records with `MediaRecorder`. It picks the first type `MediaRecorder.isTypeSupported` accepts from
  `audio/webm;codecs=opus` (Chrome, Edge), `audio/ogg;codecs=opus` (Firefox) and `audio/mp4` (Safari), and uploads
  one file per turn.
  - **Why not WAV:** a WAV encoder in JavaScript needs an AudioWorklet and sends uploads about 10× larger. The
    faster-whisper decoder (PyAV, already installed) reads all three containers. Phase 0 proved `.m4a` and `.wav`
    on the owner's machine. WebM and Ogg are **[Inf]** for now. The `gpu`-marked decode test in Checkpoint 1
    Task 2 only shows that the decoder reads PyAV-encoded files of those types. Files from a real browser's
    `MediaRecorder` may differ, for example WebM without a duration. The **[Test]** evidence is therefore the owner's
    session (Checkpoint 3 Task 5): with keep-audio on, the kept browser recordings are decoded again with
    faster-whisper and their container type is noted.
  - **Upload:** `multipart/form-data`, field `audio`, sent to the existing `POST /sessions/{id}/turns` (SPEC.md §5.3:
    "typed or audio"). A request with both `text` and `audio` gets 422.
  - **Recording limits:** recording stops by itself at `max_recording_seconds` (default 60). A press shorter than
    0.3 s is dropped in the browser and never uploaded.
  - **Microphone access:** `getUserMedia` needs a secure context. `http://127.0.0.1` and `http://localhost` count as
    secure ("potentially trustworthy" origins in the W3C Secure Contexts spec), so the microphone works without TLS.
    `serve` always opens `127.0.0.1`, because the browser remembers microphone permission per origin. If the context
    is not secure, or permission is denied, the page says why and the typed path still works (FR2.1).
- **Push-to-talk (FR1.1).**
  - A "Hold to talk" button records while pressed (pointer down to pointer up, pointer capture) and has
    `aria-pressed`. Holding Space does the same when focus is not in a text field. Nothing ever records without a
    press.
  - While an upload is in flight the button is disabled, so a second turn cannot overlap.
  - The upload is sent by `fetch` with `HX-Request: true`. The response is the `#conversation` fragment, which the
    script swaps in and passes to `htmx.process`.
- **Where audio files live (FR2.2, PRD QU-2; SPEC.md §2.4, §5.1 and §5.2 as updated by the owner).** Audio stays
  until the review starts, so the learner can replay turns while making last edits on the transcript page. Then it is
  deleted unless `keep_audio` is on. The `audio` module uses:
  - **Working folder:** `<user cache dir>/audio/session-<id>/`, from
    `platformdirs.user_cache_dir("fehlerheft", appauthor=False)`, as `config` already does for the data and config
    folders. On Windows that is `C:\Users\<you>\AppData\Local\fehlerheft\Cache\audio\`. It stays the same across
    restarts, so orphans can be found.
  - **Kept folder:** `<data dir>/audio/session-<id>/`, used when `keep_audio` is on. On Windows that is
    `C:\Users\<you>\AppData\Local\fehlerheft\audio\`.
  - **Replay:** recordings (and partner audio) can be replayed while the session is `active` or `ended`.
  - **Review start:** `start_review` (`web.reviews`) calls `audio.finish_session(session_id, keep)` once the session
    has moved to `reviewing`. This happens before the review runs, and on a retry from `review_failed` there is
    nothing left to delete. With `keep_audio` off it deletes the working folder. With it on, it moves the learner
    recordings to the kept folder and deletes the rest, because partner audio can be made again. `end_session`
    deletes nothing.
  - **Database:** a new `Store.clear_audio_paths(session_id, keep_learner)` sets the deleted turns' `audio_path` to
    NULL, so the database never points at a missing file.
  - **Orphans:** `create_app` calls `audio.clean_orphans(store, keep)`. It runs `finish_session` on every working
    folder whose session is neither `active` nor `ended`: that is, sessions in review or reviewed (the server
    stopped between the review starting and the cleanup), and folders of unknown sessions. Active and ended sessions
    keep their audio across a restart, because the learner can still continue or edit them.
  - **Keep-audio toggle:** a checkbox on the start page, "Keep my recordings after the review starts", saved to the
    profile like the recast setting. The value used is the one in force when the review starts.
- **Audio file names and path safety.**
  - **Names come from the server, never the client.** Recordings are `rec-<16 hex>.<ext>`
    (`secrets.token_hex(8)`), with `<ext>` from the sniffed type. Partner audio is `reply-<turn id>.wav`, and its
    help variants are `reply-<turn id>-slow.wav` and `reply-<turn id>-simpler.wav`.
  - **What is stored:** `turn.audio_path` holds the bare file name, and `audio.path_for(session, name)` resolves it.
    It accepts only names matching `^(rec-[0-9a-f]{16}|reply-\d+(-slow|-simpler)?)\.(webm|ogg|mp4|wav)$`, checks
    that the resolved path is inside that session's folder (`Path.resolve().is_relative_to`), and otherwise raises
    `AudioError`, which the route turns into 404.
  - **Serving:** `GET /turns/{id}/audio` (SPEC.md §5.3) serves the turn's own files only, with an explicit media
    type (from the extension) and `X-Content-Type-Options: nosniff`. The variant is a fixed query value (`slow` or
    `simpler`), never a path.
- **Upload validation (security).**
  - **Origin and Host:** the guard middleware already covers the upload route. New tests confirm that a foreign
    `Origin`, `Origin: null` and a foreign `Host` are refused on it.
  - **Size, checked before the body is read:** a new check in the guard middleware applies to **every** request with
    a `multipart/form-data` body, whatever its route. Any route with a form parameter makes FastAPI parse the
    multipart body. It refuses a `Content-Length` over `audio.MAX_UPLOAD_BYTES` with 413, and a missing
    `Content-Length` with 411. The limit is 8 MiB: about 4 minutes at 256 kbit/s, far above the 60 s cap. Browsers
    always send a length for `FormData`. The check must happen before parsing because Starlette spools the whole
    multipart body to disk before the route runs. `audio.save_upload` also stops reading at the limit, as a second
    line of defence.
  - **Type:** sniffed from magic bytes. WebM/Matroska starts with `1A 45 DF A3`, Ogg with `OggS`, MP4 has `ftyp` at
    offset 4 and WAV is `RIFF....WAVE`. Anything else gets 415. The client's content type and file name are ignored.
  - **Failed transcription:** a recording whose transcription fails, or comes back empty, is deleted and no turn is
    stored. The learner sees "Nothing was heard, try again or type your turn".
- **The voice turn (SPEC.md §5.2, FR1, FR2).**
  1. Save and validate the upload.
  2. Run `Transcriber.transcribe`, which gives `stt_ms`.
  3. Store the learner turn with `input_mode='voice'`, `text_heard = text_final =` the transcript, `stt_ms` and
     `audio_path`.
  4. Get the partner's reply from `tutor.reply` (unchanged; it already sends `text_heard`), which gives `llm_ms`.
  5. Synthesize the reply (Checkpoint 2), which gives `tts_ms` and the partner turn's `audio_path`.
  6. Return the fragment.

  The partner replies to the heard text and never waits for an edit (SPEC.md §2.5). The heard text is shown and
  editable at once, through the existing `PATCH /turns/{id}`. Once edited, the turn also shows "Heard: …" so the
  learner sees both versions (FR2). Typed turns stay as in Phase 1, and their replies are spoken too (FR1).
  `FasterWhisperTranscriber.transcribe` takes a `threading.Lock`, because Starlette runs routes in a thread pool and
  one CTranslate2 model should not be entered twice.
- **`Synthesizer` seam (ADR-002, ADR-003).**
  - **Protocol:** `Synthesizer.synthesize(text, *, length_scale=1.0) -> Synthesis(audio: bytes, elapsed_ms: float)`,
    always WAV.
  - **Adapter:** `HttpSynthesizer` (in `models/tts.py`, over `httpx`) sends `POST {tts_url}/synthesize` with JSON
    `{"text", "voice", "length_scale"}`.
  - **Piper's API, [Doc] per its docs fetched 2026-12-20** (`OHF-Voice/piper1-gpl`, `docs/API_HTTP.md`):
    `POST /synthesize` returns WAV and `GET /health` returns `{"status": "healthy"}`. The module is
    `piper_tts.http_server`, the default port is 5000 and the package is `piper-tts` 1.9.2, GPL-3.0-or-later, with
    Windows wheels. The docs do not say which way `length_scale` works ("speaking speed; defaults to 1"), so
    "larger = slower" is **[Inf]**. The `tts` test checks it by comparing WAV lengths, and the module docstring
    records the evidence, as `models/chat.py` does for Ollama.
  - **Errors:** connection, timeout, non-200 and a body that is not `RIFF…WAVE` all raise `ModelError` with a
    readable message, the same error type the other seams use.
  - **Text sent:** the text is cleaned of Markdown emphasis characters (`*`, `_`, `#`) before it is sent, because
    gemma sometimes adds them.
  - **Fake:** `FakeSynthesizer` in `tests/fakes.py` returns a minimal valid WAV and records `(text, length_scale)`.
  - **No new Python dependency:** `httpx` is already used.
- **Piper runs as a separate process on the CPU (ADR-003, NFR4).**
  - **Not imported:** Fehlerheft never imports `piper_tts`.
  - **Installed (owner, 2026-12-20):** `uv tool install "piper-tts[http]"` gave piper-tts 1.9.2. The voice
    `de_DE-thorsten-high` (CC0, PRD constraints; 114 MB) is in `C:\Users\rich_\AppData\Local\fehlerheft\voices`, which
    is the default `voice_dir` (`<data dir>/voices`). So the `tts` tests can run on this machine from Checkpoint 2 on.
  - **No GPU:** Piper runs without `--cuda`, so it uses no VRAM and NFR4 involves only Whisper and the live model.
  - **If NFR3 fails because of TTS:** the first remedy is the config value `tts_voice = "de_DE-thorsten-medium"`,
    which is smaller and faster.
- **Playback speed (FR1.5).**
  - **How it works:** the browser applies it with `HTMLMediaElement.playbackRate` and `preservesPitch` (on by
    default), so a change takes effect at once on every reply, including replays, without asking Piper again.
  - **Range:** a slider from 0.5 to 1.5 in steps of 0.1 on the conversation page. It posts to `POST
    /profile/playback-speed`, which validates the range (422 outside it) and saves `learner_profile.playback_speed`.
  - **Why not Piper's `length_scale`:** that would re-synthesize every reply and add latency each time a speed is
    set.
- **Spoken help (FR1.4).** Phase 1's buttons stay, in this order: Repeat more slowly, Say it more simply, Explain in
  English.
  - **"Repeat more slowly"** is a new help kind, `slower`. It synthesizes the last partner turn again with
    `length_scale = 1.5`, caches the result as `reply-<turn id>-slow.wav` and plays it. It is not a turn and calls
    no language model. Piper's slower speech sounds more natural than a browser time-stretch below 0.75×.
  - **"Say it more simply"** answers in German, so the answer is spoken as well as shown
    (`reply-<turn id>-simpler.wav`).
  - **"Explain in English"** is text only, because the Thorsten voice is German.
  - **"Show the reply as text":** partner text is shown by default, as in Phase 1. A "Hide partner text" toggle
    (stored in the browser's `localStorage`) hides it for listening practice, and each reply then has a "Show text"
    button. This needs no schema change.
  - **Autoplay:** browsers allow it after the learner has interacted with the page, which the push-to-talk press is.
    If `audio.play()` is still refused (for example the opening line on a fresh page load), a Play button appears.
  - **If TTS fails:** the reply is stored and shown as text, with "The voice is not available: …". The conversation
    never stops because TTS is down.
- **Latency instrumentation (NFR3).**
  - **Server stages:** each stage's time is stored on its turn: `stt_ms` on the learner turn, `llm_ms` and `tts_ms`
    on the partner turn. One INFO log line per turn gives all three.
  - **End to end:** NFR3 is measured from releasing push-to-talk to the start of the spoken reply, which only the
    browser can see. `ptt.js` measures it from the release (`pointerup` or `keyup`, `performance.now()`) to the
    reply's `<audio>` `playing` event. It sends the result to `POST /turns/{id}/timing` (form field `reply_ms`, an
    integer from 1 to 120000, partner turns that answered a voice turn, set once).
  - **New column:** migration 2 adds `turn.reply_ms INTEGER` (nullable), as SPEC.md §4 now lists it.
  - **Timing summary (SPEC.md §8):** a collapsible "Timing" section on `/sessions/{id}`, during and after the
    session. It shows the number of voice turns and the median and maximum of STT, LLM and TTS. It shows the median
    and maximum of end to end against the 3 s target (NFR3), and the time not covered by the stages (upload, decode,
    playback start). Once reviewed, it also shows the review duration against 2 minutes (NFR5). The numbers come from
    a small pure function, `web.media.timing_summary(turns, session)`, using `statistics.median`.
- **VRAM handover (NFR4, FR7.1).** The `services` module takes over model loading and unloading from `web.reviews`.
  - **Live phase:** at session start a background thread warms up Whisper (`Transcriber.load()`) and the live
    model (`ChatModel.load(model, keep_alive)`, an empty `/api/chat` with `keep_alive`). This keeps the 2.3 s cold
    STT and the LLM load out of the first turn. Live calls pass `keep_alive = live_keep_alive` (default `"30m"`, new
    setting), so a long pause, such as one spent editing, does not unload the model at Ollama's 5-minute default and
    make the next turn cold. Measured together they use 12.8 GB, under 16 GB.
  - **Warm-up race:** a learner can end a session and start the review while the warm-up thread is still loading.
    A late load would then put the live model back beside the review model. Two guards prevent this:
    - `services` keeps the warm-up thread and a cancel `threading.Event`. `before_review` sets the event, then joins
      the thread (timeout 60 s; on timeout it logs a warning and unloads anyway) before it unloads anything.
      `before_review` runs at the start of the background review job (`web.reviews._run_review`), not in the
      `start_review` request, so the request answers at once and the review page shows "reviewing" while it waits.
    - The warm-up checks the event, and that the session is still `active`, before each load. It also checks
      afterwards: if the session stopped being active during a load, it unloads what it just loaded.
  - **Review start, when the review model differs:** unload the live model (as now) **and Whisper**
    (`Transcriber.unload()`), so the review model, for example the `gemma4:26b` upgrade path in ADR-005, gets all
    16 GB. When the models are the same (the default), nothing is unloaded: one model plus Whisper already fits.
  - **After the review:** the review model is unloaded if it differs (as now). Whisper loads again at the next
    session's warm-up.
  - **Stop:** `serve` unloads the live model when it exits.
  - **Protocol changes:** `Transcriber` gains `load()` and `unload()` (the adapter already has `unload`), and
    `ChatModel` gains `load(model, keep_alive)`. The fakes record both.
  - **Evidence:** `services.loaded_models(client, ollama_url)` reads `GET /api/ps` (reusing the parsing in
    `eval_live`). A `gpu`- and `ollama`-marked test checks that after warm-up `nvidia-smi` shows at most 16 GB in use,
    and that `/api/ps` reports `size_vram == size` for the live model. The second check matters because when Ollama
    offloads part of a model to the CPU, `nvidia-smi` stays under 16 GB even though the model does not fit, as with
    gemma4:26b in Phase 0. With a different review model configured, it also checks that after `before_review` the
    live model is no longer in `/api/ps`.
- **How `fehlerheft serve` starts everything (SPEC.md §5.4).** In order:
  1. Load settings and open the store.
  2. Check Ollama with `GET /api/tags`. If it is not answering, print the fix and carry on: Ollama runs as its own
     app or service on Windows, and SPEC.md §5.4 asks `serve` to start only TTS and the web app.
  3. `services.start_tts(settings)`:
     1. **Clear a stale server of ours.** If `<cache dir>/tts.pid` exists, a previous `serve` did not stop cleanly,
        for example because it was hard-killed. The file is JSON. It lists each process of the tree with its PID and
        creation time (Windows `GetProcessTimes` via `ctypes`; Linux `/proc/<pid>/stat` start time):
        - on Windows, the launcher and the interpreter serving the port;
        - on Linux, the interpreter, plus its process group ID.

        The stale-server stop is defined under "Stopping the whole Piper process tree" below. A PID that now belongs
        to another process has a different creation time, so it never matches and is never touched. Then delete the
        file.
     2. **Reuse an external server.** If `GET {tts_url}/health` answers, use that server and never stop it.
     3. **Otherwise start one.** Start the command: `tts_command` from config if set, else
        `<uv tool dir>/piper-tts/{Scripts/python.exe|bin/python} -m piper_tts.http_server -m <tts_voice> --data-dir
        <voice_dir> --host 127.0.0.1 --port <tts port>`. The tool folder comes from `uv tool dir`. The layout is
        confirmed on the owner's machine (piper-tts 1.9.2 installed with `uv tool`), and the `tts` test checks it.
        Always pass `--host 127.0.0.1` (NFR1): Piper's default host is not documented. Run it with
        `subprocess.Popen`: an argument list, no shell, and the executable as an absolute path (the
        `eval_live.probe_nvidia_smi` pattern, so `ruff` S603/S607 pass without `noqa`). Output goes to
        `<data dir>/logs/tts.log`. Windows needs a suspended start, described below.
     4. **Wait for it.** Poll `/health` until `tts_start_timeout_s` (default 30). Then write the pid file (step 1's
        format). On Windows, the serving interpreter is found as the launcher's child, via a `CreateToolhelp32Snapshot`
        process list whose parent PID is the launcher. If the launcher has no child, it is the interpreter itself.
     5. **If Piper is missing or does not start,** print the reason and the `doctor` fix, and run without voice:
        replies are text only, with a banner.
  4. Build the app with `FasterWhisperTranscriber` (from the `whisper_*` settings) and `HttpSynthesizer`.
  5. Run Uvicorn and open the browser.
  6. On exit (a normal stop, Ctrl+C, or an error): `try/finally` stops a TTS server that `serve` started and deletes
     the pid file, then unloads the live model.

  `--no-tts` skips step 3. Process start, `uv tool dir`, the pid file, the process probes and health polling are
  injected, so tests need no Piper.
- **Stopping the whole Piper process tree.** On Windows, a `uv tool` `Scripts\python.exe` is a launcher that starts
  the real interpreter as a child. `Popen.terminate()` ends only the launcher and can leave the server running on port
  5000. So:
  - **Windows: put the launcher in a kill-on-close Job object before it can start its child.** Assigning the job
    after a normal `Popen` is too late, because the launcher may already have started the interpreter outside the
    job. So `start_tts`:
    1. creates the job: `CreateJobObjectW`, plus `SetInformationJobObject` with
       `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`;
    2. starts the launcher with `Popen(..., creationflags=CREATE_SUSPENDED | CREATE_NEW_PROCESS_GROUP)`;
    3. calls `AssignProcessToJobObject(job, process handle)`;
    4. resumes it with `NtResumeProcess(process handle)` from `ntdll`. `subprocess` closes the main thread handle,
       so `ResumeThread` is not available.

    The child inherits the job. All calls are via `ctypes`, which is standard library; the platform code is guarded
    by `sys.platform == "win32"` as constraints.md requires. If a call fails, the process is killed and
    `ServiceError` is raised. If `NtResumeProcess` proves unusable, the alternative is to call `CreateProcessW`
    directly via `ctypes` (suspended, assign, `ResumeThread` on its thread handle). `stop()` closes the job handle,
    which kills the whole tree. If `serve` is hard-killed, Windows closes the handle and the tree dies too.
  - **A stale server on Windows**, from a previous `serve` whose job did not kill the tree: a new `serve` cannot
    reach the old job handle. So the stale-server step stops each process listed in the pid file that is alive with
    a matching creation time. It goes interpreter first, then the launcher, with `OpenProcess(PROCESS_TERMINATE)` and
    `TerminateProcess`, then waits up to 5 s for `/health` to stop answering. If `/health` still answers, the server
    is not ours: it is logged and reused as an external server (step 3.2).
  - **Linux:** start with `start_new_session=True` and stop with `os.killpg` on the recorded process group (SIGTERM,
    wait 5 s, SIGKILL), both for our own `stop()` and for a stale server. `bin/python` in a uv tool environment is a
    symlink, not a launcher, so the group holds the interpreter.
  - **[Inf]: the job may not be needed.** CPython's venv launcher and uv's trampoline may already put their child in
    a kill-on-close job of their own, which would make `terminate()` enough on its own. The Job object stays either
    way, because it also covers a hard-killed `serve`. The `tts` tests decide whether the launchers do this, and the
    implementer records the result in the `services` docstring and in the checkpoint's Outcomes row.
  - **Proof:** `stop()` counts only when `/health` stops answering. The `tts` tests assert this after `stop()` and
    after hard-killing a parent process. If they still show orphaning on Windows, the fallback is to start the real
    interpreter the launcher would start (the `home` interpreter named in the tool environment's `pyvenv.cfg`, with
    that environment's `site-packages`) instead of the launcher. The implementer reports which one was needed.
- **Settings added** (to `config.Settings`, `_TEMPLATE` and the docs):
  - **Checkpoint 1:** `whisper_model` (`large-v3-turbo`), `whisper_device` (`cuda`; `cpu` for Linux without a GPU,
    NFR7), `whisper_compute_type` (`float16`), `max_recording_seconds` (60, 5–300), and the `cache_dir` folder.
  - **Checkpoint 2:** `tts_url` (`http://127.0.0.1:5000`, host must be `127.0.0.1` or `localhost`, NFR1: partner
    text goes to it), `tts_voice` (`de_DE-thorsten-high`), `voice_dir` (default `<data dir>/voices`), `tts_command`
    (optional list of strings), `tts_start_timeout_s` (30).
  - **Checkpoint 3:** `live_keep_alive` (`"30m"`).

  `doctor`'s `--tts-url` and `--voice-file` options default to these settings, and `doctor.DEFAULT_TTS_URL` moves
  into `config`.
- **`doctor` in Phase 2.** TTS is now part of FR1 (Must), so these change:
  - The voice file: missing goes from warn to **fail**.
  - New: the Piper tool installed, **fail** if not.
  - The TTS server not answering stays a warning, because `serve` starts it.
  - Each fix prints the exact install or download command.
- **New dependencies: none planned.**
  - Python: `httpx` (TTS), PyAV via faster-whisper (decoding) and `python-multipart` (FastAPI's form parser, already
    present) cover it. deptry's `python-multipart` exception still applies, because our code never imports it.
  - JavaScript: `ptt.js` is our own MIT code, and HTMX stays as vendored.
  - Piper (GPL-3.0-or-later, with espeak-ng embedded) is a separate `uv tool` install, never a project dependency
    (ADR-003).
  - If a task finds it needs a dependency, the implementer checks its licence (no GPL), Windows wheels and Python
    3.15, as in Phase 1. The code-reviewer checks licences at each checkpoint (SPEC.md §10).
- **The default `make test` stays hardware-free** (SPEC.md §7).
  - **Fakes:** routes and flows use `FakeTranscriber`, `FakeChatModel` and `FakeSynthesizer`. Uploads in tests are
    small byte strings with the right magic header, so no decoding happens.
  - **Adapters:** `HttpSynthesizer` and `services` are tested with `httpx.MockTransport` and an injected
    process-start function, and `audio` with `tmp_path`.
  - **Hardware tests:** these are marked `gpu`, `ollama` or `tts` and excluded by `addopts`:
    - decoding browser formats and transcribing them (`gpu`);
    - Piper synthesis and `length_scale` direction (`tts`);
    - starting and stopping the real Piper server (`tts`);
    - the VRAM handover (`gpu` and `ollama`).
  - **Who runs them:** the orchestrator runs them after a checkpoint merges when the local machine has the service
    (as Phase 1 ran `eval-corrections` against the local Ollama). Piper and the voice are installed, so the `tts`
    tests run after Checkpoint 2 merges. Anything the machine cannot run moves into the owner's run (Checkpoint 3
    Task 5). Tests that need the owner's recording (`FEHLERHEFT_TEST_AUDIO`, for example
    `C:\Users\rich_\local\fehlerheft-eval-stt\01.m4a`) or a second model (`FEHLERHEFT_TEST_REVIEW_MODEL`) skip with a
    clear reason when the variable is unset or the file is missing. This follows the Phase 0 `gpu` test, and the
    report lists the skips.
  - **JavaScript:** there is no Node, so `ptt.js` is not unit-tested. Its contract (element ids, data attributes,
    endpoints) is checked by template tests, and its behaviour by the owner's session. The script stays small, and
    all decisions stay on the server.
  - **Python 3.15:** CI keeps working, because nothing new imports faster-whisper at module level.
- **Branches.** Phase branch `phase-2`. Checkpoints: `feat/phase-2-voice-turns`, `feat/phase-2-spoken-replies`,
  `feat/phase-2-latency-serve`. The `phase-2` to `main` PR fails the advisory branch-naming check, as in Phases 0
  and 1.

### Proposals for the owner (all four approved 2026-12-20)

Raised while writing this plan. The owner approved all four and applied them to SPEC.md and the PRD on `phase-2`
(d931ae3).

1. **Keep turn audio until the review starts, not until the session ends. Approved; this plan follows it.**
   - **Why:** PRD QU-2 keeps audio "so the learner can replay a turn while correcting its transcript", and since
     Phase 1 most correcting happens on the transcript page after "End session" (approved deviation D3).
   - **Applied:** SPEC.md §5.1 and §5.2, and PRD FR2.2 and QU-2 (d931ae3).
2. **Schema addition `turn.reply_ms`** (end-to-end NFR3 time measured in the browser, migration 2). **Approved and
   applied** in SPEC.md §4.
3. **Kept recordings live outside the one database file** (an NFR8 exception, opt-in). **Approved and applied** in
   SPEC.md §2.4.
4. **SPEC.md wording. Approved and applied:**
   - §3: Ogg and MP4 uploads are accepted alongside WebM/Opus.
   - §5.1: the working folder is under the user cache folder, and kept recordings move to the data folder.
   - §2.6: Whisper is also unloaded when the review model differs.

### Checkpoint 1: Voice turns

Branch `feat/phase-2-voice-turns`. One PR into `phase-2`.

| Task | What | Requirements | Check |
|---|---|---|---|
| 1 | **`audio` module.** `src/fehlerheft/audio.py`: `MAX_UPLOAD_BYTES`, `AudioError`, `sniff(head: bytes) -> str` (extension, or `AudioError`), `save_upload(stream, dirs, session_id) -> str` (reads in chunks, stops at the limit, sniffs, writes `rec-<hex>.<ext>` atomically, returns the name), `path_for(dirs, session, name)` (name regex plus containment check; the working folder while `active` or `ended`, the kept folder after), `finish_session(dirs, session_id, keep)` and `clean_orphans(dirs, store, keep)` per Decisions. Folders come from a small `AudioDirs(work, kept)` value built from settings: add `cache_dir`, the properties `audio_work_dir` and `audio_keep_dir`, and `max_recording_seconds` to `config.Settings`. `Store.clear_audio_paths(session_id, *, keep_learner)`. | FR2.2, NFR1, NFR8 | `tests/test_audio.py`: `test_sniff_known_containers_return_extension` (parametrized webm, ogg, mp4, wav), `test_sniff_unknown_bytes_raise`, `test_save_upload_over_limit_raises_leaves_no_file`, `test_path_for_unsafe_name_raises` (parametrized `../x.wav`, an absolute path, `rec-x.exe`, another session's file), `test_finish_session_keep_off_deletes_folder`, `test_finish_session_keep_on_moves_recordings_only`, `test_clean_orphans_spares_active_and_ended` (and finishes a `reviewing`, `reviewed` or unknown session's folder); a `tests/test_store.py` test for `clear_audio_paths`; `tests/test_config.py` tests for the new fields |
| 2 | **Transcriber for live use.** The `Transcriber` Protocol gains `load()` and `unload()`. `FasterWhisperTranscriber` gains `load()` (builds the model now, for warm-up) and a `threading.Lock` around model creation and `transcribe`, and is built from the new `whisper_model`, `whisper_device` and `whisper_compute_type` settings (add them). `FakeTranscriber` records `load` and `unload`. A `gpu`-marked test, `test_faster_whisper_decodes_browser_formats`, encodes one second of a tone to `.webm` (Opus), `.ogg` (Opus) and `.mp4` (AAC) in `tmp_path` with PyAV and transcribes each without error. This shows the decoder handles the containers, but it is not evidence for real `MediaRecorder` output; that evidence comes from the owner's session (Checkpoint 3 Task 5). Runs after Task 1, because both tasks change `config.py` and `tests/test_config.py`. | FR1, FR7, NFR4 | `tests/test_models_stt.py` with an injected stand-in model: `test_faster_whisper_load_lazy_and_idempotent`, `test_faster_whisper_unload_then_transcribe_reloads`, `test_faster_whisper_concurrent_transcribe_serialised` (two threads; the stand-in records overlap); `uv run pytest -m gpu -k browser_formats`, run by the orchestrator if the machine has the GPU stack, otherwise in the owner's run |
| 3 | **Voice upload route and guard.** `create_app(…, transcriber, audio_dirs)` (injected). `POST /sessions/{id}/turns` accepts `audio: UploadFile` or `text` (both → 422) and follows the voice turn in Decisions up to the partner's text reply. The guard middleware gets the multipart size check (413, 411) for **every** multipart request, before the body is read. An unknown type answers 415. On STT success the learner turn is stored with `input_mode='voice'`, `stt_ms` and `audio_path`; an empty transcript or an STT error deletes the file, stores no turn and shows a message. `serve` builds `FasterWhisperTranscriber` from settings. | FR1, FR2, NFR1 | `tests/test_web_sessions.py`: `test_add_turn_voice_stores_heard_text_stt_ms_audio`, `test_add_turn_voice_partner_replies_to_heard_text`, `test_add_turn_voice_and_text_together_rejected`, `test_add_turn_voice_unknown_type_refused` (415), `test_add_turn_voice_empty_transcript_stores_nothing`, `test_add_turn_voice_stt_error_deletes_file`, `test_add_turn_voice_foreign_origin_refused` (parametrized: foreign Origin, `null`, foreign Host); `tests/test_web.py`: `test_guard_multipart_oversize_refused_before_read` (413, on the turns route and on another form route; the route and transcriber are never called), `test_guard_multipart_missing_length_refused` (411), `test_guard_urlencoded_form_not_size_checked` |
| 4 | **Replay and audio lifetime.** New `web/media.py`: `GET /turns/{id}/audio` (own files only, `nosniff`, 404 once deleted). `start_review` (`web.reviews`) calls `audio.finish_session` and `clear_audio_paths` after the session moves to `reviewing`; `end_session` deletes nothing. `create_app` calls `audio.clean_orphans`. The start page gets the keep-audio checkbox, saved like recasts. `_turn.html`: a learner voice turn shows `<audio controls preload="none">` while its file exists, on the conversation page and on the transcript page after "End session", and "Heard: …" once `text_final` differs from `text_heard`. | FR2, FR2.2, NFR1 | New `tests/test_web_media.py`: `test_turn_audio_serves_own_file_with_nosniff`, `test_turn_audio_replayable_after_end`, `test_turn_audio_after_review_start_not_found` (keep-audio off), `test_turn_audio_other_session_file_not_found`; `tests/test_web_reviews.py`: `test_start_review_keep_off_deletes_recordings`, `test_start_review_keep_on_keeps_recordings`, `test_end_session_keeps_audio`; `tests/test_web.py`: `test_create_app_cleans_orphan_audio`; `tests/test_web_sessions.py`: `test_start_session_saves_keep_audio`, `test_edit_voice_turn_shows_heard_and_final` |
| 5 | **Push-to-talk in the browser.** `static/ptt.js` per Decisions: the MediaRecorder type choice, the hold button and Space key, auto-stop at `max_recording_seconds` (from a `data-` attribute), dropping presses under 0.3 s, the button disabled while uploading, `fetch` then swap then `htmx.process`, and messages for an insecure context, a denied microphone and an upload error. The conversation template gets a "Hold to talk" button (with `aria-pressed` and a recording indicator) beside the typed form, with the session's turn URL and limits in `data-` attributes. The script is loaded on the session page only. | FR1, FR1.1, FR2.1 | Template tests: `test_session_page_active_renders_push_to_talk` (button, `data-` attributes, script tag), `test_session_page_ended_has_no_push_to_talk`, the typed form still present; `static/ptt.js` is served and is in the wheel (`make build`). Its behaviour is checked in the owner's session (Checkpoint 3 Task 5) |
| 6 | **Docs.** `docs/how-to-use.md` and the README Usage section: speaking a turn (hold the button or Space), allowing the microphone, correcting what was heard, replaying a turn (also on the transcript page until the review starts), the keep-audio option and where kept recordings go, and the new `whisper_*` and `max_recording_seconds` settings. `AGENTS.md`: `audio` exists now. `CONTEXT.md`: add **push-to-talk** and **recording** if they are new terms. | — | Docs only: `make docs-test` |

### Checkpoint 2: Spoken replies

Branch `feat/phase-2-spoken-replies`. One PR into `phase-2`.

| Task | What | Requirements | Check |
|---|---|---|---|
| 1 | **`Synthesizer` seam.** `src/fehlerheft/models/tts.py`: `Synthesis`, the `Synthesizer` Protocol and `HttpSynthesizer` per Decisions (it closes a client it created, like `OllamaChatModel`, and is a context manager), exported from `fehlerheft.models`; `FakeSynthesizer` in `tests/fakes.py` (with `tests/test_fakes.py`). Settings `tts_url` (loopback only), `tts_voice`, `voice_dir`, `tts_command` and `tts_start_timeout_s`; `doctor.DEFAULT_TTS_URL` moves to `config`. The module docstring records the Piper API evidence (**[Doc]** 2026-12-20; the `length_scale` direction **[Inf]** until the `tts` test passes). | FR1, FR7, NFR1, NFR2 | `tests/test_models_tts.py` with `httpx.MockTransport`: `test_http_synthesizer_posts_text_voice_length_scale`, `test_http_synthesizer_strips_markdown_emphasis`, `test_http_synthesizer_non_wav_body_raises`, `test_http_synthesizer_unreachable_raises`, `test_http_synthesizer_timeout_raises`, `test_http_synthesizer_non_200_raises`; `tests/test_config.py`: `test_settings_non_loopback_tts_url_rejected`; `tts`-marked `test_http_synthesizer_real_server_returns_wav` and `test_http_synthesizer_larger_length_scale_longer` |
| 2 | **`services`: the TTS server process.** `src/fehlerheft/services.py`: `tts_command(settings, uv_tool_dir)` (the config override, else the `uv tool` layout for the OS), `start_tts(settings, *, health, popen, win32, tool_dir, process_probe, pid_file, clock) -> TtsServer` per Decisions. It first stops a stale server of ours listed in `<cache dir>/tts.pid` (each PID matched by creation time; Windows `TerminateProcess` on the interpreter then the launcher; Linux `killpg`), then reuses a healthy external server. Otherwise it starts the process: on Windows suspended, assigned to a kill-on-close Job object, then resumed with `NtResumeProcess`; on Linux in a new session. It polls `/health`, writes the pid file (launcher and serving interpreter on Windows, found with a Toolhelp snapshot), and raises `ServiceError` naming the log file on timeout or early exit. `TtsServer.stop()` acts only on a process it started: it stops the whole tree (closes the job on Windows; `killpg` with SIGTERM then SIGKILL on Linux), deletes the pid file, and counts as done only once `/health` stops answering. The Windows API calls (`kernel32`, `ntdll`) sit behind a small injected `win32` object, so the order of the calls is unit-tested on any OS. The `services` docstring records whether the `tts` tests showed the uv launcher already kills its child on its own (**[Inf]** until then). | FR1, FR7, NFR1, NFR2, NFR7 | `tests/test_services.py` with injected `popen`, `win32` stand-in, health, process probe, pid file and clock: `test_start_tts_windows_assigns_job_before_resume` (the stand-in records `CREATE_SUSPENDED` in the creation flags, then the job created with kill-on-close, then assign, then resume, in that order), `test_start_tts_windows_assign_failure_kills_process`, `test_start_tts_reuses_healthy_server_never_stops_it`, `test_start_tts_starts_process_with_loopback_host`, `test_start_tts_writes_pid_file_with_launcher_and_child`, `test_start_tts_stale_pids_ours_terminated_first` (interpreter, then launcher), `test_start_tts_stale_pid_reused_by_other_process_untouched` (same PID, other creation time), `test_start_tts_stale_server_still_healthy_reused_as_external`, `test_start_tts_timeout_raises_and_stops_process`, `test_start_tts_early_exit_raises_with_log_path`, `test_tts_command_windows_and_linux_layout`, `test_tts_command_config_override`, `test_tts_server_stop_kills_tree_after_timeout`, `test_tts_server_stop_removes_pid_file`; `tts`-marked (Piper is installed on this machine): `test_start_tts_real_piper_stop_ends_health` (`/health` stops answering after `stop()`), `test_start_tts_hard_killed_parent_leaves_no_server` (a child Python process starts Piper and is killed; `/health` must stop answering within 10 s, or be stopped by the next `start_tts` through the pid file), `test_uv_launcher_terminate_alone_ends_server` (records the **[Inf]** result: whether `terminate()` without the job is enough) |
| 3 | **`doctor` TTS checks.** `doctor`: the Piper tool installed (fail if not, with the `uv tool install` command), the voice file `voice_dir/<tts_voice>.onnx` (fail if missing, with the download command), the TTS server (warn when not answering: "`fehlerheft serve` starts it"). It uses `services.tts_command` to find the tool, so `doctor` and `serve` agree. The option defaults come from settings (`--tts-url`, `--voice-file`). | FR1, FR7, NFR2, NFR7 | `tests/test_doctor.py`: `test_check_piper_tool_installed_ok`, `test_check_piper_tool_missing_fails_with_install_fix`, `test_check_voice_file_missing_fails_with_download_fix`, `test_check_tts_server_down_warns_serve_starts_it`, `test_doctor_tts_options_default_from_settings`; after the merge, `uv run fehlerheft doctor` on this machine shows the Piper and voice lines as ok |
| 4 | **Spoken replies and playback speed in the web app.** `create_app(…, synthesizer)`. Every partner line (the opening line, a reply, a retry) is synthesized once it is stored: `audio` writes `reply-<turn id>.wav`, and `Store.set_turn_audio(turn_id, audio_path, tts_ms)` records it (the turn id names the file, so this happens after the insert). A TTS error keeps the text and shows the message. `GET /turns/{id}/audio` serves partner audio too. `ptt.js` plays the newest partner reply at the profile's speed (`playbackRate`, `preservesPitch`), with a Play button when autoplay is refused, and each partner turn gets a replay button. `POST /profile/playback-speed` (0.5–1.5, else 422) and a slider on the conversation page. | FR1, FR1.5, FR2.2 | `test_add_turn_reply_synthesized_with_tts_ms_audio`, `test_start_session_opening_line_spoken`, `test_add_turn_tts_error_keeps_text_reply_and_message`, `test_add_turn_typed_reply_also_spoken`, `test_turn_audio_serves_partner_wav`, `test_playback_speed_saved_to_profile`, `test_playback_speed_out_of_range_rejected` (parametrized 0.4, 1.6, `fast`), `test_session_page_renders_playback_speed`, `test_start_review_partner_audio_deleted_whatever_keep`; a store test for `set_turn_audio` |
| 5 | **Spoken help.** `tutor.HELP_KINDS` gains `slower`, which calls no model. `POST /sessions/{id}/help/slower` synthesizes the last partner turn with `length_scale=1.5` into `reply-<id>-slow.wav` (cached; served by `GET /turns/{id}/audio?variant=slow`) and returns the fragment with that audio set to play. The `simpler` answer is spoken too (`reply-<id>-simpler.wav`, `variant=simpler`, made again on each request because the answer changes); `explain` stays text only. The "Hide partner text" toggle with a "Show text" button per reply (`localStorage`). The button order follows Decisions. | FR1.4 | `test_help_slower_synthesizes_last_reply_slowly` (the fake records `length_scale=1.5`; no chat call), `test_help_slower_cached_on_second_request`, `test_help_slower_tts_down_shows_message`, `test_help_slower_without_reply_refused`, `test_help_simpler_answer_spoken`, `test_help_explain_not_spoken`, `test_turn_audio_unknown_variant_not_found`; template test for the hide-text toggle and the per-reply show button |
| 6 | **Docs.** how-to-use and README Usage: installing Piper and the Thorsten voice (`uv tool install "piper-tts[http]"` and the download command into `voice_dir`), the `tts_*` and `voice_dir` settings, hearing replies, playback speed, "Repeat more slowly", hiding partner text, and the new `doctor` lines. `AGENTS.md`: `Synthesizer` and `HttpSynthesizer` exist, and `services` (the TTS part) exists. | — | Docs only: `make docs-test` |
| 7 | **Done by the owner (2026-12-20): Piper and the voice installed.** `uv tool install "piper-tts[http]"` gave piper-tts 1.9.2, and `de_DE-thorsten-high` (114 MB) is in `C:\Users\rich_\AppData\Local\fehlerheft\voices`. After this checkpoint merges, the orchestrator runs `uv run pytest -m tts` on this machine. | FR1, NFR2 | After Task 3: `uv run fehlerheft doctor` shows the Piper and voice lines as ok |

### Checkpoint 3: Latency, VRAM and `serve`

Branch `feat/phase-2-latency-serve`. One PR into `phase-2`.

| Task | What | Requirements | Check |
|---|---|---|---|
| 1 | **Latency instrumentation and the timing summary.** `store` migration 2: `turn.reply_ms`; `Store.set_reply_ms(turn_id, ms)` (only a partner turn that answered a voice turn, and only once). `POST /turns/{id}/timing` (form `reply_ms`, 1–120000, else 422; 409 if it is already set or the turn does not qualify). `ptt.js` measures from the release to `playing` and posts it. One INFO log line per voice turn with `stt_ms`, `llm_ms` and `tts_ms`. `web.media.timing_summary(turns, session)` (pure: counts; median and maximum per stage; end to end against 3 s; the unexplained remainder; the review duration against 2 minutes) and a "Timing" section on `/sessions/{id}`. | NFR3, NFR5 | `tests/test_store.py`: `test_migrate_v1_database_adds_reply_ms` (a Phase 1 database keeps its rows), `set_reply_ms` normal and refused paths; `tests/test_web_media.py`: `test_timing_summary_medians_and_max_per_stage`, `test_timing_summary_no_voice_turns_says_so`, `test_timing_summary_flags_median_over_3_s`, `test_timing_summary_includes_review_duration`, `test_turn_timing_stored_once`, `test_turn_timing_out_of_range_rejected`, `test_turn_timing_learner_turn_refused`; a template test for the Timing section |
| 2 | **VRAM handover in `services`.** `ChatModel.load(model, keep_alive)` (the Protocol, `OllamaChatModel` and the fake). `tutor`'s live calls pass `keep_alive=settings.live_keep_alive` (new setting). `services.warm_up(transcriber, chat_model, settings, session_is_active)` (run on a background thread at session start, which `services` keeps with a cancel event; it checks the event and the session before and after each load, per Decisions; a failure is only logged), `services.before_review(…)` (sets the cancel event and joins the warm-up thread, then, if the review model differs, unloads the live model and Whisper; called at the start of the background review job `_run_review`, never in the `start_review` request, so the request does not block on the join), `services.after_review(…)` (unload the review model if it differs) and `services.loaded_models(client, ollama_url)` (`/api/ps`). `web.reviews` calls these instead of its own `_unload`. | NFR3, NFR4, FR7.1 | `tests/test_services.py`: `test_warm_up_loads_whisper_and_live_model`, `test_warm_up_failure_only_logged`, `test_before_review_waits_for_running_warm_up` (a stand-in load blocks on an event; the review's unloads come after the warm-up's loads), `tests/test_web_reviews.py`: `test_start_review_returns_before_warm_up_finishes` (the join runs in the review job, not the request), `test_warm_up_cancelled_skips_remaining_loads`, `test_warm_up_session_ended_during_load_unloads`, `test_before_review_other_model_unloads_live_and_whisper`, `test_before_review_same_model_unloads_nothing`, `test_after_review_unloads_review_model_when_different`, `test_loaded_models_parses_api_ps`; `tests/test_web_reviews.py` updated to check through the fakes; `tests/test_tutor.py`: the keep-alive is passed; `tests/test_models_chat.py`: `load` over `httpx.MockTransport`; `gpu`- and `ollama`-marked `test_live_phase_fits_16_gb_review_frees_live` (asserts `nvidia-smi` ≤ 16 GB **and** `size_vram == size` in `/api/ps` for the live model; with `FEHLERHEFT_TEST_REVIEW_MODEL` set to a model other than the live one it also checks the handover; without it, only the 16 GB part) |
| 3 | **`fehlerheft serve` starts everything.** `web.serve` per Decisions: the Ollama check (a message, then carry on), `services.start_tts` unless `--no-tts` (on failure: a message, and text-only replies with a banner), building `FasterWhisperTranscriber` and `HttpSynthesizer`, running Uvicorn and opening the browser; `try/finally` stops a TTS process it started (the whole tree; pid file removed) and unloads the live model. Every starter is injected. | NFR3, NFR4, FR9, NFR7 | `tests/test_web.py`: `test_serve_starts_tts_then_server_stops_tts_on_exit`, `test_serve_server_error_still_stops_tts`, `test_serve_reuses_running_tts_leaves_it_running`, `test_serve_tts_start_failure_runs_text_only`, `test_serve_no_tts_skips_start`, `test_serve_ollama_down_prints_fix_continues`, `test_serve_unloads_live_model_on_exit`; `tests/test_cli.py` for `--no-tts` |
| 4 | **Docs.** how-to-use and README Usage: what `serve` starts and stops, `--no-tts`, the Timing section and how to read it against NFR3, `live_keep_alive`, GPU memory use and the review handover. `AGENTS.md`: `services` and the `web` extensions (audio, push-to-talk, timing) exist now, and the Phase 2 entries leave the planned list. `docs/development/architecture/` if it describes the flows. | — | Docs only: `make docs-test` |
| 5 | **NEEDS YOU: hardware tests and one 15-minute voice session.** Steps in `todo.md`. The owner runs the hardware tests the orchestrator could not, then a 15-minute voice session with keep-audio on, and reports: the end-to-end median and the per-stage medians from the Timing section (NFR3); GPU memory (NFR4) and the review time (NFR5); the voice quality (ADR-003: keep Piper or switch to Kokoro); the container type of the kept browser recordings and whether faster-whisper decodes them again, which is the **[Test]** evidence for the SPEC.md §3 decoding claim; that the TTS server stopped with `serve`; and anything that did not work in the browser. | FR1, FR1.1, FR1.4, FR1.5, FR2, FR2.2, NFR3, NFR4, NFR5 | The owner reports |
| 6 | **Record the outcomes** (after Task 5). The owner's numbers go in `todo.md` Outcomes. If NFR3 fails and TTS takes most of the time, propose `tts_voice = "de_DE-thorsten-medium"` (a default change) or sentence-by-sentence synthesis as a follow-up; neither is built in this phase. Then the acceptance-verifier over all MVP requirements, and the phase PR to `main`. | NFR3, NFR4, NFR5 | Docs only |

### Order and dependencies

- Checkpoint 1: Task 1, then Task 2. They are sequential because both change `config.py` and `tests/test_config.py`.
  Task 3 needs both; Task 4 needs Task 3; Task 5 needs Task 4 (both change the session templates); Task 6 last.
  After the merge, the orchestrator runs the `gpu` decode test if the machine allows it.
- Checkpoint 2: Task 1 first; Task 2 after Task 1 (settings); Task 3 after Task 2 (it uses `services.tts_command`);
  Task 4 needs Task 1 and Checkpoint 1; Task 5 needs Task 4; Task 6 last. Task 7 is already done (Piper installed),
  so after the merge the orchestrator runs `uv run pytest -m tts` on this machine.
- Checkpoint 3: Task 1, then Task 2. They are sequential because both change `web/sessions.py` (the timing post,
  and the warm-up at session start) and probably `create_app`. Task 3 needs Task 2 and Checkpoint 2 Task 2; Task 4
  last. Task 5 stops the unattended run, after the Checkpoint 3 PR is merged; Task 6
  follows the owner's report.
- Then the acceptance-verifier (all MVP requirements, SPEC.md §1), the PR from `phase-2` to `main` (it fails the
  advisory branch-naming check, as before), and stop. Archiving `SPEC.md`, `plan.md` and `todo.md` into
  `plan/archive/` and setting the PRD's Status to `Done` come only after the owner has merged the phase PR and
  approved them (the PRD is owner-edited).
