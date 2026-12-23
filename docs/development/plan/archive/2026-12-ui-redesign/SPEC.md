---
title: Desktop UI redesign, redo and partner voice
status: Done                # Draft | Accepted | Done | Superseded
owner: Richard Gledhill
created: 2026-12-23
updated: 2026-12-24
links:
  issue: "#30, #24, #22, #23"
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-001
  adrs: ADR-001, ADR-002, ADR-003, ADR-006
  supersedes:
  superseded-by:
---

# SPEC: Desktop UI redesign, redo and partner voice

Builds [RFC-001](../../../rfcs/RFC-001-desktop-ui-redesign.md) (#30, which resolves #24), **Redo last turn** (#22) and a
choice of partner voice (#23). RFC-001 is the design source: this spec does not restate it, and records only what the
RFC leaves open. Where the two differ, this spec wins. Requirements are cited as `FR…`/`NFR…` from
[`speaking-tutor-prd.md`](../../../requirements/speaking-tutor-prd.md). Style, gates and tests:
[`conventions.md`](../../../conventions.md), [`constraints.md`](../../../constraints.md).

Abbreviations: user interface (UI), text-to-speech (TTS), out-of-band (OOB, an HTMX swap of a second element).

## 1. Scope

**In:** RFC-001's first pass; one action that deletes the last exchange; a remembered voice choice.

**Out:** everything under RFC-001 "Not in the first pass" except Re-record (built here as Redo); a fully corrected
sentence per turn (#24's open question); a voice per scenario; downloading voices from the app; #15, #17 and #21.

## 2. Behaviour every screen keeps

- Every current feature stays reachable: retry of a failed partner line, the Timing section, help text and help
  audio, the 700 ms opening-line delay, `reply_ms` measurement, "Heard:" when it differs from the final text, the
  voice-off notice, the running-review notice, "Continue your session", review failure and retry.
- Forms still work without JavaScript wherever they do today. HTMX contracts stay: `HX-Request` fragments,
  `X-Fragment`, `HX-Retarget`, `HX-Push-Url` and `HX-Redirect`. Starting a session through HTMX swaps the page in
  without a full load, so the opening line may autoplay.
- An existing test may change only where it asserts markup or wording this spec replaces. Its behavioural assertion
  stays. Nothing else in a test is removed or loosened.
- `ptt.js` replaces `#conversation` with `outerHTML` and ignores OOB elements, so everything that changes with a turn
  (Redo, Timing, pending retry) stays inside `#conversation`.
- Nothing is loaded from the network (NFR1, NFR2): no external URL in templates, CSS or scripts.
- Icons are `aria-hidden`; an icon-only button has an `aria-label`. Switches are real checkboxes, segmented controls
  and scenario cards are real radio inputs. Focus is always visible. `prefers-reduced-motion` is respected.

## 3. Shell and shared parts

- `base.html` wraps everything that differs between pages (sidebar, notices, `#flash`, `main`) in one `#shell`
  element, and has a block to leave out the sidebar. The start form targets and selects `#shell`, so the swap to
  Conversation drops the sidebar. Nothing page-specific goes on `<body>`. (Two tests assert `main` today.)
- `render()` in `web.common` gives every page the to-review count for the Home badge. Error pages bypass it: they
  show the sidebar without a badge and never query the store.
- `_icons.html` holds every icon the screens need, and `_pattern_example.html` the "original → corrected" pair used by
  Home, Conversation and Patterns.
- `static/style.css` has one commented section per part: tokens, base, components, shell, home, conversation, review,
  patterns. Components (`.card`, `.chip`, `.btn`, `.switch`, `.segmented`, `.bubble`, `.tile`, `.banner`, `.table`)
  are defined with the shell. A screen adds rules only to its own section.
- `static/theme.js` holds the theme switch. The few lines that apply a stored theme are inline in `<head>`. Every
  control that toggles the theme is kept in step, including after an HTMX swap. Blocked `localStorage` must not
  break the page.
- Fonts: the latin `woff2` files of `@fontsource-variable/inter` and `@fontsource-variable/space-grotesk` with both
  licence texts; version, source and SHA-256 go in `static/README.md`. They must be in the built wheel.

### Store reads (no schema change)

All in `store`, each one query, not one per row:

| Read | Used by |
|---|---|
| Accepted and proposed mistake counts for every session | Home table, review state, badge |
| Latest accepted mistake for each of several pattern keys | Home, Conversation, Patterns |
| Accepted mistakes per pattern in each of the last five reviewed sessions with every mistake decided | Patterns bar chart |
| Pattern keys with an accepted mistake in a session started before a given one | "Recurring" chip |
| A pattern's accepted mistakes with session id and the turn's final text, newest first | Pattern detail |

**Review state** is one function used by Home, the badge and the review page: `active`, `reviewing`, `to_review` or
`reviewed`, by RFC-001's rule. An active or reviewing session is not "to review".

## 4. Screens

### Home
- Changing the level swaps the scenario list with an HTMX GET. The chosen scenario is kept if it is offered at the
  new level, otherwise the first offered one is selected. The control sits inside the start form, so it must not
  inherit the form's attributes: `hx-select="unset"` and its own `hx-sync` with `replace`. Leave `POST /sessions` as
  lenient as today. Without JavaScript, a `<noscript>` button reloads Home for the chosen level (`GET /?level=…`).
- "Recent sessions" lists every session, newest first, in a scrolling table, because no other page links to them.
- The banner covers one session or several. An `ended` session links to its transcript, others to the review.
- The greeting follows the computer's local time. Dates are shown in local time; the store stays in UTC.

### Conversation
- **End & review** posts to the existing end route. It does not start the review: FR2 lets the learner correct
  transcripts first. The ended page shows the transcript with editable learner turns, says why, and has a primary
  **Start review**. `review_failed` offers the retry, `reviewed` links to the review.
- While active, **Fix transcript** opens the edit form inline (`<details>` or equivalent, keyboard operable).
- The × leaves to Home without ending the session, and its label says so.
- Elapsed time counts from `started_at` in the browser and is not announced by screen readers.
- Audio elements stay in the page without native controls; `ptt.js` drives them. Buttons are **Replay** or **My
  recording**, and become **Pause** while playing. A playing partner reply shows progress. "Play" still appears when
  the browser refuses autoplay.
- A swap scrolls to the newest turn. The transcript scrolls under the docked composer, never behind it.
- Space must keep working for push-to-talk wherever it does today, and must still belong to a focused control.
- The **Recasts** switch posts to a new route that saves `recasts_enabled`; the partner's next reply uses it
  (`_answer` already reads the profile each time).
- "Steering toward" lists `session_focus` with an example. Describing patterns here is for the learner; the partner's
  prompt is unchanged (FR4.1).

### Redo last turn (#22)
- Shown while the session is active and has a learner turn (hidden without JavaScript, which it needs to ask first).
  It deletes the last learner turn and every turn after it. The learner then records or types again; a typed turn's
  text returns as the draft.
- It asks for confirmation in the browser, because the deletion cannot be undone.
- One store transaction, allowed only while `active`; a session with no learner turn answers 409.
- **Turn ids can be reused** by SQLite after a delete, and reply files are named by turn id. So Redo also deletes the
  recording, the reply and its `-slow` and `-simpler` variants. Browsers replay cached audio for an unchanged URL
  despite `no-cache`, so every audio URL also carries a value from the turn's `created_at`, variants included.
- If a file cannot be deleted (Windows, still open), the deletion of the turns stands and is logged, and a cached
  `-slow` file is reused only if it is newer than its turn.
- **In-flight work:** a turn, retry or help request counts as in flight for its session from start to end,
  transcription included. Those may overlap each other as today. Redo answers 409 while any is in flight, and none
  can start during a Redo. The Redo button is disabled while recording or uploading. This in-process guard is enough,
  because one server process owns the database.
- The review never sees deleted turns. No count changes: mistakes exist only after a review.

### Review (#24)
- One group per learner turn with its sentence once, then a card per mistake with its own decision (FR3.2). Turns
  with no mistakes are not shown. "You said" and "Correct" follow RFC-001; when a span cannot be found in the
  sentence, show the whole sentence and the span separately, as today.
- **Recurring** means the learner accepted a mistake of that pattern in an earlier session. The review inserts new
  patterns before the page is shown, so "the pattern exists" cannot be the test.
- Tiles, **Finish review** and the side panel are inside `#review`, so the polling swap brings them in.
- A decision also refreshes, OOB: the tiles, **Finish review** and "Your next conversation". The response to
  `PATCH /mistakes/{id}` still has the card as its main content.
- **Finish review** is a link to Home when nothing is `proposed`, otherwise a disabled button with the reason as
  text. A session with no mistakes can be finished at once.

### Patterns
- **Times right** moves to the detail panel. Category chip counts are accepted mistakes per category (FR4), from
  `category_counts`.
- The filter by category and the search run in the browser on the rendered rows and combine. Without JavaScript all
  rows show.
- A row's detail opens with an HTMX GET at its own URL, which also works as a full page. An unknown key answers 404.
  Pattern keys are URL-encoded.
- Focus labels come from `memory.top_focus_patterns`.

## 5. Partner voice (#23)

- **Offered voices are data:** `languages/de/voices.toml` with voice name, label and `male` or `female`, loaded like
  the other language files with the same override folder. At least one of each. Only voices whose licence suits an MIT
  project (ADR-003, PRD Constraints); the licence and its source are recorded in the file. Checked on 2026-12-23: the
  two offered are `de_DE-thorsten-high` (male) and `de_DE-kerstin-medium` (female). Each model card gives CC0 for its
  German dataset, and each voice was finetuned from an English base voice whose terms are recorded in the file
  (Fehlerheft ships neither voice). `pavoque` is non-commercial, and the M-AILABS voices state no licence on their
  cards. `kerstin-medium` needs Piper 1.5 or newer, so `doctor` and the Home hint say so when the installed Piper is
  older.
- **Installed** means `<voice>.onnx` and `<voice>.onnx.json` exist in `voice_dir`. Home shows the installed voices
  plus `tts_voice`, and says how to add another. With one voice there is no choice to show.
- The choice is a nullable `voice` column on `learner_profile` (one migration), saved at session start like the
  level. NULL, or a voice no longer installed, means `tts_voice`; choosing `tts_voice` stores NULL, so a later config
  change still takes effect. A posted voice that is not installed answers 422.
- `Synthesizer.synthesize` takes an optional `voice` (ADR-002): the adapter sends it in the request it already makes.
  Replies and spoken help use the session's voice.
- `doctor` reports a missing offered voice as information with its download command, never as a failure. It still
  fails when `tts_voice` is missing.
- Verify against the installed Piper server that one process serves a second voice by name.
  Piper silently uses its default voice for an unknown name, so the `tts` test must show that the audio differs from
  the default voice's.

## 6. Exit conditions

- `make check`, `make test` and `make docs-test` pass; every section above has a test where a route or the store can
  show it.
- Each screen checked in a browser in light and dark, at 1440 px and 375 px, against a temporary database.
- `docs/how-to-use.md`, `README.md`, `AGENTS.md`, `CONTEXT.md`, `architecture/README.md` and the backlog match what was built.
- **NEEDS YOU:** one real voice session in Edge and Firefox with a second voice installed.
