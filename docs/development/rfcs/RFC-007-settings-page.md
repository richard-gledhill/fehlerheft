---
title: RFC-007 Settings page
status: Implemented
owner: Richard Gledhill
created: 2026-12-27
updated: 2026-12-27
links:                   # leave blank any that don't apply
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-001
  adrs: ADR-005, ADR-011
  supersedes:
  superseded-by:
---

# RFC-007 Settings page

**Reviewers:** Richard Gledhill. **Decided:** 2026-12-27.

## Summary

Add a Settings page, linked from the sidebar, that shows the settings Fehlerheft is running with, first of all the
language models, and whether each model and service is ready. The page is read-only: settings are still changed in
`config.toml`, and the page says how.

## Context

The effective settings can only be seen with `fehlerheft config` in a terminal, and the state of the models only with
`fehlerheft doctor`. The app itself never says which model is answering. RFC-001 left a Settings page for later, and it
is in the [backlog](../backlog.md).

Settings are read once, when `serve` starts. Many are passed to adapters at that point, so a changed value needs a
restart.

## Proposal

`GET /settings` shows these cards:

| Card | Shows |
|------|-------|
| **Language models** | Conversation model, review model ("same model" when equal), thinking, how long it stays loaded, Ollama address. Status of each: ready, loaded now with its GPU memory, not downloaded (with the `ollama pull` command), or Ollama not reachable |
| **Speech to text** | Whisper model, device, compute type, longest recording |
| **Voice** | Partner voice in use, default voice, English voice, each installed or with its download command; Piper address; voice on or off |
| **Learning** | Focus patterns per session, correct uses to master, half-life, review threshold |
| **Your choices** | Level, recasts, keep recordings, playback speed, with links to where they are changed |
| **Files** | Paths of `config.toml`, the database, the recordings and the voices |

- **Origin.** Each setting says "default", "config.toml" or "environment". `config` gets a function for this: an
  environment variable `FEHLERHEFT_<FIELD>` wins, then the keys in the file, else the default.
- **Changed since start.** If `config.toml` is newer than the running app, a note says "Restart Fehlerheft to use
  your changes".
- **Status never blocks the page.** The page is drawn from memory. HTMX then loads `GET /settings/status`, which asks
  Ollama with a short timeout, using `doctor.check_ollama` and `services.loaded_models`. Without JavaScript a
  "Check status" link does the same.
- **How to change.** One line per card names the settings, and the page shows the path to `config.toml` and
  `fehlerheft config --init` if there is no file.
- **Code.** `web.settings_page` with two routes, one template, one sidebar entry. No database change.

## Alternatives considered

| Option | Pros | Cons | Why not |
|--------|------|------|---------|
| Read-only page (proposed) | Small; answers "what is it using?"; cannot break a setup | Changes still need an editor | - |
| Edit every setting in the page | No editor needed | Must write TOML and keep comments, explain environment overrides, restart adapters and handle a model that does not fit in VRAM | Much larger; see Open questions |
| Edit only the models | Covers the likeliest change | Same restart and VRAM questions | A good second step |
| Do nothing | - | The model in use stays hidden | Asked for |

## Risks and trade-offs

- **The page and the CLI drift apart.** Both read `Settings`. A test fails if a field of `Settings` is on no card and
  not on a short list of fields left out on purpose.
- **Status is a snapshot.** It shows the time it was checked.

## Security, privacy and cost

Shows local paths and the `tts_command`, to a page only this computer can open (`127.0.0.1`, Host check). No secrets
exist in the settings today; if FR7.2 adds an API key, it must be masked here. No model is called.

## Testing and rollout

- **Test plan:** origin function (default, file, environment over file), route tests (same and different models, Ollama
  down, model missing, voice off, file changed since start), the every-field test above.
- **Rollout and rollback:** a normal release; no data changes.
- **PRD:** suggest FR7.5 (Should): "The learner should be able to see the settings and models in use in the web
  interface." The owner makes that edit.

## Open questions

- [x] Is read-only enough for the first version? **Answer:** yes. Changing settings in the page is in the
      [backlog](../backlog.md).
- [x] Should the dark mode switch move here from the sidebar, as RFC-001 suggested? **Answer:** no, it is used from every
      page.

## Decision

Accepted on 2026-12-27 by Richard Gledhill: a read-only page, and the dark mode switch stays in the sidebar.
Recorded in [ADR-011](../adr/ADR-011-read-only-settings-page.md).
