# How to use

This guide is for anyone working on Fehlerheft.
Follow [Getting started](#getting-started) once to set up your environment. Use [Common tasks](#common-tasks) when
you need to do something specific, [Reference](#reference) to look something up, and
[How it fits together](#how-it-fits-together) for the background.

## Getting started

### Requirements

- Python 3.12 or later. `.python-version` pins development to 3.12, the minimum supported version, so `uv sync` and
  `uv run` use it (uv downloads it if it isn't installed).
- [uv](https://docs.astral.sh/uv/getting-started/installation/)
- [Git](https://git-scm.com/)
- `make` to run the shortcuts in this guide. Windows doesn't ship it; install it with `winget install ezwinports.make`
  (or `choco install make`, `scoop install make`), then open a new terminal. Without it, run the commands each target
  wraps (see the `Makefile`).

### Setting up your environment

1. Clone the repository and change into it.
2. Install the environment and the pre-commit hooks:

    ```bash
    make install
    ```

3. Check that everything works:

    ```bash
    make check
    make test
    ```

Both commands should finish without errors. You're ready to make changes.

## Common tasks

### Check your changes

```bash
make check
```

This checks that `uv.lock` matches `pyproject.toml`, runs the pre-commit hooks (formatting, linting and file
hygiene), then mypy and deptry.

- If pre-commit fixes files, review the changes and run `make check` again.
- `make check` only sees files Git tracks. Run `git add -N <file>` on a new file first, or it goes unchecked.
- If `uv lock --locked` fails after you changed dependencies, run `uv lock` and commit `uv.lock` with your change.

### Run the tests

```bash
make test
```

This runs pytest, including doctests, and prints a coverage report. It fails if branch coverage is under 90%
(`fail_under` in `pyproject.toml`); CI and tox run the same command. To run a single test or a narrower selection:

```bash
uv run python -m pytest tests/test_foo.py -k some_case
```

To run the tests across every supported Python version (3.12 to 3.15), run `uv run tox`.

### Configure Fehlerheft with `config`

```bash
uv run fehlerheft config                         # show the effective settings and where the files are
uv run fehlerheft config --init                  # write a commented config.toml to edit
uv run fehlerheft config --init --languages      # also copy the category, scenario, voice and cue files to edit
```

`fehlerheft config` prints the config file path (and whether it exists), the language override folder, the data
folder, and every effective setting. `--init` writes a `config.toml` in which every setting is commented out at its
default; it never overwrites a file that exists, and says so when there is nothing to write. `--languages` (only with
`--init`) also copies the packaged `categories.toml`, `scenarios.toml`, `voices.toml` and `cues.toml` for editing.

The config file is `config.toml` in the user config folder (on Windows
`%LOCALAPPDATA%\fehlerheft\config.toml`, found with `platformdirs`; `fehlerheft config` prints the exact path). A
missing file means all defaults. A setting is taken from, in order of priority: the command line (where the command has
the option), the environment variable `FEHLERHEFT_<FIELD>` (for example `FEHLERHEFT_LIVE_MODEL=qwen3.5:9b`), the
file, the default. An invalid value is reported with the setting's name and the command stops.

| Field | Default | Meaning |
|---|---|---|
| `ollama_url` | `http://127.0.0.1:11434` | Where Ollama is listening. Must be `127.0.0.1` or `localhost`, so your conversations stay on this computer. |
| `live_model` | `gemma4:12b` | The conversation partner's model. |
| `review_model` | `gemma4:12b` | The model that reviews a finished session. |
| `think` | `false` | Thinking mode for both models: `false`, `true`, or a level (`"low"`, `"medium"`, `"high"`). |
| `live_keep_alive` | `30m` | How long Ollama keeps the live model loaded after a call (a duration with a unit, such as `30m` or `1h`, or the number `-1` for always; in `config.toml` write `live_keep_alive = -1` without quotes), so a long pause in a session does not unload it. |
| `review_threshold` | `0.7` | Minimum confidence (0 to 1) for a proposed mistake to be shown. |
| `focus_count` | `3` | Focus patterns given to each session. |
| `mastery_threshold` | `3` | Correct uses since the last mistake that master a pattern. |
| `recency_half_life_days` | `14` | Half-life, in days, of a mistake's weight when ranking focus patterns. |
| `port` | `8765` | Port of the local web server. |
| `database_path` | the user data folder | The SQLite file with your sessions and mistakes. |
| `language` | `de` | Target language, a folder name under `languages/`. |
| `whisper_model` | `large-v3-turbo` | The faster-whisper model that turns your speech into text (downloaded on first use). |
| `whisper_device` | `cuda` | `cuda` (NVIDIA GPU) or `cpu`. Use `cpu` where there is no NVIDIA GPU; it is slower. |
| `whisper_compute_type` | `float16` | The CTranslate2 compute type, for example `float16` on a GPU or `int8` on a CPU. |
| `max_recording_seconds` | `60` | The longest push-to-talk recording, 5 to 300 seconds; the browser stops it by itself. |
| `tts_url` | `http://127.0.0.1:5000` | Where the Piper text-to-speech server listens; the host must be `127.0.0.1` or `localhost`. |
| `tts_voice` | `de_DE-thorsten-high` | The default Piper voice (the files are `<tts_voice>.onnx` and `<tts_voice>.onnx.json` in `voice_dir`); Home can [choose another](#choose-the-partners-voice). |
| `english_voice` | `en_GB-cori-high` | The Piper voice for [English words the partner says](#hear-english-words-in-an-english-voice). |
| `voice_dir` | `voices` in the user data folder | The folder holding the voice files. |
| `tts_command` | none | A command (a list of arguments) that starts the Piper server, replacing the default. |
| `tts_start_timeout_s` | `30` | Seconds to wait for a started Piper server to answer. |
| `cache_dir` | the user cache folder | Where recordings wait until the review starts (in its `audio` folder). Safe to delete. |

The server always binds to `127.0.0.1` (nothing is reachable from the network), so `host` is not changeable: any other
value is rejected. The model defaults, `gemma4:12b` for both roles with thinking off, come from the Phase 0
measurements ([ADR-005](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/development/adr/ADR-005-live-and-review-models.md)).
`doctor`, `eval-stt`, `eval-live` and `eval-corrections` use these settings for any option you leave out
(`eval-stt` and `eval-live` build their speech-to-text model from the `whisper_*` settings).

### Edit the mistake categories, conversation scenarios, voices and word pictures

The categories (what kinds of mistake the review files), the scenarios (what the partner role-plays), the voices
(what Home offers) and the word pictures (the "Word pictures" switch) are TOML data, not code. Run `fehlerheft config --init --languages` to copy the packaged
`categories.toml`, `scenarios.toml`, `voices.toml` and `cues.toml` into
`languages/<language>/` in the config folder (for German, `languages/de/`), then edit the copies. A file there
replaces the packaged file of the same name; delete it to go back to the packaged one. A copy does not follow later
updates to the packaged file.

- `categories.toml`: one `[[categories]]` table each with `key`, `name` and `description`. The `key` is stored with every
  mistake, so never rename one you have used; the description tells the review model what belongs in the category.
- `scenarios.toml`: a `[free_chat]` table with `title`, `setting`, `role` and `levels`: the partner's setup when you pick
  no scenario (free chat has no key). Then one `[[scenarios]]` table each with `key`, `title`, `setting` (German, given
  to the partner), `role` (German) and `levels` (any of `"A1"`, `"A2"`, `"B1"`). The `key` is stored with each
  session, so don't rename it. The order in the file is the order shown.
- `voices.toml`: one `[[voices]]` table each with `name` (the Piper voice name), `label`, `gender` (`"male"` or
  `"female"`), `licence`, `source` (where you read the licence) and, if the voice needs a newer Piper, `min_piper`.
  Keep at least one male and one female voice.
- `cues.toml`: one `[[cues]]` table each with `emoji` and `words`, every written form of a noun that should get the
  picture (`["Apfel", "Apfels", "Äpfel", "Äpfeln"]`). Words match whole and case-sensitively, so a compound such as
  "Apfelsaft" needs its own entry, and no word may be listed twice. If this file is invalid, the conversation is shown
  without pictures and the problem is logged.

A file that is not valid TOML, or has a missing field, an unknown level or a repeated key, is reported with its path
and the problem.

### Start the web app with `serve`

```bash
uv run fehlerheft serve [--no-browser] [--no-tts]
```

`serve` starts everything a session needs and opens the app in your browser unless you pass `--no-browser`:

- **The web app** on `127.0.0.1` at the configured `port` (default 8765). It never listens on the network, and it
  refuses requests that did not come from its own address.
- **Ollama is only checked.** It runs as its own app, so `serve` does not start it. If it is not reachable, or the
  live model is not pulled, `serve` prints what to fix and carries on; replies then fail with a readable message
  until Ollama is up (`fehlerheft doctor` checks this too).
- **Piper, the voice server.** If a server already answers at `tts_url`, `serve` uses it and leaves it running when
  you stop. Otherwise it starts Piper itself and stops it again when you stop `serve`.
- **Text only, if the voice cannot start.** If Piper cannot start (not installed, the voice file is missing, or it
  does not answer within `tts_start_timeout_s`), `serve` prints the reason and carries on. The app then shows
  "Voice is off: replies are shown as text only." and you can still type or speak your turns and read the replies.
  Run `fehlerheft doctor` for the fix.
- **`--no-tts`** does the same on purpose: `serve` does not start or use a voice server, and replies are text only.
  Use it when you do not want the voice, or to save the memory Piper uses.

Stop it with Ctrl+C. On the way out `serve` stops the Piper server it started (the whole process tree, and its
`tts.pid` file in the cache folder is removed) and asks Ollama to unload the live model, which frees GPU memory.
If `serve` was killed without stopping Piper, the next `serve` finds and stops that stale server first.

If Fehlerheft is already running, a second `serve` prints "Fehlerheft is already running at http://127.0.0.1:8765/"
and exits without starting or stopping anything, so it never touches the first run's Piper server. A Piper server is
treated as stale only when the `serve` that started it has ended.

### Install Piper and the Thorsten voice

The partner's voice is [Piper](https://github.com/OHF-Voice/piper1-gpl) with the German Thorsten voice. Piper is
GPL-licensed, so Fehlerheft never imports it; it runs as its own server process and Fehlerheft talks to it over HTTP
on `127.0.0.1`. Install it as a uv tool, then download the voice into `voice_dir` (by default the `voices` folder in
the user data folder; `fehlerheft config` shows it):

```bash
uv tool install "piper-tts[http]"
uv tool run --from "piper-tts[http]" python -m piper_tts.download_voices de_DE-thorsten-high --download-dir "<voice_dir>"
```

`fehlerheft doctor` checks both and prints the download command with your own `voice_dir` filled in if the voice
file is missing.

### Choose the partner's voice

[Home](#start-a-session-on-home) offers two German voices: Thorsten (male, `de_DE-thorsten-high`, the default) and Kerstin
(female, `de_DE-kerstin-medium`, which needs Piper 1.5 or newer). Both German datasets are CC0, and both voices were
finetuned from an English voice (details in `voices.toml`); Kerstin's base uses the Hi-Fi Multi-Speaker English TTS
Dataset by NVIDIA Corporation (<https://www.openslr.org/109/>, CC BY 4.0, voice of Cori Samuel). A voice is
offered when its two files, `<voice>.onnx` and `<voice>.onnx.json`, are in `voice_dir`. To add Kerstin:

```bash
uv tool run --from "piper-tts[http]" python -m piper_tts.download_voices de_DE-kerstin-medium --download-dir "<voice_dir>"
```

Reload Home; a new voice needs no restart. A Piper upgrade does: stop Fehlerheft, run
`uv tool upgrade piper-tts`, then start it again. With one voice installed, Home shows "Partner voice: <name>" instead of a
choice. "Add another voice" holds the download command for each offered voice that is not installed. Your choice is saved when you start a session and used for everything the partner
says, including "Repeat more slowly" and "Say it more simply". Choosing the voice named by `tts_voice` means "follow
the setting", and so does a voice you have since removed. If you set `tts_command` or run your own Piper server, it
must be able to find the second voice (`--data-dir`): Piper answers a voice it cannot find with its default voice and
reports no error. `fehlerheft serve` starts and stops the Piper server for you (see
[Start the web app with `serve`](#start-the-web-app-with-serve)), so you do not run it yourself.

### Hear English words in an English voice

If you ask the partner what a word means in English ("Was heißt Rechnung auf Englisch?"), it answers with the English
word. A German voice says that word with a German accent, so install an English voice too:

```bash
uv tool run --from "piper-tts[http]" python -m piper_tts.download_voices en_GB-cori-high --download-dir "<voice_dir>"
```

The voice, Cori, is in the public domain. It needs no restart. The partner still speaks German with the voice you chose,
and only the English part changes. Without it, the partner's voice says the English as well. Set `english_voice` to use
another one; it needs the same audio format as the partner's voice (22,050 Hz, as the medium and high Piper voices have).
"Explain in English" stays text only.

### Start a session on Home

"Home" is the first page. The sidebar holds "Home", "Patterns", the [Dark mode](#dark-mode) switch and the note
"Runs on this computer". A number beside "Home" counts the sessions still to review.

Above the form, Home says what needs attention:

- **A session is in progress.** Only one session can be active at a time. Press "Continue your session".
- **A session is waiting for review** (or several are). "Review session N" opens the newest of them: its transcript
  if the review has not been started, otherwise its review page. Its mistakes don't shape your next conversations
  until you review it.
- **A review is running.** You can't start a new session or [delete one](#delete-a-session) until it has finished.

Under "New conversation", choose:

- **Your level:** A1, A2 or B1.
- **Scenario:** one of the cards, free chat first. Scenarios for other levels are listed under "Not offered at ..."
  and can't be chosen. Without JavaScript, press "Show scenarios for this level" after changing the level.
- **Partner voice:** shown as a choice when [more than one voice](#choose-the-partners-voice) is available.
- **Recasts:** the partner repeats your sentence back correctly, without stopping the chat. On by default.
- **Keep my recordings after review:** see [Keep or delete your recordings](#keep-or-delete-your-recordings).

Press "Start speaking". The partner opens the conversation in German at your level, in character for the scenario,
and speaks the opening line. While a session is active the button reads "Continue session".

Home also shows your current "Focus patterns", each with your latest example and how often you got it wrong, and
"Open all patterns". "Recent sessions" lists every session, newest first, with its date, scenario, level, accepted
mistakes (a dash until it is reviewed) and status: "Active", "Reviewing", "To review" or "Reviewed". A session is
"To review" until it has been reviewed and every proposed mistake accepted or rejected. Its number opens the
transcript while it is active or ended, and the review page afterwards. "Delete" [deletes the session](#delete-a-session).

#### Delete a session

"Delete" beside a session under "Recent sessions" opens a page which shows its number, date, scenario and number of
turns, and whether it has recordings. Press "Delete session" to delete it, or "Cancel" to go back to Home.
**This cannot be undone.** It works without JavaScript.

Deleting removes the session's conversation, its mistakes and its recordings, including those you chose to keep. If the
session added accepted mistakes or correct uses to your patterns, the page asks what to do with them:

- **Keep the counts.** "Times wrong", "Times right" and "Mastered" stay as they are and still steer your next
  conversations. The patterns lose their examples from this session; one with no other example shows its rule and a
  correct example instead. "Last 5 reviews" covers only the sessions you
  still have.
- **Remove the counts.** Every pattern the session touched is counted again as if the session had never happened, so a
  pattern may lose or gain "Mastered", and a pattern found in no other session is removed.

Either way, a pattern that stays keeps its correct example, which may be a corrected sentence of yours from the deleted
session.

An active session has no "Delete" link: end it first. While a review is running, no session has one, because the review
may be using a pattern which only the session you delete has: wait for it to finish. If one of its
recordings is in use (for example still playing in another tab, on Windows), the session is not deleted and stays in the
list; try again. Copies of the database which you made yourself are not changed, and the database file may hold the
deleted text until the space is used again.

### Hold a conversation

The conversation page has no sidebar. Its header shows the scenario, the session number and level, the time in the
session, a dark mode button and "End & review". The "×" goes to Home and leaves the session open. Beside the
conversation, "Steering toward" lists this session's focus patterns (the partner does not name them) and "Listening"
holds the listening settings.

1. **Speak your turns.** Hold the mic button (its accessible name is "Hold to talk"), or hold Space, while you speak,
   and let go to send. The first time, your browser asks to use the microphone: allow it for this page
   (`http://127.0.0.1` counts as a secure page, so the browser offers the choice). Your recording is turned into text
   on your computer, and the partner answers the text it heard. A press shorter than a third of a second is ignored,
   and a recording stops by itself after `max_recording_seconds`. If the microphone is blocked or unavailable, a
   message says so. Space belongs to a text field or another control while that has the focus.
2. **Or type.** Write German in the "Type instead of speaking…" box and press Enter or the send button. If the model
   fails or times out, your turn is kept and an error is shown: press "Try again" to ask for the answer again (the
   same button appears if the opening line failed).
3. **Fix what was heard.** Under one of your turns, "Fix transcript" opens "The text the review will read". Correct
   it to what you actually said and press "Save". The bubble then also shows "Heard: ..." with what the computer first
   heard. An edit never changes the conversation or triggers a new reply: it only changes what the review reads.
4. **Play audio.** The newest partner reply plays by itself, with a progress bar. "Replay" plays a reply again and
   "My recording" plays your own spoken turn; both read "Pause" while playing, and only one thing plays at a time.
   If your browser refuses to play a reply by itself, the button reads "Play": press it. A typed turn has no audio.
   If the voice fails, the text is kept and a message says so.
5. **Set up your listening.** "Playback speed" (0.5 to 1.5 times, default 0.8) changes only how fast the audio plays
   and is remembered. Turn "Show partner text" off to practise listening: each reply then has a "Show text" button.
   "Recasts" turns recasts on or off from the partner's next reply. Turn "Word pictures" on to see a small picture
   after some common nouns in the conversation (for example ☕ after "Kaffee"). It is off until you turn it on, is
   remembered by the browser, and takes its words from [a list you can edit](#edit-the-mistake-categories-conversation-scenarios-voices-and-word-pictures).
6. **Ask for help.** "Repeat more slowly" says the partner's last reply again, slower (no model call). "Say it more
   simply" restates it in easier German, shown and spoken. "Explain in English" gives a short explanation, text only.
   The answer appears under the conversation. It is not a turn, so it is not stored or reviewed. The help buttons are
   hidden while the partner owes you a reply.
7. **Review a turn (optional).** See [Review a turn during the session](#review-a-turn-during-the-session).
8. **End the session.** Press "End & review". This ends the session but does not start the review yet: the page shows
   the transcript, where each of your turns is a text box you can still correct and "Save". Then press
   "Start review" (see [Review a session](#review-a-session)).

#### Review a turn during the session

Nothing is marked as wrong while you talk, unless you ask. Under each of your turns, "Review this turn" shows the
mistakes in it, with the same cards as the [review](#review-a-session): "Accept" or "Reject" each one, and your counts
change at once. For a typed turn, "Send and review" does both: the partner answers first, then the review appears
under your turn. For a spoken turn, use the button under it (you can fix the transcript first). Each review takes a
moment, and a turn you send meanwhile waits for it. If it fails, a message says why and the button stays.

- Both need JavaScript, except that the "Review this turn" button also works without it.
- They are offered only while the session is active and `review_model` is the same model as `live_model` (the default),
  because two models would have to share the graphics memory.
- "Save" with a changed text in "Fix transcript" removes that turn's mistakes, including accepted ones, so you can
  review it again. "Redo last turn" removes them too.
- The review after the session does not read a turn again; its mistakes are listed on the review page with the rest.

#### Redo last turn

"Redo last turn" is for when you misspoke or were misheard. It removes your last turn, the partner's reply to it and
their audio, so you can say it again. A typed turn's text comes back in the box as a draft; a spoken turn is simply
recorded again. Press it again to go back one more exchange. The browser asks you to confirm first, because **this
cannot be undone**. The removed turns never reach the review, and any mistakes already found in them are removed.

The button is there while the session is active and you have a turn (it needs JavaScript). It is refused, and nothing
is removed:

- while the partner is still working on a turn, a retry or a help request ("The partner is still working. Redo your
  turn when the answer is there.");
- if the conversation has changed since the page was drawn, for example in another tab (reload the page);
- once the session has ended.

While you are recording or sending, the button is disabled.

### Read the Timing section and GPU memory

**Timing.** After at least one spoken turn, the conversation and transcript pages have a "Timing" section at the top. It shows
the median and the longest time for each stage of a spoken turn, from you letting go of the button to the partner's
voice starting:

- **Speech to text**: turning your recording into text.
- **Partner reply (model)**: the language model writing the reply.
- **Voice (text to speech)**: Piper making the audio.
- **End to end**: measured in your browser, from letting go of the button to the reply starting to play.
- **Not covered above**: end to end minus the three stages, that is the upload, decoding and playback start.

The requirement (NFR3) is a median of at most 3 seconds from the end of your speech to the start of the reply's
audio; the section says "within the target" or "over the target" for the end-to-end median. If it is over, the stage
rows show where the time goes. Only spoken turns are counted: a stage with no measurement (for example when the voice failed) shows "no data". Once
a review has run, the section also shows how long it took against the 2 minute target (NFR5).

**GPU memory.** When a session starts, `serve` loads the speech-to-text model and the live model in the background, so
your first turn is not slow, and Ollama keeps the live model loaded for `live_keep_alive` (default 30 minutes) after
each call. Speech-to-text, the live model and Piper must fit in 16 GB together (NFR4). With the default settings
(`gemma4:12b` for both roles) the review uses the model that is already loaded and nothing is unloaded. If
`review_model` is a different model, then when you start a review, the live model and the speech-to-text model are
unloaded first, the review model runs alone, and it is unloaded when the review finishes; the next session loads the
live model again in the background when the session starts, so its first turn is only slower if you speak before the load has finished. You cannot start a new session while a review runs.

### Keep or delete your recordings

While a session runs, and after you end it, your recordings wait in the `audio` folder inside `cache_dir`, one folder
per session. When you press "Start review", that folder is deleted, so "My recording" disappears, unless
"Keep my recordings after review" was on when you started the session. Then your recordings (not the partner's
audio) are moved to an `audio` folder in the user data folder (`fehlerheft config` prints it), one folder per session,
and stay replayable from the transcript. The choice is remembered for the next session. Ending a session deletes
nothing; "Redo last turn" deletes the audio of the turns it removes, and [deleting a session](#delete-a-session) deletes
all of its audio, kept recordings included. A recording from a session that was never ended
is cleaned up the next time the app starts. Nothing is ever uploaded: recordings stay on your computer.

### Review a session

1. **Start the review.** On the transcript page of an ended session press "Start review". The review runs in the
   background and reads each of your turns (with the partner's turn before it as context) using the review model,
   except the turns you already [reviewed during the session](#review-a-turn-during-the-session).
   It needs Ollama, like the conversation. A review cannot start while another session is active, and you cannot
   start a new session while a review runs (the two models would compete for GPU memory); Home says so. Once the
   review has started, turns can no longer be edited.
2. **Wait.** The review page says that the review is running and updates itself when it is done. It then shows how
   long the review took, and the tiles "Your turns" and "Mistakes to decide" (with how many are recurring).
3. **Accept or reject.** "What to fix" has one group per turn with a mistake: "You said", with the parts to change
   marked, then a card for each mistake with its category, its pattern, the "Correct" sentence and a short English
   explanation. "Recurring" means you accepted a mistake of that pattern in an earlier session. Press "Accept" for a
   real mistake and "Reject" for a wrong suggestion; you can change your mind, and counts follow your latest decision.
   If the review finds nothing, the page says "No mistakes were found in this session." Suggestions below the
   `review_threshold` confidence (default 0.7) are not shown.
4. **Finish review.** The button is disabled until every mistake is accepted or rejected, and says how many are left.
   It takes you back to Home. Beside the list, "Your next conversation" previews the focus patterns given your
   decisions so far ("New" for a pattern first accepted in this session, "Focus" otherwise), with "Manage patterns";
   "Open transcript" shows the whole conversation; and a note says what happened to your recordings.
5. **If the review fails.** If Ollama is down or the model gives unusable answers, the page shows the reason and
   "Try the review again". A retry replaces the earlier attempt. If you stop the app while a review runs, it is
   marked failed ("interrupted") the next time the app starts, and you can retry it. Home lists sessions waiting for
   a review or a retry.

### See your patterns

"Patterns" in the sidebar opens your patterns: the recurring kinds of mistake, such as "uses *haben* instead of
*sein* in the Perfekt". Only mistakes you accepted count, and they are listed most often wrong first. A vocabulary
pattern is about one word or phrase; "Correct wording: …" means the review named no rule, only what to say.

The first start after an update may tidy this list: earlier versions could collect unrelated mistakes in one pattern,
and each of them now moves to a pattern for its own correct wording. Your accept and reject decisions stay.

- **Filter and search.** The category chips ("All" and one per category, each with its number of accepted mistakes)
  and the "Search patterns or words" box work together. Search looks in the pattern, its category and your latest
  example. Both need JavaScript; without it every pattern is listed.
- **The table** shows each pattern with your latest example, its category, "Times wrong", "Last 5 reviews" (a bar per
  review, counting the last five sessions whose mistakes are all decided) and "Status": "Focus" (worked into your
  next conversations), "Mastered", or a dash.
- **The detail.** Choose a pattern to see "Times wrong" and "Times right", "The rule" (the explanation of your latest
  accepted mistake), and under "From your sessions" your own examples, newest first, each linked to its review.
  "Show all N" opens the rest, and "Start a session" goes to Home.

### How focus and mastery work

- **Focus.** When you start a session, Fehlerheft picks the patterns that currently need most practice: the unmastered
  ones with the highest weight, where each accepted mistake counts less the longer ago it was (it halves every
  `recency_half_life_days`, default 14), with ties going to the most recent. The top `focus_count` (default 3) are
  woven into the partner's conversation, so you get chances to use them. The partner never names them or corrects
  you for them.
- **Correct uses.** When the session is reviewed, a turn where you used a focus pattern correctly counts as a
  correct use of it, once per pattern per session.
- **Mastery.** A pattern is mastered after `mastery_threshold` correct uses (default 3) since your last accepted
  mistake in it. A new accepted mistake in it clears mastery, and the pattern comes back into focus. Rejecting a
  mistake, or changing a decision, updates the counts and mastery accordingly. Correct uses are counted at review
  time, after the session's mistakes, so a pattern you got wrong early and right later in the same session counts
  as wrong first, then right.

### See your settings

"Settings" in the sidebar shows what Fehlerheft is running with: the language models, Whisper, the voices, the learning
settings, your own choices and where the files are. The page only shows them. To change one, edit `config.toml` (see
[Configure Fehlerheft with `config`](#configure-fehlerheft-with-config)) and restart Fehlerheft.

- **Models.** For each language model the page says whether it is ready, loaded now (with the GPU memory it uses) or not
  downloaded, with the command to download it. If Ollama does not answer, it says so. "Check again" asks once more.
- **Where a value comes from.** Each setting is marked `default`, `config.toml` or `environment` (a `FEHLERHEFT_*`
  variable, which wins over the file).
- **Restart needed.** If `config.toml` has changed since Fehlerheft started, a note at the top says so.

### Dark mode

Fehlerheft follows your system's light or dark theme until you use the "Dark mode" switch in the sidebar, or the
button with the same name in the conversation header. Your choice is then remembered in the browser.

### Check your local setup with `doctor`

```bash
uv run fehlerheft doctor [--model NAME] [--ollama-url URL] [--tts-url URL] [--voice-file PATH]
```

Prints one line per check with a fix for anything that is not fine, and exits non-zero if a check fails. Checks:
Python version and platform (NFR7), Ollama reachable and each `--model` pulled, the Piper tool installed (the fix is
`uv tool install "piper-tts[http]"`), the TTS server reachable (a warning only, since `serve` will start it), free
disk space in the user data folder, CUDA and its DLLs, the Whisper model, and the Piper voice file of `tts_voice` (the
fix is the download command into `voice_dir`, see [Install Piper and the Thorsten voice](#install-piper-and-the-thorsten-voice)).
It also says whether there are [private benchmark recordings](#compare-models-with-benchmark), and where they would go
(information only).
The other [offered voices](#choose-the-partners-voice) are listed too: a missing one, or one that needs a newer Piper,
is shown as `[INFO]` with what to run, and never fails the check. So is a missing
[English voice](#hear-english-words-in-an-english-voice).
`--model` may be repeated; `--ollama-url` defaults to the configured `ollama_url` (normally
`http://127.0.0.1:11434`), `--tts-url` to the configured `tts_url` (`http://127.0.0.1:5000`) and `--voice-file` to
`voice_dir/<tts_voice>.onnx`.

### Measure speech-to-text with `eval-stt`

```bash
uv run fehlerheft eval-stt <folder> [--json PATH]
```

Answers the project's riskiest question: does speech-to-text keep the mistakes you make, or quietly correct them?
Record yourself saying sentences that contain deliberate mistakes, and put them in one folder as pairs:

- `NN.<audio>`: the recording, as `.wav`, `.m4a`, `.mp3`, `.ogg`, `.webm` or `.flac` (for example `01.wav`).
- `NN.txt`: what you actually said, with each deliberate mistake in square brackets, for example
  `Gestern [habe] ich ins Kino [gegeht].`. The brackets are removed to get the reference text.

Reference and transcript are lower-cased, stripped of punctuation (umlauts and ß are kept) and aligned word by word. A
mistake *survives* only if every word inside its brackets was transcribed as the same word at that position; the same
word appearing elsewhere in the transcript does not count. The command prints one row per file (transcript, mistakes
survived out of total, word error rate, speech-to-text time in milliseconds) and a total row. The first file includes
loading the Whisper model, so it is marked `*` (cold): it stays in the table but is left out of the STT time total and
the median shown below it. With a single file there is no warm time. `--json PATH` also writes the same data as JSON
(`total.stt_ms` and `total.median_stt_ms` are warm; `total.cold_stt_ms` is the first file). Missing partners, malformed brackets and failed transcriptions are listed under "Problems"
and skipped; the exit code is non-zero only when no file could be scored. It uses the local faster-whisper model, so
it needs the GPU setup that `doctor` checks.

### Compare live models with `eval-live`

```bash
uv run fehlerheft eval-live <folder> --model NAME [--model NAME2 ...] [--turns 5] [--think off|on|low|medium|high] [--ollama-url URL] [--json PATH]
```

Gives the numbers for choosing the live conversation model. Point it at a folder of recordings (any audio files; no
`.txt` needed). Whisper is loaded once. For each model it runs `--turns` turns (default 5): transcribe one recording
(cycling through the folder), send the transcript with a short placeholder German A2 partner prompt to the model, and
time speech-to-text and the model separately. The first turn includes loading the model, so it is shown as the cold
turn and left out of the median and maximum. Per model the command prints the median and maximum of STT, LLM and
STT+LLM in milliseconds, the memory Ollama reports for the model (`/api/ps`: `size`, the total, and `size_vram`, the part on
the GPU, so a partial offload of a large model shows as "partly on the CPU") next to the model's size on disk, and, if `nvidia-smi` is on your
`PATH`, the memory in use on the whole GPU and whether Whisper plus the model fit in 16 GB. Without `nvidia-smi` that
part says "not available"; the rest still runs. Ollama's own figure can be far too low (it reported 1.4 GB for an 8 GB model while `nvidia-smi` showed 11 GB in use);
the report says so when the figure is below the size on disk, and the `nvidia-smi` line is the one to trust. Each model
is unloaded before the next one starts. STT+LLM is a lower
bound for the response time: text-to-speech is added in Phase 2. Use `--turns 2` or more to get a median. The exit
code is non-zero when a model could not be run at all or any problem is listed.

`--think` sets the model's thinking (reasoning) mode: `off` (the default, sends `think: false`), `on`, or a level
(`low`, `medium`, `high`, which gpt-oss uses; it cannot be fully switched off and then uses its lowest level). A
reasoning model such as qwen3.5:9b takes many seconds per turn with thinking on. Run a model once with `--think off`
and once with `--think on` to compare. If a model has no thinking mode, Ollama refuses `on` and the command repeats
the request without it (a warning is logged).

### Score review models with `eval-corrections`

```bash
uv run fehlerheft eval-corrections --model NAME [--model NAME2 ...] [--data PATH] [--threshold 0.7] [--think off|on|low|medium|high] [--ollama-url URL] [--out PATH] [--json PATH]
```

Runs the review over the German evaluation set and reports how good the corrections are and how long they take. The
set ships in the package (`languages/de/corrections.toml`), so the command works from any folder; `--data PATH` uses
another file instead. If the file cannot be read the command says so and exits with code 2.

A suggestion counts as *matched* when its corrected span equals an accepted corrected span of an expected mistake in
that sentence (case, extra spaces and trailing punctuation are ignored), or when its corrected sentence equals an
accepted corrected sentence and its original span overlaps the expected one, or when its original span is wider or
narrower than the expected one but applying it gives the same text as the expected fix over the combined region (for
example `Gestern ich habe` to `Gestern habe ich` for the expected `ich habe` to `habe ich`). Each expected mistake is
matched at most once. Per model the command prints: suggestions and matched, matched precision (a **lower bound**, because a suggestion
the data did not list may still be right), recall (expected mistakes found, overall and per category), false positives
(correct sentences for which the model suggested anything, as a count and a rate), how many reviews failed (counted,
not fatal), and time: total, the cold first sentence (includes loading the model, left out of the rest), the median and
maximum per sentence, and an estimate of the review time for 20 learner turns (warm median x 20; an estimate, not a
measurement). Each model is unloaded before the next one starts.

`--out PATH` writes a Markdown report that ends with an "Unmatched suggestions" table (model, id, sentence, original
to corrected, category, explanation) and a blank "Right? (y/n)" column for you to fill in; the right ones raise the real
precision. `--json PATH` writes the same numbers as JSON. The exit code is non-zero only when no model reviewed a
single sentence. `--think` is as for `eval-live`.

### Compare models with `benchmark`

```bash
uv run fehlerheft benchmark [--model NAME]... [--whisper-model NAME]... [--role live|review|both] [--recordings FOLDER] [--ollama-url URL] [--think off|on|low|medium|high]
```

Measures language and Whisper models on your computer with the same inputs each time, and shows them beside the default
models as measured on the reference computer. **Close Fehlerheft first**: a running app shares the GPU and spoils the
memory and time figures. A run takes several minutes; a line per stage shows where it is.

```bash
uv run fehlerheft benchmark                                             # the configured models
uv run fehlerheft benchmark --role live --model gemma4:12b --model qwen3.5:9b
uv run fehlerheft benchmark --role review --model gemma4:26b
uv run fehlerheft benchmark --whisper-model large-v3-turbo --whisper-model small --role live
```

Without `--model` it measures the configured `live_model` and `review_model`; with `--model`, the named models are used
for each role that `--role` selects. Pull Ollama models first. A Whisper model that is not on your computer yet is
downloaded the first time, as usual.

What it measures:

- **Speech-to-text** (as `eval-stt`): how many known mistakes survive transcription, the word error rate and the time.
- **Live models** (as `eval-live`): speech-to-text plus model time, and GPU memory, with the first Whisper model.
- **Review models** (as `eval-corrections`): matched precision, recall, false positives and the time for 20 turns, on
  the German correction evaluation set.

Speech is scored on two sets that are never mixed:

- **Synthetic**: Piper speaks each sentence of the evaluation set with your `tts_voice` (sentences with a spelling
  mistake are left out, as it cannot be heard). The files are kept in `eval/synthetic/<voice>/` in the data folder and
  only what changed is spoken again. Synthetic speech is much easier to transcribe than a learner's, so these figures
  compare models but say nothing about real use. Without Piper this set is skipped.
- **Private**: your own recordings, if there are any. Put `NN.<audio>` and `NN.txt` pairs, the deliberate mistakes in
  square brackets (the [`eval-stt` format](#measure-speech-to-text-with-eval-stt)), in `eval/recordings/` in the data
  folder, or pass `--recordings FOLDER`. Live models are then timed on this set. The files are only read and never
  copied. They are not part of git, so back the folder up yourself. `fehlerheft config` shows the data folder and
  `fehlerheft doctor` says whether recordings are present.

The verdicts:

| Verdict | Meaning |
|---|---|
| NFR3 `pass` / `fail` | Median speech-to-text plus model time is at most 3 s. The voice is not included. |
| NFR4 `pass` / `fail` | At most 16 GB of GPU memory in use (`nvidia-smi`, so anything else on the GPU counts). |
| NFR5 `pass` / `fail` | The estimated review of 20 turns takes at most 2 minutes. |
| NFR6 `pass` / `check` | Matched precision of at least 90% passes. Below it, judge the listed unmatched suggestions: matched precision is only a lower bound. |
| `not measured` | There was no figure, for example GPU memory without `nvidia-smi`. |

A baseline figure for speech or latency is only shown beside figures from the same set, and the baseline was measured
with the reference author's own recordings. Times and memory differ on other hardware.

The summary is printed, and written with the unmatched suggestions to `eval/results/<date-time>.md` and `.json` in the
data folder; file paths in them are reduced to file names. The exit code is 0 if every selected part gave results, 1
otherwise, and 2 for a bad argument or a `--recordings` folder without usable pairs.

### Preview the documentation

```bash
make docs        # build and serve the site at http://127.0.0.1:8000
make docs-test   # check the site builds without warnings or errors
```

Pages live in `docs/` and are listed in the `nav` of `mkdocs.yml`. Everything under `docs/development/` stays out of
the published site.

### Build the package

```bash
make build
```

This builds the sdist and wheel into `dist/`.

### Release a new version

The version is written only in `pyproject.toml`.

1. On a branch, bump it with `uv version --bump patch` (or `minor`, `major`), commit `pyproject.toml` and `uv.lock`,
   and merge it through a pull request.
2. Publish a GitHub release from `main` with a new tag `v<version>`, e.g. `v0.0.2`.

Publishing the release runs `.github/workflows/on-release-main.yml`. It fails if the tag isn't `v` followed by the
`pyproject.toml` version, then generates the changelog and deploys the docs to GitHub Pages.

## Reference

### Make targets

Run `make` with no arguments to list them.

| Target | What it does |
|---|---|
| `make install` | Create the environment with `uv sync` and install the pre-commit hooks. |
| `make check` | Check the lock file, run the pre-commit hooks, mypy and deptry. |
| `make test` | Run pytest, including doctests, with a coverage report. |
| `make docs` | Build and serve the documentation locally. |
| `make docs-test` | Build the documentation in strict mode, failing on any warning. |
| `make build` | Build the sdist and wheel into `dist/`. |
| `make clean-build` | Delete `dist/`. |

## How it fits together

### Continuous integration

The GitHub Actions workflow in `.github/workflows/main.yml` runs on every pull request and push to `main`. It tests on
the oldest and newest supported Python (3.12 and 3.15). Pull requests that touch only root Markdown files or `docs/`
skip the matrix and mypy and run the tests once. Draft pull requests run nothing until they're marked ready for
review. A final `ci-ok` job reports the overall result, and it is the one check for the branch ruleset to require.

### AI coding agents

The project ships rules and guard rails for AI coding agents such as Claude Code.

- [`AGENTS.md`](https://github.com/richard-gledhill/fehlerheft/blob/main/AGENTS.md) is the entry point: what
  the project is, where development docs go, how work is tracked, the commands, the architecture and how to verify a
  change. `CLAUDE.md` imports it, so Claude Code reads the same rules as other agents.
- [`CONTEXT.md`](https://github.com/richard-gledhill/fehlerheft/blob/main/CONTEXT.md) defines the project's
  domain language. Agents use its terms in code, docs and commits.
- [`docs/development/conventions.md`](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/development/conventions.md)
  is the style guide for judgement calls that tools can't check: design, module layout, test names, docs and git.
- [`docs/development/constraints.md`](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/development/constraints.md)
  is the bar that tools check: what `make check` and `make test` run, the mypy settings, coverage and what must never
  be silenced. Agents must not weaken it to make a change pass.
- The guard hook, `.claude/hooks/guard_docs.py`, runs before each Claude Code file write (it is registered in
  `.claude/settings.json`). It blocks a spec, plan or task list written outside `docs/development/` and tells the
  agent where it belongs, and it blocks agent edits to `conventions.md` and `constraints.md`, so only you change them.
  List a directory in its `PROTECTED_DIRS` to protect that directory's existing files too. It doesn't see edits made
  through shell commands.
