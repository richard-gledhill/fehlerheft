# Plan: Fehlerheft MVP

Implementation plan for [`SPEC.md`](SPEC.md) (Fehlerheft MVP, Phases 0–2). Requirements are cited as `FR…`/`NFR…`
from [`speaking-tutor-prd.md`](../requirements/speaking-tutor-prd.md). Code style and gates:
[`conventions.md`](../conventions.md), [`constraints.md`](../constraints.md). Build rules: SPEC.md §9.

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
