# Fehlerheft

[![Build status](https://img.shields.io/github/actions/workflow/status/richard-gledhill/fehlerheft/main.yml?branch=main)](https://github.com/richard-gledhill/fehlerheft/actions/workflows/main.yml?query=branch%3Amain)
[![License](https://img.shields.io/github/license/richard-gledhill/fehlerheft)](https://github.com/richard-gledhill/fehlerheft/blob/main/LICENSE)

**Fehlerheft** ("mistake notebook") is a German speaking tutor with a memory for your mistakes. You hold short spoken
conversations with an AI partner at your level, get a review of what you got wrong afterwards, and later
conversations steer you back to the mistakes you make most often, so you can practise them correctly.

It runs entirely on your own computer: no audio, transcript or mistake data leaves it, and there is no subscription.

> **Status: early development.** Typed and spoken turns, the mistake review and the patterns page work in the local
> web app (`fehlerheft serve`), which also starts the voice server so the partner's replies are spoken. See
> [Usage](#usage).

- **GitHub repository**: <https://github.com/richard-gledhill/fehlerheft/>
- **Requirements**: [speaking-tutor PRD](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/development/requirements/speaking-tutor-prd.md)
- **Technical spec**: [SPEC.md](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/development/plan/archive/2026-12-mvp/SPEC.md) (the MVP, archived)

___

- [Why Fehlerheft](#why-fehlerheft)
- [Features](#features)
- [Requirements](#requirements)
- [Usage](#usage)
- [Development](#development)
- [Contributing](#contributing)
- [License](#license)

___

## Why Fehlerheft

Learners at CEFR levels A1–B1 get too little speaking practice, and the practice they get has no memory. A general
AI chatbot in voice mode starts every session fresh, so it never notices that you keep saying "ich habe gegangen".
Commercial speaking apps fill the gap, but for a subscription and with your voice recordings sent to the cloud.

Fehlerheft is for self-directed learners who already follow a course or app and want extra speaking practice, without
the pressure of a human partner, and with feedback that builds up over weeks instead of resetting each session. It
supplements a course; it doesn't teach German from zero.

## Features

What the app does:

- **Spoken conversation** in German, turn by turn with push-to-talk, at your chosen level (A1, A2 or B1). Pick a
  topic or role-play (ordering at a café, at the doctor's, your weekend) or chat freely, and choose the partner's
  voice.
- **Help when you're stuck**: ask the partner to repeat more slowly, explain its last reply in English, or show it as
  text, and change the playback speed.
- **See what it heard**: each turn shows its transcript, which you can correct to match what you actually said, and
  you can replay the turn's audio during the session. You can also type a turn instead of speaking it, or redo your
  last turn.
- **Mistake review** after each session (or for one turn during it, when you ask): your original wording, a corrected version, a category (word order, case,
  article and gender, verb conjugation, Perfekt auxiliary, vocabulary and so on) and a short explanation in English.
  Reject any correction you think is wrong.
- **Gentle recasts**: during the conversation the partner models the correct form in its reply without stopping to
  correct you. On by default; you can turn it off.
- **Mistake memory** across sessions: Fehlerheft counts how often each mistake pattern recurs, steers new
  conversations towards your most frequent ones, and marks a pattern as mastered once you get it right often enough.
- **Local and private**: speech-to-text, the language model and text-to-speech all run on your computer and work
  offline once downloaded. The models are swappable through configuration, and all your data lives in one local file
  you can back up or delete.

Later, after the first release: spaced-repetition drills built from your own corrected sentences (with Anki export),
a progress view, an optional cloud model for the review step only, pronunciation feedback, and opt-in conversation
topics from news written for learners and the local weather.

Not planned: a structured course, mobile apps, multi-user accounts or a hosted service, interruptible (full-duplex)
voice conversation, formal level assessment, and languages other than German in the first release.

## Requirements

Fehlerheft runs natively on Windows 11 and should run on Linux. Its reference hardware is:

- an NVIDIA GPU with 16 GB of video memory (developed on an RTX 5070 Ti; Blackwell cards need CUDA 12.8 or newer
  builds of the GPU libraries),
- 64 GB of system RAM, so a larger review model can run partly outside the GPU,
- [Ollama](https://ollama.com/) for the local language models,
- a microphone and a modern browser.

On that hardware the targets are a reply that starts within about 3 seconds of releasing push-to-talk, and a review
ready within 2 minutes of the end of a 15-minute session.

## Usage

Install the environment with [uv](https://docs.astral.sh/uv/) from a clone of the repository:

```bash
uv sync
```

Show or set up your settings (see the same guide for every field, the `FEHLERHEFT_<FIELD>` environment variables and
editing the categories and scenarios):

```bash
uv run fehlerheft config                      # the effective settings and where the files are
uv run fehlerheft config --init [--languages] # write a commented config.toml; --languages also copies the
                                              # category, scenario, voice and cue files so you can edit them
```

Settings come from `config.toml` in your user config folder (`fehlerheft config` prints the path), overridden by
environment variables named `FEHLERHEFT_<FIELD>` (for example `FEHLERHEFT_LIVE_MODEL`), and by a command's own options.
Without a file the defaults apply: `gemma4:12b` for both the live and the review model, Ollama at
`http://127.0.0.1:11434`, the web app on port 8765. `--init` never overwrites an existing file. To change the mistake
categories or the conversation scenarios (including `[free_chat]`), run `--init --languages` and edit the copies in
`languages/de/` in the config folder.

Start the local web app (it listens on `127.0.0.1` only; the port is the `port` setting, default 8765):

```bash
uv run fehlerheft serve [--no-browser]       # --no-browser: don't open the browser
```

Ollama must be running with the live model pulled. The app has a Home page, a conversation page, a review page,
"Patterns" and "Settings", in light or dark mode.

- **Home:** choose your level, a scenario (or free chat), the partner's voice (if more than one is installed),
  "Recasts" and "Keep my recordings after review", then press "Start speaking". Home also shows your focus patterns,
  the sessions waiting for review and your recent sessions. "Delete" beside a session (not an active one, and none while a
  review is running) removes it after a confirmation: its conversation, mistakes and recordings. The
  page asks whether to keep or remove what it added to your pattern counts.
  This cannot be undone.
- **Conversation:** hold the mic button (or Space) while you speak, and allow the microphone when the browser asks, or
  type. Your speech is turned into text on your computer (the `whisper_model`, `whisper_device` and
  `whisper_compute_type` settings; a recording stops by itself after `max_recording_seconds`). "Try again" retries if
  the model failed. "Fix transcript" corrects what was heard (this changes only what the review will read, never the
  conversation). "Redo last turn" removes your last turn and the reply, and cannot be undone. "Review this turn" (or
  "Send and review" for a typed turn) shows a turn's mistakes while the session runs, if `review_model` is
  `live_model`.
- **Review:** "End & review" ends the session and shows the transcript, where you can make last edits and press
  "Start review". The review runs in the background; its page then lists the proposed mistakes under each sentence for
  you to "Accept" or "Reject", and "Finish review" returns to Home once all are decided.
- **Patterns:** your accepted mistakes by pattern, with category filter, search, each pattern's rule and your own
  examples, and whether it is a focus pattern or mastered.
- **Settings:** the language models, voices and other settings in use, where each comes from, and whether the models are
  ready. The page only shows them; change them in `config.toml`.

Recordings wait in the `audio` folder of `cache_dir` and are deleted when the review starts, unless you chose to keep
them, which moves them to an `audio` folder in the data folder. Your top patterns (`focus_count`, ranked by count and
recency; `recency_half_life_days`) are woven into your next session without being named, and a pattern is mastered
after `mastery_threshold` correct uses since your last accepted mistake (correct uses are counted after the session's
mistakes, so wrong early and right later in one session counts as wrong, then right); `review_threshold` is the
confidence a proposed mistake needs to be shown. See [Spoken replies](#spoken-replies) for the voice.
See [docs/how-to-use.md](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/how-to-use.md) for a walkthrough.

### Spoken replies

The partner's voice is [Piper](https://github.com/OHF-Voice/piper1-gpl), by default with the German Thorsten voice. Piper
is GPL-licensed, so Fehlerheft never imports it: it runs as a separate server process that Fehlerheft talks to over HTTP
on your own computer. Install it once as a uv tool, then download the voice into `voice_dir`:

```bash
uv tool install "piper-tts[http]"
uv tool run --from "piper-tts[http]" python -m piper_tts.download_voices de_DE-thorsten-high --download-dir "<voice_dir>"
```

A second voice, Kerstin (female, needs Piper 1.5 or newer), can be downloaded the same way with
`de_DE-kerstin-medium`; Home then lets you choose. A third, `en_GB-cori-high`, says the English words when you ask the
partner what something means in English; without it the German voice says them.

`fehlerheft doctor` prints the exact download command for your `voice_dir` when a voice file is missing. The
`tts_url` (default `http://127.0.0.1:5000`; the host must be `127.0.0.1` or `localhost`), `tts_voice`
(default `de_DE-thorsten-high`), `voice_dir` (default: `voices` in the data folder), `tts_command` (replaces the
default command that starts the server) and `tts_start_timeout_s` settings are in
[docs/how-to-use.md](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/how-to-use.md#configure-fehlerheft-with-config).

Once the voice is running, each partner reply is spoken (the opening line starts by itself a moment after
"Start speaking"; "Replay" plays a reply again and stops other audio). The conversation page has a "Playback speed"
slider (0.5 to 1.5, remembered; 0.8 until you change it), "Repeat more slowly", "Say it more simply" (spoken as well
as shown), "Explain in English" (text only), a "Show partner text" switch to turn off for listening practice and a
"Word pictures" switch (off at first) that shows an emoji after common nouns.

Check your local setup:

```bash
uv run fehlerheft doctor [--model NAME] [--ollama-url URL] [--tts-url URL] [--voice-file PATH]
```

`doctor` prints one line per check, with a suggested fix for anything that is not fine, and exits non-zero if a check
fails. It checks the Python version and platform (Windows 11 or Linux), that Ollama is reachable and that each
`--model` you name has been pulled, that the Piper tool is installed, whether the text-to-speech server is reachable
(only a warning, since `serve` will start it), free disk space for your data, CUDA and the Whisper model, and that the
voice file of `tts_voice` exists; the other offered voices are only reported (`[INFO]` when missing).

| Option | Default | Meaning |
|---|---|---|
| `--model NAME` | none | An Ollama model that must be pulled; repeat the option for several models. |
| `--ollama-url URL` | the configured `ollama_url` (`http://127.0.0.1:11434`) | Where Ollama is listening; must be on this computer (`127.0.0.1` or `localhost`). |
| `--tts-url URL` | the configured `tts_url` (`http://127.0.0.1:5000`) | Where the text-to-speech server is listening. |
| `--voice-file PATH` | `voice_dir/<tts_voice>.onnx` from the settings | The Piper voice file (`.onnx`) that must exist. |

Measure how many deliberate mistakes survive speech-to-text (a folder of `NN.<audio>` and `NN.txt` pairs, with each
mistake in square brackets in the `.txt`; the format is described in
[docs/how-to-use.md](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/how-to-use.md)):

```bash
uv run fehlerheft eval-stt <folder> [--json PATH]
```

Compare candidate live models: speech-to-text and model time per turn, and GPU memory (see the same guide):

```bash
uv run fehlerheft eval-live <folder> --model NAME [--model NAME2 ...] [--turns 5] [--think off|on|low|medium|high] [--ollama-url URL] [--json PATH]
```

Score candidate review models on the German correction evaluation set (it ships in the package; `--data` uses another
file; see the same guide):

```bash
uv run fehlerheft eval-corrections --model NAME [--model NAME2 ...] [--data PATH] [--threshold 0.7] [--think off|on|low|medium|high] [--out PATH] [--json PATH]
```

Compare local models on your own computer against NFR3 to NFR6, beside the default models' figures (close Fehlerheft
first; see the [guide](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/how-to-use.md#compare-models-with-benchmark)):

```bash
uv run fehlerheft benchmark [--model NAME]... [--whisper-model NAME]... [--role live|review|both] [--recordings FOLDER] [--ollama-url URL] [--think off|on|low|medium|high]
```

Start the app:

```bash
uv run fehlerheft serve [--no-browser] [--no-tts]
```

`serve` runs the web app on `127.0.0.1`, checks that Ollama is reachable (it does not start it), starts the Piper
server (or reuses one that is already running) and opens your browser. Stop it with Ctrl+C: it stops the Piper server
it started and unloads the live model. If Piper cannot start, the app runs with text-only replies and says so;
`--no-tts` chooses that on purpose. After a spoken turn, the conversation page has a "Timing" section with the median
and longest time of each stage against the 3 second target (NFR3), and of the review against 2 minutes (NFR5). The
`live_keep_alive` setting (default `30m`) is how long Ollama keeps the live model loaded; if `review_model` differs
from `live_model`, the live model is unloaded for the review to free GPU memory. Details are in
[docs/how-to-use.md](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/how-to-use.md#start-the-web-app-with-serve).

## Development

Fehlerheft is written in Python and managed with [uv](https://docs.astral.sh/uv/). Setup, the `make` commands,
testing and releasing are in [docs/how-to-use.md](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/how-to-use.md).
In short:

```bash
make install    # create the environment and install the pre-commit hooks
make check      # lock file, pre-commit, mypy and deptry
make test       # pytest with coverage (at least 90%)
```

Development docs (requirements, spec, plans, ADRs and conventions) live under
[docs/development/](https://github.com/richard-gledhill/fehlerheft/tree/main/docs/development), and rules for AI
coding agents are in [AGENTS.md](https://github.com/richard-gledhill/fehlerheft/blob/main/AGENTS.md).

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](https://github.com/richard-gledhill/fehlerheft/blob/main/CONTRIBUTING.md)
for how to report bugs, suggest features and submit pull requests.

Work is tracked as GitHub issues in this repository, labelled `issue`, `bugfix` or `rfc` (a request for change,
discussed before it is built).

## License

Released under the MIT License. See [LICENSE](https://github.com/richard-gledhill/fehlerheft/blob/main/LICENSE) for
the full text. Every model and voice Fehlerheft uses by default or offers must allow use in an open-source project;
the German datasets of the Thorsten and Kerstin voices are CC0 (see
[how-to-use](https://github.com/richard-gledhill/fehlerheft/blob/main/docs/how-to-use.md#choose-the-partners-voice) for
what the voices were finetuned from).
