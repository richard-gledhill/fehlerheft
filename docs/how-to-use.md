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
uv run fehlerheft config --init --languages      # also copy the category, scenario and voice files to edit
```

`fehlerheft config` prints the config file path (and whether it exists), the language override folder, the data
folder, and every effective setting. `--init` writes a `config.toml` in which every setting is commented out at its
default; it never overwrites a file that exists, and says so when there is nothing to write. `--languages` (only with
`--init`) also copies the packaged `categories.toml`, `scenarios.toml` and `voices.toml` for editing.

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
| `tts_voice` | `de_DE-thorsten-high` | The default Piper voice (the files are `<tts_voice>.onnx` and `<tts_voice>.onnx.json` in `voice_dir`); the start page can [choose another](#choose-the-partners-voice). |
| `voice_dir` | `voices` in the user data folder | The folder holding the voice files. |
| `tts_command` | none | A command (a list of arguments) that starts the Piper server, replacing the default. |
| `tts_start_timeout_s` | `30` | Seconds to wait for a started Piper server to answer. |
| `cache_dir` | the user cache folder | Where recordings wait until the review starts (in its `audio` folder). Safe to delete. |

The server always binds to `127.0.0.1` (nothing is reachable from the network), so `host` is not changeable: any other
value is rejected. The model defaults, `gemma4:12b` for both roles with thinking off, come from the Phase 0
measurements ([ADR-005](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/development/adr/ADR-005-live-and-review-models.md)).
`doctor`, `eval-stt`, `eval-live` and `eval-corrections` use these settings for any option you leave out
(`eval-stt` and `eval-live` build their speech-to-text model from the `whisper_*` settings).

### Edit the mistake categories, conversation scenarios and voices

The categories (what kinds of mistake the review files), the scenarios (what the partner role-plays) and the voices
(what the start page offers) are TOML data, not code. Run `fehlerheft config --init --languages` to copy the packaged
`categories.toml`, `scenarios.toml` and `voices.toml` into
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

The start page offers two German voices: Thorsten (male, `de_DE-thorsten-high`, the default) and Kerstin
(female, `de_DE-kerstin-medium`, which needs Piper 1.5 or newer). Both German datasets are CC0, and both voices were
finetuned from an English voice (details in `voices.toml`); Kerstin's base uses the Hi-Fi Multi-Speaker English TTS
Dataset by NVIDIA Corporation (<https://www.openslr.org/109/>, CC BY 4.0, voice of Cori Samuel). A voice is
offered when its two files, `<voice>.onnx` and `<voice>.onnx.json`, are in `voice_dir`. To add Kerstin:

```bash
uv tool run --from "piper-tts[http]" python -m piper_tts.download_voices de_DE-kerstin-medium --download-dir "<voice_dir>"
```

Reload the start page; a new voice needs no restart. A Piper upgrade does: stop Fehlerheft, run
`uv tool upgrade piper-tts`, then start it again. With one voice installed the page shows its name and, under "Add
another voice", the download command. Your choice is saved when you start a session and used for everything the partner
says, including "Repeat more slowly" and "Say it more simply". Choosing the voice named by `tts_voice` means "follow
the setting", and so does a voice you have since removed. If you set `tts_command` or run your own Piper server, it
must be able to find the second voice (`--data-dir`): Piper answers a voice it cannot find with its default voice and
reports no error. `fehlerheft serve` starts and stops the Piper server for you (see
[Start the web app with `serve`](#start-the-web-app-with-serve)), so you do not run it yourself.

### Hear the partner

- **Spoken replies.** Each partner reply (and the opening line) is spoken in [the voice you chose](#choose-the-partners-voice) and has a player; the newest reply plays by
  itself. The opening line starts a moment (under a second) after you press "Start session". "Replay" plays a reply
  again from the start and stops any other audio that is playing; your own recorded turns have a "Replay" button too.
  If your browser refuses to play a reply by itself, the button reads "Play" instead; press it. If the voice fails,
  the text is kept and a message says so.
- **Playback speed.** The "Playback speed" slider (0.5 to 1.5 times) changes how fast the replies play and is
  remembered for next time. The default is 0.8 times, slower than the voice's natural pace. It only changes
  playback; it does not re-make the audio. "Repeat more slowly" is slower still.
- **Hide partner text.** "Hide partner text" hides the partner's written replies so you practise listening; each
  reply has a "Show text" button to look when you are stuck, and the choice is remembered in your browser.
- **Help buttons.** "Repeat more slowly" says the partner's last reply again, slower (no model call). "Say it more
  simply" restates it in easier German, shown and spoken. "Explain in English" is text only. None of these is a turn:
  they are not stored in the transcript or reviewed.

### Hold a session

You can speak your turns or type them. Ending a session leads to its review, described in the next section.

1. **Start.** On the start page choose your level (A1, A2 or B1), a scenario or free chat, whether the partner
   repeats your sentences correctly (recasts, on by default), and whether to keep your recordings (see
   [Keep or delete your recordings](#keep-or-delete-your-recordings)). Press "Start session". The partner opens the
   conversation in German at your level, in character for the scenario, and speaks the opening line. Only one session can be active at a time;
   the start page offers to continue it.
2. **Speak your turns.** Hold the "Hold to talk" button, or hold Space, while you speak, and let go when you are
   done. The first time, your browser asks to use the microphone: allow it for this page (`http://127.0.0.1` counts
   as a secure page, so the browser offers the choice). The recording stops by itself after `max_recording_seconds`.
   A press shorter than a third of a second is ignored. Your recording is turned into text on your computer, and
   the partner answers the text it heard. If the microphone is blocked or unavailable, a message says so; you can
   always type instead.
3. **Or type.** Write German in "Your turn" and press "Send". If the model fails or times out, your turn is kept and
   an error is shown: press "Try again" to ask for the answer again (the same button appears if the opening line
   failed).
4. **Check and correct what was heard.** Each of your turns has its own text box. Speech-to-text can hear something
   other than what you said; correct the text and press "Save" if so (or if you meant to write something else). The
   turn then shows "Heard: ..." with what the computer first heard, next to your corrected text. An edit never
   changes the conversation or triggers a new reply: the partner has already answered what was heard. It only
   changes the text the review will read, so correct the text to what you actually said.
5. **Replay a turn.** A spoken turn has a player ("Replay your turn") on the conversation page and on the
   transcript page, until the review starts (or for good, if you keep your recordings). A typed turn has no audio.
6. **Ask for help.** After a partner reply, "Repeat more slowly" says it again slowly, "Explain in English" gives a
   short English explanation of the reply and "Say it more simply" restates it in easier German (see
   [Hear the partner](#hear-the-partner)). The answer appears under the conversation and is not a turn,
   so it is not stored in the transcript or reviewed.
7. **End the session.** "End session" opens the transcript page, where you can make last edits to your turns before
   starting the review (see below). Once the review has started, turns can no longer be edited, so every proposed
   mistake still matches the text that was reviewed.

### Read the Timing section and GPU memory

**Timing.** After at least one spoken turn, the conversation and transcript pages have a "Timing" section. It shows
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
per session. When you press "Start review", that folder is deleted, so the replay players disappear, unless
"Keep my recordings after the review starts" was ticked on the start page. Then your recordings (not the partner's
audio) are moved to an `audio` folder in the user data folder (`fehlerheft config` prints it), one folder per session,
and stay replayable from the transcript. The choice is remembered for the next session. Ending a session deletes
nothing. A recording from a session that was never ended is cleaned up the next time the app starts. Nothing is ever
uploaded: recordings stay on your computer.

### Review a session

1. **Start the review.** On the transcript page of an ended session press "Start review". The review runs in the
   background and reads each of your turns (with the partner's turn before it as context) using the review model.
   It needs Ollama, like the conversation. A review cannot start while another session is active, and you cannot
   start a new session while a review runs (the two models would compete for GPU memory); the start page says so.
2. **Wait.** The review page shows that the review is running and updates itself when it is done. When it is done
   it shows how long the review took.
3. **Accept or reject.** Each proposed mistake shows what you wrote with the part to change highlighted, the better
   sentence, its category and a short English explanation. Press "Accept" for a real mistake and "Reject" for a
   wrong suggestion. You can change a decision at any time; counts follow your latest decision. If the review finds
   nothing, the page says so. Suggestions below the `review_threshold` confidence (default 0.7) are not shown.
4. **If the review fails.** If Ollama is down or the model gives unusable answers, the page shows the reason and
   "Try the review again". A retry replaces the earlier attempt. If you stop the app while a review runs, it is
   marked failed ("interrupted") the next time the app starts, and you can retry it. Sessions waiting for a review
   or a retry are listed on the start page.

### See your patterns

"Patterns" in the page header opens your patterns. Only mistakes you accepted count. The first table shows accepted
mistakes per category. Below it, each pattern (a recurring kind of mistake, such as "uses *haben* instead of *sein*
in the Perfekt") shows its category, a correct example, how many times you got it wrong, how many times you used it
correctly, and whether it is mastered.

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

### Check your local setup with `doctor`

```bash
uv run fehlerheft doctor [--model NAME] [--ollama-url URL] [--tts-url URL] [--voice-file PATH]
```

Prints one line per check with a fix for anything that is not fine, and exits non-zero if a check fails. Checks:
Python version and platform (NFR7), Ollama reachable and each `--model` pulled, the Piper tool installed (the fix is
`uv tool install "piper-tts[http]"`), the TTS server reachable (a warning only, since `serve` will start it), free
disk space in the user data folder, CUDA and its DLLs, the Whisper model, and the Piper voice file of `tts_voice` (the
fix is the download command into `voice_dir`, see [Install Piper and the Thorsten voice](#install-piper-and-the-thorsten-voice)).
The other [offered voices](#choose-the-partners-voice) are listed too: a missing one, or one that needs a newer Piper,
is shown as `[INFO]` with what to run, and never fails the check.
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
set is not part of the installed package, so `--data` defaults to `tests/data/corrections_de.toml` **resolved from the
current directory**: run the command from the repository root, or pass `--data`. If the file is missing the command
says so and exits with code 2.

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
