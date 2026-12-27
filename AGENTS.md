# AGENTS.md

This file provides guidance to AI Agents and Claude Code (claude.ai/code) when working with code in this repository.

## What this is

Fehlerheft ("mistake notebook") is a local, private German speaking tutor for A1-B1 learners. The learner holds
short spoken conversations with an AI partner at their level, reviews the mistakes afterwards, and a mistake memory
steers later sessions towards the patterns they get wrong most often. Key guarantees: everything (speech-to-text,
language model, text-to-speech, storage) runs on the learner's own computer and no learner data leaves it (NFR1);
it runs natively on Windows 11 (NFR7); the code is MIT-licensed, so no GPL package is ever imported (ADR-003).
The requirements are in
[docs/development/requirements/speaking-tutor-prd.md](docs/development/requirements/speaking-tutor-prd.md) and the
build plan for the first release (the MVP, shipped 2026-12-21) is archived at [docs/development/plan/archive/2026-12-mvp/SPEC.md](docs/development/plan/archive/2026-12-mvp/SPEC.md).
The desktop UI redesign (Home, Conversation, Review, Patterns, dark mode), **Redo last turn** and a choice of partner
voice, built on top of the MVP and shipped 2026-12-23, are archived at
[docs/development/plan/archive/2026-12-ui-redesign/SPEC.md](docs/development/plan/archive/2026-12-ui-redesign/SPEC.md).
There is no current plan: new work starts with a fresh `docs/development/plan/SPEC.md`.
Full design rationale: [docs/development/architecture/](docs/development/architecture/README.md).
Domain language (turn, session, mistake, pattern, focus pattern, recast, review) is defined in [CONTEXT.md](CONTEXT.md) — use those terms.

**Before assuming a described feature is fully wired, check the current `docs/development/plan/todo.md`** (if there is
one; finished ones are in [docs/development/plan/archive/](docs/development/plan/archive/README.md)) and [docs/development/backlog.md](docs/development/backlog.md) — they track
what's actually implemented vs. still partial or deferred. See
[docs/development/README.md](docs/development/README.md) for the full doc index.

## Development docs location

All development documentation lives under `docs/development/`, which is excluded from the MkDocs site.
These paths override any default paths in skills or commands:

- Constraints: `docs/development/constraints.md` — project-wide; read before writing code; do not weaken it to make a change pass
- Conventions: `docs/development/conventions.md` — the style guide. Don't change `conventions.md` or `constraints.md`
  without asking, and never to make them match code you just wrote. The hook blocks edits to both once they exist;
  describe the change you want in your summary and let the user make or approve it
- Requirements (PRDs, product briefs, user stories) live in `docs/development/requirements/`. Don't edit an existing
  requirements doc without asking. Create a new one only when the user asks.
- Spec: `docs/development/plan/SPEC.md` (not root SPEC.md)
- Plan: `docs/development/plan/plan.md`
- Task list: `docs/development/plan/todo.md`
- SPEC.md is the technical spec for the current work. Link to its source in `requirements/`, and reference
  `conventions.md`, `constraints.md` and `testing/` instead of restating them. Record only what's specific to this work.
- ADRs: `docs/development/adr/`, format `ADR-NNN-title.md`; continue the existing sequence
- When work ships, move `SPEC.md`, `plan.md` and `todo.md` together into
  `docs/development/plan/archive/<YYYY-MM-feature>/`, and update the requirement's Status.
  If `plan/` already has an unfinished plan for different work, stop and ask.
- RFCs: [`docs/development/rfcs/README.md`](docs/development/rfcs/README.md) says which mode the project uses.
  In local mode (the default), each RFC is a `docs/development/rfcs/RFC-NNN-title.md` file copied from
  `RFC-000-template.md` and reviewed in a pull request; a tracker item may link to it but never holds its text.
  In tracker mode, the tracker is the single source of truth: don't create or copy RFCs into
  `docs/development/rfcs/`; refer to the tracker item instead. When an RFC is decided, record it as an ADR and link
  the ADR and the RFC both ways.
- Never write development docs into the MkDocs content under `docs/` outside `development/`
- You may edit and add MkDocs pages (user-facing docs under `docs/`, outside `development/`) and `mkdocs.yml`
  when a change needs it. Add new pages to `nav:` and run `make docs-test` to check the site still builds.
- A hook enforces the development paths and protects `conventions.md` and `constraints.md` (and existing files in
  any directory listed in its `PROTECTED_DIRS`: here, `docs/development/requirements/`). If a write is blocked,
  follow the redirect in the hook's message, or ask the user if the file is protected.
- ID formats: see "Abbreviations and IDs" in docs/development/README.md. Use only the prefixes listed there; add a new prefix to its IDs table before using it.

## Tracking work

This repository is tied only to the `fehlerheft` project (`richard-gledhill/fehlerheft`). Don't link to, reference, or create issues or
pull requests in any other repository, including any cookiecutter-uv fork or template.

- Track work as GitHub issues in this repository. Label each one `issue`, `bugfix` or `rfc` (a request for change,
  discussed before it is built). A spike is an `issue` whose title starts with "Spike:".
- Create, edit, close or move issues and project items only when the user asks.
- A decided `rfc` is recorded as an ADR in `docs/development/adr/`; link the issue and the ADR to each other.
- Reference the issue in commits and PRs (`Closes #N`).

### When a GitHub Project is linked to the repository

No GitHub Project is linked to this repository yet, so skip this section. Once one is created and linked, it is
the user's GitHub project `<project number>`, `fehlerheft`
(`https://github.com/users/richard-gledhill/projects/<project number>`): replace `<project number>` here and below.
Check it is linked with `gh repo view --json projectsV2`; if no project is linked, skip this section.

- **Access.** `gh project` commands need the `project` token scope (`gh auth status` lists it). If it is missing, ask
  the user to run `gh auth refresh -s project`; never handle the token yourself.
- **Don't change the project's setup.** Leave its fields, field options and views alone. Setting a value on an item
  (Status, Iteration, Priority) is fine; adding or renaming a field or option is not.
- **Every new issue goes on the board.** After `gh issue create`, add it with
  `gh project item-add <project number> --owner richard-gledhill --url <issue url> --format json`,
  then set its Status to `Backlog` explicitly with `gh project item-edit` (look up the field and option IDs with
  `gh project field-list <project number> --owner richard-gledhill --format json`). Don't rely on a default status.
- **Built-in workflows are on**: auto-add to project, item added, item closed, auto-close issue, pull request
  linked, pull request merged. Still add each new issue and set `Backlog` yourself (`item-add` returns the existing
  item if auto-add got there first), but leave the rest of the status changes the workflows make to them.
- **Backlog vs sprint.** New issues belong in the backlog: Status `Backlog`, no Iteration, no Priority. The
  "Prioritized backlog" board shows them. "Current iteration" and "Next iteration" are sprint boards filtered to
  `iteration:@current` and `iteration:@next`, so an issue appears there only once the user plans it by setting its
  Iteration. If the user can't see new items, explain the filter; don't set an iteration to make them appear.
- **Planning only when asked.** Setting Iteration, Priority or `Ready` is the user's call, and so is rolling
  unfinished work over to the next iteration. When asked, set Iteration with
  `gh project item-edit --iteration-id` and Priority with `--single-select-option-id`, taking the IDs from
  `gh project field-list <project number> --owner richard-gledhill --format json`.
- **Status follows the work**, for an issue the user has asked you to work on: set `In progress` when you start and
  `In review` when its PR is open. Don't set `Done` by hand: merging a PR with `Closes #N` closes the issue and the
  workflow sets `Done`. After the merge, check the status and fix it only if the workflow didn't.
- **Verify, then report.** `gh project` calls occasionally fail or lag. Retry a failed call, check the result with
  `gh project item-list <project number> --owner richard-gledhill --format json` (an item can take a few seconds to appear), and
  list the issue numbers, labels and status you set.

## Commands

```bash
make install    # uv sync + install pre-commit hooks
make check      # uv lock --locked, pre-commit run -a, mypy, deptry src
make test       # pytest --doctest-modules --cov --cov-report=term-missing
make docs       # mkdocs serve
make docs-test  # mkdocs build -s (fails on any warning)
make build      # build the sdist and wheel into dist/
uv run fehlerheft doctor   # check the local setup (Ollama, TTS server, disk); see README Usage
uv run fehlerheft benchmark   # compare local models with the default ones (needs Ollama and a GPU; see README Usage)
```

Single test / narrower run:

```bash
uv run pytest tests/test_doctor.py -k some_case
```

Tests that need hardware or a running service are marked `gpu`, `ollama` or `tts` and are excluded by default
(`addopts`). The plan's convention (the markers are registered in Phase 0 Checkpoint 2) is to run them on the
owner's machine with `uv run pytest -m gpu` (or `-m ollama`, `-m tts`); the default `make test` never needs a GPU,
Ollama, a microphone or the network.

`tox.ini` runs the same pytest + type-check pass across Python 3.12–3.15; `make check`/`make test` on
your local interpreter are what you want day to day.

## Architecture

Single package `src/fehlerheft` (not a uv workspace), a local FastAPI web app plus a CLI, with every model behind a
seam. Modules are from the MVP SPEC.md §5.1 (archived in `docs/development/plan/archive/2026-12-mvp/`); check `src/fehlerheft/` for what
exists.

```
src/fehlerheft/    # the package (import name and distribution name are both `fehlerheft`)
tests/             # pytest; test files mirror the modules, see conventions.md
docs/              # MkDocs site (user docs); docs/development/ is not published
```

**Names.** The distribution and import name are both `fehlerheft`; the console script is `fehlerheft`
(`fehlerheft.cli:main`). Never import a GPL-licensed package (ADR-003): the Piper TTS engine is GPL, so Fehlerheft
only talks to it over HTTP as a separate process.

Tooling follows the layout: coverage measures `src` (branch coverage, at least 90%), mypy checks `src`, and
`deptry src` checks dependencies. All run through `make check` and `make test`.

### Main flow: turn, edit, review (SPEC.md §5.2)

1. **Turn.** Push-to-talk audio (or a typed turn) goes to the `Transcriber`; the turn is stored with its heard text;
   `tutor` asks the live `ChatModel` for the partner's reply (a recast when enabled); the `Synthesizer` speaks it.
   Each stage's milliseconds are stored on the turn. The partner replies to the heard text, never waiting for edits.
2. **Edit.** The learner may correct any learner turn's text; that only updates the final text the review reads and
   never triggers a new reply. While the session is active, **Redo** instead deletes the last learner turn, every turn
   after it and their audio; it answers 409 while a turn, retry or help request is in flight.
3. **Review.** After the session ends and the learner has made last edits, they start the review: the review model
   (by default the same model as the live one; it is unloaded first only when they differ) analyses every learner
   turn's final text in a background thread and stores proposed mistakes, new patterns and correct uses in one
   transaction; the learner accepts or rejects each mistake (and may change a decision); only accepted mistakes
   update pattern counts, and a pattern is mastered after `mastery_threshold` correct uses since its last accepted
   mistake.
   While the session is active the learner can also have one turn reviewed (only when one model does both roles); the
   review after the session skips it (ADR-008).
4. **Focus.** At the next session start `memory` picks the top unmastered patterns, which `tutor` weaves into the
   live prompt without naming them.

### Modules (SPEC.md §5.1)

Exist now (the MVP's Phases 0 to 2, and the work since):

- **`cli`**: entry point, `argparse` subcommands. Add a command by writing an `_add_<name>` function and listing it
  in `_COMMANDS`.
- **`doctor`**: independent environment checks (Python and platform, Ollama and its models, TTS server, free disk
  space) that take their probes as parameters, so tests use `httpx.MockTransport` and need no network.
- **`config`**: the `Settings` model (`pydantic-settings`), `load_settings()` and `init_config()` behind
  `fehlerheft config`.
- **`store`**: the SQLite schema, migrations and all SQL (`review_state` is the one rule for "to review"); nothing
  else writes SQL.
- **`languages/de`**: data-driven `categories.toml`, `scenarios.toml` (with a `[free_chat]` table) and `voices.toml`
  (the offered partner voices and their licences) and `cues.toml` (emoji for nouns, FR1.6), with loaders that take an
  override folder in the config folder.
  `languages.LEVELS` is the one list of learner levels.
- **`models`**: the `ChatModel` and `Transcriber` seam `Protocol`s with `OllamaChatModel` and
  `FasterWhisperTranscriber`, and the `Synthesizer` seam with `HttpSynthesizer` for the Piper server (`synthesize`
  takes an optional `voice`). The `Transcriber` has `load()` and `unload()` (warm-up and the VRAM handover) and
  `FasterWhisperTranscriber.from_settings` builds it from the `whisper_*` settings; the `eval-stt` and `eval-live`
  commands use it too. See below.
- **`audio`**: session-scoped audio files: `save_upload` (size limit, container sniffing, atomic write),
  `path_for` (name and containment checks), `delete_session_audio` (both folders of a deleted
  session), `finish_session` (deletes the working folder under `cache_dir`, first moving the learner's
  recordings to the data folder if the learner keeps them) and `clean_orphans` (at app start).
- **`review`**: `review_turn` analyses one learner turn (with the partner's turn before it as context) into structured
  `Mistake` records with pattern keys, and may answer "no mistakes"; a category's name as the key, or a known word's
  pattern on another word's correction, is replaced by a pattern for the correct wording. `review_stored_turn` does one
  turn during the session; `review_session` runs every other learner turn and returns the mistakes, new patterns and correct uses that `store.record_review` stores.
- **`memory`**: `top_focus_patterns`, the focus selection by count and recency; read-only logic over `store` (which
  keeps counts and mastery).
- **`prompts/`**: versioned prompt text files, not inline strings.
- **`tutor`**: builds the live prompt from level, scenario and recast setting and the focus patterns `memory` picks,
  runs the partner's opening line and replies, and answers the help commands.
- **`web`**: the FastAPI app (`127.0.0.1` only, Host and Origin checks), Jinja2 templates, one stylesheet with light
  and dark themes, vendored fonts and HTMX behind `fehlerheft serve`. `web.home` (Home and the scenario list by level),
  `web.sessions` (start, typed and voice turns (`POST /sessions/{id}/turns` takes `text` or an `audio` upload; the
  guard checks the size of every multipart request first), turn edits, help, Redo, the Recasts switch, the
  conversation and transcript page), `web.media` (`GET /turns/{id}/audio` replays a turn's audio), `web.reviews`
  (start and retry a review in a background thread, delete or keep recordings, the review by turn, decide on mistakes;
  `turn_reviews` serves the conversation, whose turn review route is in `web.sessions`),
  `web.deletion` (the confirmation page, which asks whether to keep the pattern counts, and deleting a session: audio
  first, then `Store.delete_session`),
  `web.settings_page` (the settings in use, read-only, with their origin from `Settings.origin` and the models' state),
  `web.patterns` (the list and one pattern's detail), `web.marking` (where a mistake is in a sentence),
  `web.cues` (which words of a bubble get an emoji; `render()` hands it to the templates) and
  `web.in_flight` (keeps Redo and deletion apart from unfinished requests). Scripts in `static/`:
  `ptt.js` (push-to-talk and playback), `patterns.js` (filter and search) and `theme.js`.
- **`eval_stt`, `eval_corrections`, `eval_live`**: the Phase 0 spike commands.
- **`benchmark`**: `fehlerheft benchmark` (FR7.4, RFC-005): runs those three `evaluate` functions on synthetic speech
  made by Piper from `languages/de/corrections.toml` and on the learner's private recordings, adds the figures of
  `languages/de/benchmark_baseline.toml` and verdicts against NFR3 to NFR6, and writes `eval/results/` in the data folder.

- **`services`**: starts, checks and stops the Piper server process tree (`tts_command`, `start_tts`, `TtsServer`: a
  Windows job object and a pid file for stale servers), and `Handover` unloads and loads Ollama models and Whisper so
  the live and review models never share VRAM (NFR4): a warm-up at session start, `before_review` and `after_review`
  around the review job, and `loaded_models` (`/api/ps`). `serve` calls them.
- **Voice in `web`**: reply audio, replay, playback speed, spoken help, hiding partner text, push-to-talk, the
  partner voice chosen on Home (saved in `learner_profile.voice`; unset or no longer installed means `tts_voice`) and
  the Timing section (`web.media.timing_summary`; `turn.reply_ms` is posted by `ptt.js`). `serve` builds the
  `FasterWhisperTranscriber` and `HttpSynthesizer`, starts Piper unless `--no-tts` (text-only replies with a banner if
  it fails) and stops it and unloads the live model on exit.

The MVP (Phases 0 to 2) is done; deferred work is in `docs/development/backlog.md` and the archived SPEC.md's Phase 3
list.

### Config resolution

`config` loads the settings. Order of priority, highest first: a command's own option, an environment variable
`FEHLERHEFT_<FIELD>`, `config.toml` in the user config folder (`platformdirs`; a missing file means defaults), the
defaults. A bad value raises `ConfigError`, which `cli.main` reports. Commands take their service URLs, model names,
thinking mode and review threshold from `Settings` when the option is left out. `host` is fixed to `127.0.0.1`
(NFR1). `fehlerheft config` shows the effective settings; `--init [--languages]` writes a commented `config.toml`
and, with `--languages`, copies `categories.toml`, `scenarios.toml`, `voices.toml` and `cues.toml` to `languages/<language>/` in
the config folder, where a file replaces the packaged one of the same name. Models default to `gemma4:12b` for both
roles (ADR-005). Learner data lives in one SQLite file in the user data folder (`database_path`).

### Model seams (ADR-002)

`ChatModel` (LLM), `Transcriber` (STT) and `Synthesizer` (TTS) are `Protocol`s, each with a real adapter
(`OllamaChatModel`, `FasterWhisperTranscriber`, `HttpSynthesizer`) and a scriptable fake in `tests/`. These three are
the only seams; fake them and nothing else. Adapters raise one readable error type for connection and format
failures, and are unit-tested without hardware (`httpx.MockTransport`, injected model objects).

## Conventions

Read [`docs/development/conventions.md`](docs/development/conventions.md) before writing code.

In `SPEC.md`, reference `docs/development/conventions.md` instead of restating code style. Only record
feature-specific deviations.

## Verifying your work

Verify any change to code, tests, config, or dependencies before reporting the task complete.
Docs-only changes and questions don't need the full suite.

### While developing: targeted checks

Run the narrowest check that exercises what you changed, e.g.:
```bash
uv run pytest tests/test_doctor.py -k <test_name>
uv run deptry src
```
These are for fast iteration; they don't replace full verification.

### Before reporting complete: full verification

```bash
make check   # uv lock --locked, pre-commit run -a, mypy, deptry src
make test    # pytest --doctest-modules with coverage
```

- If pre-commit auto-fixes files, review the changes and rerun `make check`.
  If it still isn't clean after two reruns, stop and report.
- If `uv lock --locked` fails because you changed dependencies, run `uv lock` and include the lockfile in your change.

### Rules

- The quality bar, including what never to silence or weaken, is in
  [`docs/development/constraints.md`](docs/development/constraints.md). Fix the code, not the check.
- If you believe a test is wrong, explain why in your final response before changing it.
- If a failure persists that you can't fix, or that existed before your change, or is caused by the
  environment (network, missing tools), stop. Don't report the task as complete. Say what failed and why.

### Final report

List each verification command you ran with pass/fail. For any failure, include the relevant output.
Don't report a command as passing unless you ran it after your last change.
