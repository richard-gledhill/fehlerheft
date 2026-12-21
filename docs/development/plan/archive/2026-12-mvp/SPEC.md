---
title: Fehlerheft MVP (Phases 0–2)
status: Done                # Draft | Accepted | Done | Superseded
owner: Richard Gledhill
created: 2026-12-16
updated: 2026-12-21
links:
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs:
  adrs: ADR-001, ADR-002, ADR-003, ADR-004, ADR-005
  supersedes:
  superseded-by:
---

# SPEC: Fehlerheft MVP

The technical spec for building Fehlerheft to its minimum viable product (MVP). Requirements come from
[`speaking-tutor-prd.md`](../../../requirements/speaking-tutor-prd.md) and are cited as `FR…`/`NFR…` (short for
`speaking-tutor-prd FR…`). Code style, quality gates and test layout are in
[`conventions.md`](../../../conventions.md), [`constraints.md`](../../../constraints.md) and [`testing/`](../../../testing/README.md);
this spec does not restate them.

Abbreviations: speech-to-text (STT), text-to-speech (TTS), large language model (LLM), graphics processing unit
(GPU), video memory (VRAM), minimum viable product (MVP), pull request (PR).

Evidence labels mark how version and compatibility claims were checked: **[Doc]** verified against documentation,
**[Inf]** inferred, not verified. The build verifies every **[Inf]** item before depending on it.

## 1. Scope

**MVP = every Must requirement, plus the Shoulds that are cheap once the Musts exist.**

| In the MVP (Phases 0–2) | After the MVP (Phase 3, not part of the unattended run) |
|---|---|
| FR1, FR1.1–FR1.5, FR2, FR2.1, FR2.2, FR3, FR3.1–FR3.3, FR4, FR4.1, FR4.2, FR7, FR7.1, FR7.3 (data-driven language files only), FR9 | FR5, FR5.1 (drills), FR6 (progress view), FR7.2 (cloud review provider), FR8 (pronunciation), FR10–FR10.2 (current topics) |
| NFR1–NFR8 | — |

Out of scope throughout: everything in the PRD's Non-goals.

## 2. Key design decisions

Each becomes an ADR in Phase 0 (ADR-001 to ADR-004). Options were weighed in this spec's planning conversation.

1. **Web stack: FastAPI + Jinja2 templates + HTMX + a small vanilla JavaScript file for push-to-talk** (ADR-001).
   Reason: every route is testable with FastAPI's `TestClient`, which the 90% coverage gate needs; no Node build
   step; the owner can read all of it. Rejected: Gradio (fastest to prototype, but its UI is hard to test and to
   shape around the transcript-edit flow).
2. **Every model sits behind a `Protocol` with a real adapter and a fake** (ADR-002): `Transcriber` (STT),
   `ChatModel` (LLM), `Synthesizer` (TTS). This is a genuine seam per `conventions.md`: each has at least two
   implementations (real and fake) and the real ones are swappable by configuration (FR7).
3. **TTS runs in a separate local process, reached over HTTP** (ADR-003). The maintained Piper engine
   (`piper-tts`) is GPL-3.0-or-later **[Doc]**, and Fehlerheft is MIT (PRD QU-4). Fehlerheft never imports a GPL
   package; it talks to a TTS server installed separately (`uv tool install`) and started by `fehlerheft serve`.
   See QU-6.
4. **Storage: one SQLite file via the standard-library `sqlite3` module**, with a hand-written, versioned schema
   (ADR-004). Meets NFR8 without an ORM dependency. Exception: recordings the learner chooses to keep (`keep_audio`)
   are audio files in the user data folder beside the database, referenced by `turn.audio_path`.
5. **The conversation never waits for transcript editing.** The partner replies to the transcript as heard, so
   turn latency (NFR3) excludes human editing time. Edits (FR2) only change what the post-session review analyses.
6. **Two LLM roles** (FR7.1): a *live* model for conversation (fast, fits in VRAM beside Whisper) and a *review*
   model for post-session analysis (stronger, slower, may run partly in system RAM). When the two differ, the live
   model and Whisper are unloaded when the review starts (after the learner's last edits), before the review model
   loads.

## 3. Tech stack

| Concern | Choice | Notes |
|---|---|---|
| Python | 3.12 (template default) | Must run natively on Windows 11 (NFR7). |
| Web | FastAPI, Uvicorn, Jinja2, HTMX (vendored static file) | ADR-001. |
| Config | `pydantic-settings` reading a TOML file in the user config folder (`platformdirs`) | Environment variables override the file. |
| STT | `faster-whisper`, model `large-v3-turbo`, `device="cuda"`, `compute_type="float16"` | RTX 50-series (Blackwell) needs CUDA 12.8+ libraries and CTranslate2 4.5+ **[Doc]**. Avoid `int8_float16`: reported to fail with a cuBLAS error on an RTX 5070 Ti **[Inf]**. On Windows, CUDA runtime DLLs may need the `nvidia-cublas-cu12`/`nvidia-cudnn-cu12` wheels **[Inf]**; `fehlerheft doctor` checks. |
| LLM | Ollama over its local HTTP API, called with `httpx`; structured output via a JSON schema in the request's `format` field **[Inf]** | Candidate models are chosen by the Phase 0 evaluation (QU-8). |
| TTS | Piper HTTP server with the German Thorsten voice (`de_DE-thorsten-high`, CC0 voice data **[Doc]**), run as a separate process | ADR-003, QU-6. Kokoro German is the fallback candidate. |
| Storage | `sqlite3` (standard library) | ADR-004. |
| Audio in browser | `MediaRecorder` (WebM/Opus, else Ogg/Opus or MP4, whichever the browser records) uploaded per turn; decoded by faster-whisper's own decoder **[Inf]** | No system ffmpeg if that holds; `doctor` checks. |
| CLI | `typer` or `argparse` (builder's choice; prefer `argparse` if it keeps dependencies down) | Commands in §5.4. |

Pin versions when adding dependencies; run `uv lock`. Check each library's current release and Windows support
before adding it.

## 4. Data model

SQLite, one file in the user data folder (`platformdirs.user_data_dir("fehlerheft")`). `schema_version` drives
migrations. All timestamps are UTC ISO 8601 text.

```
learner_profile   id (always 1), level ('A1'|'A2'|'B1'), recasts_enabled (bool, default true — PRD QU-3),
                  keep_audio (bool, default false — PRD QU-2), playback_speed (real, default 0.8)

session           id, started_at, ended_at, level, scenario_key (nullable = free chat), live_model,
                  status ('active'|'ended'|'reviewing'|'reviewed'|'review_failed'), review_model,
                  review_started_at, review_ended_at (nullable; NFR5 evidence), review_error (nullable)

turn              id, session_id → session, idx, role ('learner'|'partner'),
                  text_heard (STT output, learner turns), text_final (after any edit; = text_heard if unedited),
                  input_mode ('voice'|'typed'), audio_path (nullable; session-scoped unless keep_audio),
                  stt_ms, llm_ms, tts_ms, reply_ms (nullable; release of push-to-talk to the reply starting to play,
                  measured in the browser, NFR3), created_at

mistake           id, turn_id → turn, original_span, corrected_span, corrected_sentence,
                  category_key, pattern_key → pattern, explanation_en, confidence (0–1),
                  status ('proposed'|'accepted'|'rejected'), created_at

pattern           pattern_key (slug), category_key, description_en, example_correct,
                  times_wrong, times_right, last_seen_at, mastered_at (nullable)

pattern_use       id, session_id, pattern_key, correct (bool),  -- correct/incorrect uses seen in review (FR4.2)
                  mistake_id → mistake (nullable; set for incorrect uses, so rejecting a mistake removes its row),
                  created_at (incorrect: the mistake's turn time; correct: the review time; orders uses for mastery)

session_focus     session_id → session, pattern_key   -- focus patterns chosen at session start (FR4.1, FR4.2)

schema_version    version
```

Categories and scenarios are **data, not tables**: `src/fehlerheft/languages/de/categories.toml` and
`scenarios.toml`, overridable by a same-named file in the user config folder (FR3.1, FR7.3).

**Pattern identity is the hardest data problem.** LLM-invented pattern keys drift ("perfekt-sein-bewegung" vs
"perfekt-auxiliary-sein"). Rule: the review prompt receives the existing patterns for each category and must
choose one or propose a new one with a reason. New keys are slugified and checked against the category's stored
patterns and those proposed earlier in the same review: a key or description matches only when it has exactly the
same words in any order (NFC-normalised, case-folded). String similarity and typo tolerance are not used, because
opposite rules differ by one word or letter (`perfekt-sein-movement` vs `perfekt-haben-movement`, `einen` vs
`einem`). The cost is an occasional duplicate pattern. Test this with the fakes and the evaluation set.

## 5. Components

Package `src/fehlerheft/`. Deep modules, seams only at the model boundaries.

### 5.1 Modules

- **`config`**: settings model and loading (file + environment), model names per role, service URLs, paths.
- **`store`**: schema, migrations and all SQL. Exposes functions such as `start_session`, `add_turn`,
  `edit_turn_text`, `record_mistakes`, `set_mistake_status`, `top_focus_patterns`. Nothing else writes SQL.
- **`models`**: the three `Protocol`s and their adapters: `OllamaChatModel`, `FasterWhisperTranscriber`,
  `HttpSynthesizer`, plus fakes in `tests/` (fakes are test helpers, not shipped).
- **`tutor`**: builds the live system prompt from level, scenario, recast setting and focus patterns (FR1.2, FR1.3,
  FR3.3, FR4.1); runs a turn; handles help commands (FR1.4).
- **`review`**: post-session analysis (FR3, NFR6). Sends each learner turn's `text_final` with context to the
  review model, requests structured `Mistake` output, drops results below the confidence threshold, and records
  correct and incorrect uses of focus patterns (FR4.2). Allows "no mistakes" as an answer.
- **`memory`**: recurrence counts, focus selection (top 3 unmastered patterns, weighted by recency), mastery rule
  (FR4, FR4.1, FR4.2). Pure logic over `store`.
- **`audio`**: session-scoped audio files in a working folder under the user cache folder, deleted when the review
  starts unless `keep_audio` (FR2.2, PRD QU-2); kept recordings move to the user data folder.
- **`services`**: starts, checks and stops the TTS server process; asks Ollama to unload/load models (`keep_alive`)
  so the live and review models never share VRAM (NFR4).
- **`web`**: FastAPI app, templates, static files. Routes in §5.3.
- **`cli`**: entry point. Commands in §5.4.

### 5.2 Main flows

**Turn (voice).** Learner holds push-to-talk → browser uploads audio → `Transcriber` → turn stored with
`text_heard` → `tutor` gets the reply from the live `ChatModel` → `Synthesizer` → UI shows the heard text (editable)
and plays the reply. Each stage's milliseconds are stored on the turn (NFR3 evidence). A typed turn skips STT (FR2.1).

**Edit.** The learner edits any learner turn's text during or after the session → `text_final` updated. Edits never
trigger a new partner reply.

**Session end and review.** Learner ends the session → learner makes any last edits (replaying audio as needed) and
starts the review → audio deleted unless kept → live model unloaded if the review model differs → review runs in a background task over all
learner turns → mistakes stored as `proposed` → review page lists them →
learner accepts or rejects each (FR3.2). Only accepted mistakes update `pattern` counts. Rejected ones are kept
(status `rejected`) as evaluation data.

**Session start.** `memory.top_focus_patterns()` → injected into the live system prompt with an instruction to
create natural chances to use those forms (FR4.1), at the learner's level.

### 5.3 Web routes (indicative)

`GET /` (start page: level, scenario, settings) · `POST /sessions` · `GET /sessions/{id}` (conversation) ·
`POST /sessions/{id}/turns` (typed or audio) · `PATCH /turns/{id}` (edit) · `GET /turns/{id}/audio` ·
`POST /sessions/{id}/end` · `GET /sessions/{id}/review` · `PATCH /mistakes/{id}` (accept/reject) ·
`GET /patterns` (simple list of recurring patterns; the full progress view is FR6, Phase 3).

The server binds to `127.0.0.1` only (NFR1).

### 5.4 CLI

- `fehlerheft serve`: start TTS server and web app, open the browser.
- `fehlerheft doctor`: check GPU and CUDA libraries, Ollama reachable and models pulled, TTS server, voice file,
  free disk space. Prints fixes. Used in every NEEDS YOU step.
- `fehlerheft eval-stt <folder>`: Phase 0 spike. Folder of `NN.wav` + `NN.txt` (what was actually said, mistakes
  included). Reports the share of deliberate mistakes that survive transcription, and word error rate.
- `fehlerheft eval-corrections [--model …]`: runs the review over `tests/data/corrections_de.toml` and reports
  correction precision, recall and false positives (NFR6), plus time taken (NFR5 proxy).

## 6. Prompts

Prompts live as versioned text files in `src/fehlerheft/prompts/` (not inline strings), each with a short header
naming the requirements it serves. Required behaviour:

- **Live partner**: German at the learner's level (short sentences, high-frequency vocabulary, present tense and
  Perfekt for A1/A2); one question per turn; recasts only when enabled and never as explicit correction; English
  only when the learner asks (FR1.4); steer towards focus patterns without naming them.
- **Review**: return JSON matching the `Mistake` schema; one entry per distinct error; choose an existing
  `pattern_key` where one fits; English explanations of one or two sentences; when unsure, omit (NFR6); report
  correct uses of the supplied focus patterns.

## 7. Testing

Follow `testing/` and `conventions.md`. Feature-specific rules:

- **Fakes at the three model seams** (deterministic, scriptable). The default test run needs no GPU, Ollama,
  microphone or network, so CI and the coverage gate work.
- **Adapters are still unit-tested** without hardware: `OllamaChatModel` with `httpx.MockTransport`;
  `FasterWhisperTranscriber` with an injected stand-in for the model object; `HttpSynthesizer` with a mock
  transport. Coverage must not rely on exclusions.
- **Hardware tests** are marked `gpu`, `ollama` or `tts` and excluded by default (`addopts`). They are listed as
  NEEDS YOU runs in `todo.md`.
- **Evaluation data**: `tests/data/corrections_de.toml`, at least 50 learner sentences with known A1/A2 mistakes
  (expected corrections and categories) and 15 correct sentences (to catch invented mistakes). The builder drafts
  it; the owner spot-checks it (NEEDS YOU).
- **Traceability**: each test module's docstring lists the FR/NFR IDs it covers. The test-auditor agent checks this.

## 8. Phases

Each checkpoint is one PR into the phase branch (`phase-0`, `phase-1`, …). See §9 for review gates and merging.

### Phase 0: Foundations and spike

- **Checkpoint 1: Project bootstrap.** Rename the package to `fehlerheft`; update `pyproject.toml` metadata, remove
  the `Private :: Do Not Upload` classifier only if the owner asks; MIT `LICENSE`; delete the Template mode sections
  in `AGENTS.md` and `README.md`; fill `AGENTS.md` "What this is", Architecture and Commands from this spec; add
  domain terms (turn, session, mistake, pattern, focus pattern, recast, review) to `CONTEXT.md`; CLI skeleton with
  `doctor`. `conventions.md` has template placeholders but is protected: **NEEDS YOU** to fill them (the builder
  proposes the text in the PR description).
- **Checkpoint 2: Spike harness and model choice.** `eval-stt`, `eval-corrections`, `corrections_de.toml` draft,
  ADR-001 to ADR-004. **NEEDS YOU**: run `fehlerheft doctor` and fix the environment; record about 20 sentences with
  deliberate mistakes into the `eval-stt` folder; run both evaluations; confirm model choices (QU-8).
- **Exit:** STT survival measured; live and review models chosen; ADRs accepted.

### Phase 1: Text tutor (the core)

- **Checkpoint 1:** `config`, `store` (schema + migrations), language data files, `models` protocols + Ollama
  adapter + fakes.
- **Checkpoint 2:** `tutor` with level, scenarios, recasts and help commands; typed turns end to end through the
  web UI (FR1.2, FR1.3, FR1.4 text parts, FR2.1, FR3.3, FR9).
- **Checkpoint 3:** `review` + `memory`: review page, accept/reject, recurrence counts, focus steering, mastery
  (FR3, FR3.1, FR3.2, FR4, FR4.1, FR4.2, FR7.1); `eval-corrections` meets NFR6 with the chosen review model or the
  gap is reported.
- **Exit:** acceptance-verifier passes the Phase 1 requirements. **NEEDS YOU**: two real typed sessions, then
  review the phase PR.

### Phase 2: Voice

- **Checkpoint 1:** push-to-talk, audio upload, `FasterWhisperTranscriber`, editable heard text, session-scoped
  audio and replay (FR1, FR1.1, FR2, FR2.2).
- **Checkpoint 2:** TTS service management, `HttpSynthesizer`, playback speed, spoken help commands (FR1.4, FR1.5).
- **Checkpoint 3:** latency instrumentation and a `/sessions/{id}` timing summary; VRAM handover between live and
  review models (NFR3, NFR4, NFR5); `fehlerheft serve` starts everything.
- **Exit = MVP:** acceptance-verifier passes all MVP requirements. **NEEDS YOU**: one 15-minute voice session;
  confirm latency, voice quality and review time; review the phase PR. Then archive this spec per `plan/README.md`.

### Phase 3: After the MVP (not part of the unattended run)

Listed so the MVP design leaves room for it; it gets its own SPEC once the MVP ships. Candidates: drills and Anki
export (FR5, FR5.1), progress view (FR6), cloud review provider (FR7.2), pronunciation feedback (FR8), and current
topics (FR10–FR10.2).

For FR10, the MVP needs no extra work beyond keeping the live system prompt built from named context blocks
(level, scenario, focus patterns) in `tutor`, so a "current topic" block can be added later. Expected shape:
an opt-in `topics` module that fetches learner-level news feeds (for example Deutschlandfunk nachrichtenleicht,
DW *Langsam gesprochene Nachrichten*) and a weather forecast for a configured location, caches them locally, and
offers them as scenarios. It sends no learner data (FR10.1, NFR1). Check each source's terms of use before
fetching or caching its content.

## 9. Build orchestration

This section is instructions for the orchestrating Claude Code session and its subagents
(`.claude/agents/*.md`). The goal is an unattended build that stops only at NEEDS YOU points, while spending tokens
on the right model for each job.

### 9.1 Roles and model routing

The main session is the **orchestrator**: it plans, delegates, tracks `todo.md` and merges checkpoint PRs. It does
not write production code itself except trivial fixes (under about 20 changed lines).

| Role | Agent | Model / effort | Why |
|---|---|---|---|
| Orchestrator | main session | `opus` / `medium` | Judgement across the whole plan; delegates the volume work. |
| Plan writing (`plan.md`, `todo.md`) | main session | `opus` / `high` for this step only | Once per phase; mistakes here are expensive. |
| Implement a task | `implementer` | `sonnet` / `medium` | Well-scoped tasks with a clear spec and tests: Sonnet's stated sweet spot. |
| Run gates, summarise output | `gate-runner` | `haiku` / `low` | Mechanical; keeps long logs out of the orchestrator's context. |
| Find code or docs | built-in `Explore` | its default | Read-only searching. |
| Review the plan against the PRD | `spec-reviewer` | `opus` / `high` | Once per phase; high leverage. |
| Review each checkpoint's diff | `code-reviewer` | `opus` / `medium` | A different, stronger model than the author gives genuinely independent review. |
| Check tests trace to requirements | `test-auditor` | `sonnet` / `medium` | Structured comparison work. |
| Phase acceptance | `acceptance-verifier` | `opus` / `high` | Once per phase; final gate before the owner. |
| Draft prompts and the evaluation set | `implementer` with override `opus` / `medium` | Language quality matters more than speed here. |

Model aliases resolve to the current model of each family on the Anthropic API (`sonnet` = Sonnet 5.5,
`opus` = Opus 5.5, `haiku` = Haiku 5.5) **[Doc]**. Keep aliases, not full model IDs, in agent files.

### 9.2 Escalation ladder (for a task that fails its gates)

1. `implementer` (`sonnet`/`medium`) with the gate-runner's failure summary.
2. Retry with the per-invocation override `effort: high`.
3. Retry with `model: opus`, `effort: high`.
4. Stop the task: record the blocker in `todo.md` with the failure summary and what was tried, mark it
   **NEEDS YOU**, and continue with any independent tasks. Do not use `fable` unless the owner has allowed it in
   `todo.md` (QU-9).

Reviewer findings follow the same ladder: the fix goes back to `implementer`, then the same reviewer re-checks.
Maximum two review rounds per checkpoint; unresolved findings go to the phase PR description for the owner.

### 9.3 Token hygiene

- Delegate any command whose output can be long (`make check`, `make test`, installs) to `gate-runner`, which
  returns only a pass/fail line per gate and the first relevant lines of each failure.
- Give subagents the task, the relevant spec section and file paths, not the whole conversation. Reviewers get the
  diff (`git diff phase-N...HEAD`) and the cited requirement IDs.
- Read `todo.md` and the current phase of this spec at the start of each checkpoint; don't re-read the whole spec.
- Run independent tasks in parallel only when they touch different modules.
- Don't set `CLAUDE_CODE_EFFORT_LEVEL` or `CLAUDE_CODE_SUBAGENT_MODEL_FORCE`: both override the routing above
  **[Doc]**.

### 9.4 Gates, branches and merging

- Per task: targeted tests while working; `make check` and `make test` (via `gate-runner`) before the task is done.
- Per checkpoint: PR into the phase branch → CI green → `code-reviewer` and `test-auditor` both pass (or two rounds
  exhausted, findings recorded) → orchestrator merges into the phase branch (QU-7).
- Per phase: `spec-reviewer` runs on `plan.md` before building; `acceptance-verifier` runs at the end; the
  orchestrator opens a PR from the phase branch to `main` and **stops**. The owner reviews and merges.
- Never push to `main`, force-push, or edit `constraints.md`, `conventions.md` or the PRD.

### 9.5 When to stop and wait for the owner

Stop only for: a NEEDS YOU step; a phase PR to `main`; a task blocked after the escalation ladder with no
independent work left; a change that would contradict the PRD or this spec (write it up as a proposed RFC
instead); anything needing credentials, purchases or installs outside the project's virtual environment and the
documented `uv tool`/Ollama models.

## 10. Risks

- **STT hides mistakes** (PRD riskiest assumption). Measured in Phase 0; FR2 editing is the mitigation either way.
- **Wrong corrections** from local models. NFR6 evaluation, confidence threshold, accept/reject (FR3.2).
- **Pattern key drift** (§4). Existing-pattern list in the prompt plus an exact word-set match; a looser match
  merged opposite rules, so a duplicate pattern is the accepted cost.
- **Blackwell/Windows CUDA setup.** `doctor` command and Phase 0 NEEDS YOU step before anything depends on it.
- **Licence contamination.** No GPL package imported (ADR-003). `deptry` and a licence check of new dependencies
  at each checkpoint (code-reviewer).
- **Coverage gate pressure** leading to hollow tests. test-auditor traceability check.

## 11. Open questions

PRD questions QU-1 to QU-5 are answered. Numbering continues here.

- [X] QU-6 How should Fehlerheft use a GPL TTS engine while staying MIT? (owner: Richard Gledhill, needed by: Phase
  0 Checkpoint 2, default if unanswered: run Piper's HTTP server as a separate process installed with
  `uv tool install`, never imported; Kokoro German as fallback if Piper's German voice is poor). I'm not a lawyer:
  separate-process use is the common reading of GPL, but confirm if licensing matters to you.
- [X] QU-7 May the orchestrator merge checkpoint PRs into the phase branch itself? (owner: Richard Gledhill, needed
  by: Phase 0 start, default if unanswered: yes; only phase-to-main merges need the owner)
- [X] QU-8 Which live and review models? (owner: Richard Gledhill, needed by: end of Phase 0, default if
  unanswered: the candidates with the best `eval-corrections` precision that meet NFR3/NFR5. Candidates: live
  `gemma4:12b`, `qwen3.5:9b`; review `mistral-small` (24B), `gpt-oss:20b`. Check current Ollama tags first.)
- [X] QU-9 May the orchestrator use the `fable` model for a task that Opus could not fix? (owner: Richard
  Gledhill, needed by: Phase 0 start, default if unanswered: no; stop and mark NEEDS YOU instead)

## Delivery

Shipped 2026-12-21. The MVP (Phases 0–2) is on `main`.

| Phase | Merged to main | PRs |
|---|---|---|
| 0: Foundations and spike | 2026-12-19 | #9 (phase), #11 (spike results and decisions; ADR-005) |
| 1: Text tutor | 2026-12-20 | #16 (checkpoints #12–#14) |
| 2: Voice | 2026-12-21 | #26 (checkpoints #18, #19, #20; owner feedback #25; acceptance fixes #27) |

Measured on the owner's PC (RTX 5070 Ti, 16 GB) with `gemma4:12b` for both roles:
- **NFR3:** a median of 1.0 s from releasing the talk button to the spoken reply.
- **NFR4:** 12.9 GB of VRAM used during a session.
- **NFR5:** reviews took 5–12.5 s on sessions of up to 5 minutes. A full 15-minute session was not measured; about 40 s is estimated.
- **NFR6:** 96% matched precision (Phase 1).

Deviations and their approvals are recorded in this spec and in `todo.md`. Later work is in
[`backlog.md`](../../backlog.md) and the Phase 3 list.
