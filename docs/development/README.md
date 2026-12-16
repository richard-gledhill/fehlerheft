# Development docs

Everything about *building* this project lives here. This folder is excluded from the published
documentation site, so nothing in it is published. Anything users should read belongs in the published part of
`docs/`, one level up.

| Path | What goes there |
|---|---|
| [`constraints.md`](constraints.md) | The measured, tool-enforced quality bar. Project-wide and long-lived. Read before writing code; never weaken it to make a change pass. Protected: the guard hook blocks agent edits, so the owner changes it. |
| [`conventions.md`](conventions.md) | The judgement-based style guide. Read before writing code. Protected: the guard hook blocks agent edits, so the owner changes it. |
| [`requirements/`](requirements/README.md) | Product requirements documents (PRDs), product briefs and user stories. Human-owned and long-lived; agents don't edit an existing doc without asking. |
| [`plan/`](plan/README.md) | The current piece of work: `SPEC.md`, `plan.md` and `todo.md`, plus an `archive/` of finished work. |
| [`rfcs/`](rfcs/README.md) | Requests for change. In local mode (the default), `RFC-NNN-title.md` files reviewed as pull requests. In tracker mode, a pointer only: RFCs are items in the project's tracker. |
| [`adr/`](adr/README.md) | Architecture decision records, `ADR-NNN-title.md`, sequential, never deleted. |
| [`architecture/`](architecture/README.md) | Overview, diagrams, data model. |
| [`testing/`](testing/README.md) | Test strategy and plans. |
| [`operations/`](operations/README.md) | Runbooks, rollback plans, postmortems. |

`requirements/`, `rfcs/` and `adr/` each hold a template to copy when starting a new document, named after
its document type: `PRD-template.md`, `RFC-000-template.md` and `ADR-000-template.md`. RFCs and ADRs are numbered,
so their template is number 000 and is never a real record: the first real one is 001. PRDs are named by
feature (`<feature>-prd.md`), not numbered, so the PRD template has no number.

## Abbreviations and IDs

Spell out every abbreviation the first time a document uses it.

### Documents

| Document | What it is | Where |
|---|---|---|
| PRD | Product requirements document for one feature or product area | `requirements/<feature>-prd.md` |
| SPEC | Technical spec for the current work | `plan/SPEC.md` |
| ADR | Architecture decision record, one file per decision | `adr/ADR-NNN-title.md` |
| RFC | Request for change, discussed before it is built | `rfcs/RFC-NNN-title.md`, or a tracker item in tracker mode |
| Architecture overview (optional) | The system's design: components, interfaces and data model. No abbreviation. | `architecture/overview.md` |

### IDs

Numbers are never reused or renumbered: a superseded item keeps its ID and stays citable. Each ID is defined in one
document, and other documents cite it. IDs are written `PREFIX-N`, with a hyphen. Requirement IDs are the one
exception: `FR2`, not `FR-2`, because they are always cited together with their PRD's name. Use only the prefixes in
this table; add a row before using a new one.

| ID | Meaning | Format | Defined in |
|---|---|---|---|
| `ADR` | Architecture decision record, numbered in sequence across the project | `ADR-001` | `adr/` |
| `RFC` | Request for change. In local mode (the default), numbered in sequence with its own counter, like ADRs. In tracker mode, the tracker item's ID | `RFC-001` | `rfcs/`, or the tracker |
| `FR` | Functional requirement, numbered within its PRD: a group per capability area, then an item | `FR2`, `FR2.5`, cited as `<feature>-prd FR2` | The PRD |
| `NFR` | Non-functional requirement (performance, security, cost, recovery …), numbered within its PRD | `NFR1`, cited as `<feature>-prd NFR1` | The PRD |
| `QU` | Open question for the owner, with a default answer that applies if the owner doesn't reply | `QU-1` | The PRD, `SPEC.md` or `plan.md` that raises it |

Work is tracked as issues and pull requests, and cited by number: `#123`. "PR" always means a pull request. A spike
(a short investigation that answers a question before anything is built) is an `issue` whose title starts with
"Spike:"; there is no separate label.

### Plan vocabulary (`plan.md` and `todo.md`)

Write these terms out in full, never as a letter: "Phase 1", not `P1`.

| Term | Meaning | Example |
|---|---|---|
| Phase | A stage of the build | Phase 1 |
| Checkpoint | A group of tasks within a phase that is reviewed and merged together, usually as one pull request | Checkpoint 2 |
| Task | An ordered task in `plan.md`, with a check and an Outcomes row in `todo.md` | Task 3 |
| **NEEDS YOU** | `todo.md` marker for something only the owner can supply | — |

Checkpoint and task numbers restart in each phase. Archived work keeps its numbers in
`plan/archive/YYYY-MM-<feature>/`.

### Optional

Use these only if the project needs them.

- **Finding codes**, if the project ships its own validation checks: `<PFX>nnn` with a slug name, for example
  `ABC101 missing-title`. `<PFX>` is a short project prefix, and the hundreds digit groups related checks. The
  registry lives in code. A retired code is never reused.
- **Evidence labels**, marking how a claim was checked: **[Doc]** verified against primary documentation,
  **[Test]** verified by a test build or run, **[Inf]** inferred, not verified.

## From requirement to shipped work

1. **Requirement**: a person writes `requirements/<feature>-prd.md` with `status: Draft`, and marks it `Accepted`
   when it is ready to build.
2. **RFC**: a design question that needs discussion is raised as an `rfcs/RFC-NNN-title.md` file in a pull request,
   or as a tracker item if the project uses tracker mode (see [`rfcs/`](rfcs/README.md)).
3. **ADR**: a decided RFC, or any decision that outlives the work, is recorded in `adr/` and linked both ways with
   its RFC file or tracker item.
4. **Plan**: write `plan/SPEC.md` (the `/spec` workflow creates it), linking its requirement, then `plan.md` and
   `todo.md`. Build against them.
5. **Archive**: when the work ships, move the spec, plan and todo together into `plan/archive/YYYY-MM-<feature>/` and
   set the requirement's status to `Done`. Start the next piece of work with a fresh `SPEC.md`.

`plan.md` and `todo.md` do not exist until a workflow creates them. See [AGENTS.md](../../AGENTS.md) for the paths
agents must use.
