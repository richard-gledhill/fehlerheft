---
title: ADR-011 A read-only settings page
status: Accepted
owner: Richard Gledhill
created: 2026-12-27
updated: 2026-12-27
links:                   # leave blank any that don't apply
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs: RFC-007
  adrs: ADR-005
  supersedes:
  superseded-by:
---

# ADR-011 A read-only settings page

## Context and problem
The app did not say which models and settings it runs with. [RFC-007](../rfcs/RFC-007-settings-page.md) adds a page for
them. Should the page also change them?

## Decision drivers
- The learner can see the models in use without a terminal.
- `config.toml` and the environment stay the one place where settings are set.
- A page must never leave the app with a model that does not fit in GPU memory (NFR4).

## Options considered
1. Show the settings only
2. Edit every setting in the page
3. Edit only the models

## Decision
**Deciders:** Richard Gledhill.

Chosen: **show the settings only**, each with where it comes from. `load_settings` records the origins and when the file
was last written, so the page can also say that a restart is needed.

## Consequences
- Good: small, no database change, and it cannot break a setup.
- Bad: a change still needs an editor and a restart.
- Neutral: Ollama's state is loaded after the page, so a stopped Ollama never delays it.

## Confirmation
A test fails if a setting is neither on the page nor on the short list of those left out on purpose.
