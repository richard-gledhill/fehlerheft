---
title: ADR-001 Web stack: FastAPI, Jinja2 and HTMX
status: Proposed
owner: Richard Gledhill
created: 2026-12-16
updated: 2026-12-16
links:
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs:
  adrs:
  supersedes:
  superseded-by:
---

# ADR-001 Use FastAPI, Jinja2 templates and HTMX for the web app

## Context and problem
Fehlerheft is a local web app: push-to-talk in the browser, a live transcript the learner can edit, and a
post-session review. We need a web stack the owner can read end to end and that the test suite can drive without a
browser (SPEC.md §2 decision 1).

## Decision drivers
- Every route testable with FastAPI's `TestClient`, so the 90% coverage gate is reachable (`constraints.md`).
- No Node build step; the owner can read all of the code (speaking-tutor-prd NFR1, NFR7: native on Windows 11).
- UI shaped around the transcript-edit flow (speaking-tutor-prd FR2).

## Options considered
1. FastAPI + Jinja2 templates + HTMX (vendored) + one small vanilla JavaScript file for push-to-talk.
2. Gradio.
3. A single-page-app framework (React, Vue or similar) with a Node build.

## Decision
**Deciders:** Richard Gledhill.

Chosen: **FastAPI + Jinja2 + HTMX**, because server-rendered routes are plain HTTP and testable with `TestClient`,
there is no build toolchain, and only the microphone capture needs hand-written JavaScript.

## Consequences
- Good: all behaviour except `MediaRecorder` capture is covered by default tests; one language for nearly all code.
- Bad: we write our own HTML/CSS; interactivity beyond HTMX swaps needs hand-written JavaScript.
- Neutral: HTMX is vendored as a static file, so it works offline and needs no CDN.

## Confirmation
No `package.json` or Node dependency in the repository; route tests use `TestClient`. Revisit if the transcript
editor outgrows HTMX partials.

## Options in detail
### Gradio
- Pro: fastest to prototype; built-in audio widgets.
- Con: its UI is hard to test and to shape around the transcript-edit flow (SPEC.md §2).
### SPA framework with Node build
- Pro: rich client-side interaction.
- Con: adds a Node toolchain and a second language, a separate JavaScript test stack, and more for the owner to
  read and maintain; none of the PRD needs that interactivity.
