# Request for Change

An RFC is a design question or proposed change that is discussed before it is built. Each RFC's text lives in
exactly one place: a file in this folder, or an item in a tracker. Never both, so there is a single source of truth.

## Which mode this project uses

**Local** (default). RFCs are `RFC-NNN-title.md` files in this folder, proposed and reviewed as pull requests.

To switch modes, update this section and the `RFCs` line in [AGENTS.md](../../AGENTS.md) together.

In [template mode](../../AGENTS.md#template-mode), this repository writes no RFC files: it records requests for change
in its own issue tracker, as `AGENTS.md` describes.

## Local mode

The default. RFCs are versioned with the code they change, and are reviewed line by line in a pull request.

- One file per RFC, named `RFC-NNN-title.md` (for example `RFC-001-plugin-loading.md`). Numbers are sequential:
  continue the existing sequence. `RFC-000-template.md` is the template, not an RFC, so the first real RFC is
  `RFC-001`. RFCs are never deleted; a rejected or withdrawn RFC keeps its file and status.
- Copy [`RFC-000-template.md`](RFC-000-template.md) to start one. Its front matter lists the allowed statuses.
- Open a pull request that adds the file in status `Draft`, and set it to `In review` when it is ready for comments.
  Discussion happens on the pull request; fold what is agreed back into the file.
- Once decided, fill in the Decision section and set the status, merge the pull request, record the outcome as an
  ADR in [`../adr/`](../adr/README.md), and link the ADR and the RFC file to each other.
- A tracker item may announce or schedule an RFC, but it only links to the file. Don't copy the RFC's text into it.

## Tracker mode

An alternative, for a project that prefers to hold RFCs in an online tracker (an issue tracker, project board or
discussion forum).

- Raise each RFC as a tracker item marked as an RFC (for example with an `rfc` label), using the sections of
  [`RFC-000-template.md`](RFC-000-template.md). Discussion happens on the item, and its ID is the RFC's ID.
- Don't create or copy RFC files into this folder.
- Once decided, record the decision on the item, record the outcome as an ADR in [`../adr/`](../adr/README.md),
  link the ADR and the item to each other, and close the item.
