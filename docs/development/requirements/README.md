# Requirements

What the product should do and why: PRDs, product briefs and user stories. Written and owned by people, and
long-lived: a requirement outlasts the plans that build it.

- Name each doc `<feature>-prd.md`, for example `auth-flow-prd.md`, and start it from
  [`PRD-template.md`](PRD-template.md).
- Keep the doc's status in the `status:` field of its front matter: `Draft`, `Accepted`, `Done` or `Superseded`.
  Update it when the work ships (`Done`) or a newer doc replaces it (`Superseded`, with the replacement in
  `superseded-by:` under `links:`).
- Move an abandoned doc to `archive/` rather than deleting it.

The technical spec for the work goes in [`../plan/SPEC.md`](../plan/README.md), which links back to its requirement
here.

Agents don't edit an existing doc here without asking, and create a new one only when asked. To have the guard hook
enforce this, add `docs/development/requirements/` to `PROTECTED_DIRS` in `.claude/hooks/guard_docs.py` (empty by
default): it then blocks agent edits to existing files in this folder, and still allows creating new ones.
