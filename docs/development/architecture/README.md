# Architecture

The system overview, diagrams (for example C4) and the data model. Start with `overview.md` when it exists.

User-facing architecture explanations belong in the published MkDocs docs, not here.

There is no `overview.md` yet. The module list and the turn, edit, review flow are in
[AGENTS.md](../../../AGENTS.md#architecture); the decisions behind them are in [adr/](../adr/README.md).

## Screens

Server-rendered Jinja2 pages with HTMX swaps ([ADR-006](../adr/ADR-006-desktop-ui-with-css-tokens.md)). Home,
Review and Patterns share a sidebar; the conversation has its own header and side panel.

| Screen | Page routes | Module |
|---|---|---|
| Home | `GET /` (and `GET /scenarios` for the list by level) | `web.home` |
| Conversation and transcript | `GET /sessions/{id}` | `web.sessions` |
| Review | `GET /sessions/{id}/review` | `web.reviews` |
| Patterns | `GET /patterns`, `GET /patterns/{key}` | `web.patterns` |

In the conversation, everything a turn changes is inside `#conversation`, which is swapped as one piece. **Redo**
(`POST /sessions/{id}/redo`) deletes the last learner turn and what follows in one transaction, then the audio files.
SQLite may reuse a deleted turn's id, so audio URLs and edit forms also carry the turn's creation stamp.

## Data model notes

The schema and its migrations are in `store`. `learner_profile` is one row: `level`, `recasts_enabled`, `keep_audio`,
`playback_speed` and `voice` (nullable; NULL means the `tts_voice` setting). `Synthesizer.synthesize` takes that voice
as an optional argument, and one Piper server speaks any installed voice by name.
