---
title: ADR-002 Model seams: Protocol, adapter and fake
status: Proposed
owner: Richard Gledhill
created: 2026-12-16
updated: 2026-12-16
links:
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs:
  adrs: ADR-003
  supersedes:
  superseded-by:
---

# ADR-002 Put each model behind a Protocol with a real adapter and a fake

## Context and problem
Fehlerheft uses three models: speech-to-text, a chat LLM and text-to-speech. They need a GPU, Ollama or a TTS
server, none of which may run in default tests (`conventions.md`). The models must also be swappable by
configuration (speaking-tutor-prd FR7).

## Decision drivers
- Default tests run with no network, GPU, Ollama or microphone.
- Models are replaceable by configuration (speaking-tutor-prd FR7, FR7.1: separate live and review models).
- `conventions.md`: add a seam only where something actually varies.

## Options considered
1. One `Protocol` per model (`Transcriber`, `ChatModel`, `Synthesizer`), each with a real adapter and a fake.
2. Call the libraries and services directly and patch them in tests with mocks.
3. A single "model provider" abstraction covering all three.

## Decision
**Deciders:** Richard Gledhill.

Chosen: **three Protocols, each with a real adapter and a fake**, because each already has two implementations
(real and fake) and the real ones are chosen by configuration, so these are genuine seams. Tests fake at these
three seams only.

## Consequences
- Good: fast, deterministic tests; swapping a model is a configuration change and a new adapter.
- Bad: three small interfaces to keep in step with what the real engines can do.
- Neutral: the TTS adapter talks to a separate process over HTTP (ADR-003); the fakes live beside the Protocols.

## Confirmation
Default tests import no engine package and use only the fakes; `gpu`, `ollama` and `tts` markers cover real
adapters. Review any new Protocol against the deletion test in `conventions.md`.

## Options in detail
### Patch libraries with mocks
- Pro: no interfaces to define.
- Con: tests reach into library details; model swapping (FR7) has no single place to plug in.
### One provider abstraction
- Pro: one interface.
- Con: the three models have unrelated inputs and outputs; a wide interface hides that and is harder to fake.
