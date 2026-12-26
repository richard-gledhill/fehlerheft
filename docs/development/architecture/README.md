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

A learner turn can be reviewed while the session runs
([ADR-008](../adr/ADR-008-review-a-turn-on-request.md)): `POST /sessions/{id}/turns/{turn_id}/review` runs
`review.review_stored_turn` with `live_keep_alive` and `Store.record_turn_review` stores the result. It is offered
only when one model does both roles, and counts as in flight. The review after the session skips such turns.

## Data model notes

The schema and its migrations are in `store`. A turn reviewed during its session has
`reviewed_at` and `correct_uses` (a JSON list of focus pattern keys, turned into `pattern_use` rows by the session's
review); changing its text or removing it with Redo also removes its mistakes. `learner_profile` is one row: `level`, `recasts_enabled`, `keep_audio`,
`playback_speed` and `voice` (nullable; NULL means the `tts_voice` setting). `Synthesizer.synthesize` takes that voice
as an optional argument, and one Piper server speaks any installed voice by name. The partner marks English
words with `[en]...[/en]`; `turn.text_final` keeps the markers in the database, `Store` strips them from what it returns
as `text_final`, and `speech.speak` says those parts with `english_voice`.
