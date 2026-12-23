# Plan: Desktop UI redesign, redo and partner voice

Implements [`SPEC.md`](SPEC.md). Task state is in [`todo.md`](todo.md).

## Branches and order

Integration branch `feat/ui-redesign`, cut from `main`. Each checkpoint has its own branch and pull request into it.
The orchestrator merges those; only the owner merges the final pull request to `main`.

| Checkpoint | Branch | After |
|---|---|---|
| 1 Shell and store reads | `feat/ui-shell` | — |
| 2 Home | `feat/ui-home` | 1 |
| 3 Conversation | `feat/ui-conversation` | 2 |
| 4 Redo last turn | `feat/redo-last-turn` | 3 |
| 5 Review | `feat/ui-review` | 1 |
| 6 Patterns | `feat/ui-patterns` | 5 |
| 7 Partner voice | `feat/partner-voice` | 4 and 6 |
| 8 Wrap-up | `docs/ui-redesign-wrap-up` | 7 |

Checkpoints 2 to 4 (`web.sessions`, `web.media`, `ptt.js`) and 5 to 6 (`web.reviews`) run in parallel, each in its
own worktree. They share only `style.css`, where each screen has its own section. `web.common`, `_icons.html` and
`_pattern_example.html` change in Checkpoint 1 only, which also moves the Home assertion out of
`test_web_reviews.py`. User docs wait for Checkpoint 8.

## Each checkpoint

1. `implementer` (Sonnet) builds it with tests.
2. `gate-runner` runs the gates; `code-reviewer` and `test-auditor` check the diff.
3. The orchestrator checks the screen in a browser with a temporary database and fake models, then merges.

## Risks

| Risk | Response |
|---|---|
| Restyling breaks push-to-talk, autoplay or timing, which tests do not run | SPEC §2 lists what stays; check in a browser; the owner's voice session |
| Tests weakened while markup changes | `test-auditor` compares old and new assertions |
| Reused turn ids attach old audio to a new turn | SPEC §4 Redo: delete the files, vary the URL, refuse during in-flight work |
| No female German voice with a suitable licence | Check licences before Checkpoint 1; stop and ask |
| CSS conflicts between the two tracks | Components fixed in Checkpoint 1; one section per screen |
