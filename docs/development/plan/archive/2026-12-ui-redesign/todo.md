# To do: Desktop UI redesign, redo and partner voice

Task list for [`plan.md`](plan.md). Tick a task when its check passes and its pull request is merged into
`feat/ui-redesign`. Every checkpoint also passes `make check` and `make test`.

## Checkpoint 1: Shell and store reads (`feat/ui-shell`)

- [x] Task 1: Store reads and the review state (SPEC §3; FR3, FR4). Check: store tests, including no accepted mistakes, more than five sessions, and a rejected mistake.
- [x] Task 2: Vendored fonts and licences (NFR2). Check: files in the wheel; no external URL in templates, CSS or scripts.
- [x] Task 3: Tokens, components, `#shell`, all icons, the pattern example partial and dark mode (NFR7, FR9). Check: route tests for the sidebar and badge; browser check in both themes; contrast of token pairs computed.

## Checkpoint 2: Home (`feat/ui-home`)

- [x] Task 1: Home screen (SPEC §4 Home; FR1.2, FR1.3, FR2.2, FR3.3, FR4.1). Check: route tests for the scenario list by level, kept and replaced selection, banner with none, one and several sessions, every session status.

## Checkpoint 3: Conversation (`feat/ui-conversation`)

- [x] Task 1: Layout, bubbles, composer and side panel, active and ended states (SPEC §4; FR1 to FR1.5, FR2, FR2.1). Check: route tests for each session status.
- [x] Task 2: `ptt.js` playback buttons, progress and elapsed time (FR1.1, FR1.5, NFR3). Check: browser check of record, replay, pause, refused autoplay and Space.
- [x] Task 3: Recasts switch route (FR3.3). Check: the next prompt changes.

## Checkpoint 4: Redo last turn (`feat/redo-last-turn`, #22)

- [x] Task 1: Store delete and audio file delete (FR2). Check: a reused id has no old audio, in the browser too; only while active.
- [x] Task 2: Route, in-flight guard and button (FR2, NFR3). Check: 409 during a reply, its speech and help; typed draft returns.

## Checkpoint 5: Review (`feat/ui-review`, #24)

- [x] Task 1: Grouped cards, recurring chip and tiles (FR3, FR3.2). Check: two mistakes in one turn show the sentence group once; recurring only after an earlier accepted mistake.
- [x] Task 2: OOB refresh, Finish review, side panel and other review states (FR3.2, FR4.1). Check: the last decision enables Finish; changing a decision updates the preview.

## Checkpoint 6: Patterns (`feat/ui-patterns`)

- [x] Task 1: Table, bar chart, labels, filter and search (FR4, FR4.2). Check: route tests; browser check of filter with search.
- [x] Task 2: Detail panel (FR4). Check: fragment, full page, unknown key, key needing URL encoding.

## Checkpoint 7: Partner voice (`feat/partner-voice`, #23)

- [x] Task 1: `voices.toml` from the licence check done before Checkpoint 1 (FR7, FR7.3). Check: loader tests; licence source recorded.
- [x] Task 2: Migration, `Synthesizer` voice, Home choice and `doctor` (FR7). Check: old database migrates; missing voice falls back; `tts` test for a second voice.

## Checkpoint 8: Wrap-up (`docs/ui-redesign-wrap-up`)

- [x] Task 1: User docs, `AGENTS.md`, `README.md`, `CONTEXT.md`, `architecture/README.md`, backlog. Check: `make docs-test`.
- [x] Task 2: `acceptance-verifier` over SPEC §6. Check: READY FOR OWNER.
- [x] Task 3: **NEEDS YOU** — download the second voice (command in the final pull request), then hold one voice session in Edge and one in Firefox: speak, replay, redo a turn, end, edit, review, finish. Pass: every step works and both themes read well. The owner confirmed the Edge and Firefox sessions on 2026-12-24, after #41 was merged.
