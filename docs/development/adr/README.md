# Architecture decision records

One file per decision, named `ADR-NNN-title.md` (for example `ADR-001-use-uv.md`). Numbers are sequential:
continue the existing sequence. Copy [`ADR-000-template.md`](ADR-000-template.md) to start one; 000 is the
template, so the first real ADR is `ADR-001`. ADRs are never deleted; a reversed decision gets a new ADR that
supersedes the old one.

Each ADR records the context, the decision, the alternatives considered and why they lost, and the
consequences. The `.adr-dir` file at the repo root points ADR tools here.
