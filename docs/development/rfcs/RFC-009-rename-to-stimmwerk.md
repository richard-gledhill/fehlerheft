---
title: RFC-009 Rename the app and repository to StimmWerk
status: Rejected
owner: Richard Gledhill
created: 2026-12-27
updated: 2026-12-27
links:                   # leave blank any that don't apply
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-006, RFC-007, RFC-008
  adrs:
  supersedes:
  superseded-by:
---

# RFC-009 Rename the app and repository to StimmWerk

**Reviewers:** Richard Gledhill. **Decided:** 2026-12-27.

> **Not implemented.** The owner decided against the rename. The app and repository keep the name Fehlerheft. The text
> below is kept as a record of the proposal.

## Summary

Rename Fehlerheft to **StimmWerk**, with the tagline **"Dein deutscher Stimmtrainer"**: the app, package, command,
settings and repository. The learner's database, settings and voices move with it, and nothing is lost.

## Context

The owner wants the new name. "Fehlerheft" ("mistake notebook") describes the mistake memory; "StimmWerk" (roughly "voice
works") puts speaking first. The PRD chose the old name (QU-5).

The name appears about 730 times in 120 tracked files. Most are text or imports. A few decide where the learner's data is
found, and those need care:

| Where | Today |
|-------|-------|
| Config, data and cache folders (`platformdirs`) | `fehlerheft` |
| Database file | `fehlerheft.db` |
| Environment variables | `FEHLERHEFT_*` |
| Browser storage (theme, partner text, word pictures) | `fehlerheft.*` |

## Proposal

### Names

| Use | New |
|-----|-----|
| Shown to people | StimmWerk |
| Tagline, on Home's header, the README and the docs site | Dein deutscher Stimmtrainer |
| Package, import, command, repository, folders | `stimmwerk` |
| Environment variables | `STIMMWERK_*` |
| Database file | `stimmwerk.db` |

### Learner data

On the first start under the new name, before anything opens the database:

1. If the new data folder has no database and the old one has, **copy** `config.toml`, the language overrides, the
   database (with SQLite's backup function, so recent changes are included), the kept recordings, the private benchmark
   recordings and the voices. The cache is not copied.
2. Copy to a temporary folder and rename it at the end, so that a stopped copy is never taken for a finished one.
3. Leave the old folders alone and print where they are. The learner deletes them when satisfied.
4. If `config.toml` holds paths into the old folder (`database_path`, `voice_dir`, `tts_command`), keep them as they are
   and print a warning: they still work until the old folder is deleted.

`FEHLERHEFT_*` variables are not read any more. If one is set, the app stops with a message naming the new variable,
instead of quietly ignoring it. The three browser switches return to their defaults.

### Repository

1. Merge or close open branches first, since the package folder moves (`git mv src/fehlerheft src/stimmwerk`).
2. One pull request with the move, the replacement and the data copy; no other change in it.
3. The owner renames the repository on GitHub. GitHub redirects the old address as long as no new repository takes it.
   Then update `origin`, the badges, `mkdocs.yml` and the docs address: a GitHub Pages address is **not** redirected.
4. The owner renames the local folder. The uv environment is made again with `make install`.

### What keeps the old name

Archived plans, decided RFCs and ADRs, and the changelog are history. They keep "Fehlerheft", and the development docs'
README says so in one line. `AGENTS.md`, `CONTEXT.md` and the user docs change. `conventions.md`, `constraints.md` and the
PRD are the owner's to edit.

## Alternatives considered

| Option | Pros | Cons | Why not |
|--------|------|------|---------|
| Rename everything (proposed) | One name everywhere | Data copy needed; large diff | - |
| Rename only what people see | Small; no data at risk | Command, folders and code keep another name for good | Confusing |
| Move the data instead of copying | No duplicate files | A failure half way can lose data; no way back | The data cannot be replaced |
| Keep the name | No work | Not what the owner wants | - |

## Risks and trade-offs

- **Losing learner data:** unlikely but serious. The app copies and never deletes, and the copy is tested on a real backup
  first.
- **The name is taken.** "Stimmwerk" is an ordinary German compound, so other companies or ensembles may use it. **Not
  checked yet**; see Open questions.
- **"Stimmtrainer" can suggest voice or singing lessons** in German rather than language practice. "Dein deutscher
  Sprechtrainer" ("speaking trainer") would be closer to what the app does. The owner's wording stands unless they
  change it.

## Security, privacy and cost

All data stays on the computer. For a while it exists twice, so deleting the learner's data then means deleting both
folders. The message after the copy says this. The voices take about 180 MB twice.

## Testing and rollout

- **Test plan:** copy tests (fresh install, old data only, both present, interrupted copy, database with recent changes in
  its WAL file, paths into the old folder, an old variable set). A test that the old name appears only in the files listed
  as history and in the copy code. `make check`, `make test`, `make docs-test` and `make build`.
- **Order:** **before** RFC-006 to RFC-008 if accepted soon, so that new code is written under the new name. The
  pronunciation fix should be merged first.
- **Rollback:** revert the pull request. The old folders are untouched; sessions held since the rename stay in the new
  one.

## Open questions

- [ ] Is the name free: trademarks (DPMA, EUIPO), PyPI, GitHub, other apps? (owner: Richard Gledhill)
- [ ] Keep "Stimmtrainer", or use "Sprechtrainer"? (owner: Richard Gledhill)
- [ ] Rename before the new features? Proposed: yes. (owner: Richard Gledhill)

## Decision

Rejected on 2026-12-27 by Richard Gledhill: the rename will not be implemented and the original name, Fehlerheft, is kept. The
open questions above are closed with it. No ADR is needed, because nothing changes: the name stays as decided in the PRD
(QU-5).
