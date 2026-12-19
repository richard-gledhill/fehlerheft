---
title: ADR-003 TTS as a separate process
status: Proposed
owner: Richard Gledhill
created: 2026-12-16
updated: 2026-12-16
links:
  issue:
  prd: requirements/speaking-tutor-prd.md
  rfcs:
  adrs: ADR-002
  supersedes:
  superseded-by:
---

# ADR-003 Run text-to-speech as a separate local process

## Context and problem
The maintained Piper engine (`piper-tts`) is GPL-3.0-or-later; Fehlerheft is MIT (PRD QU-4). Importing a GPL
package into the application would make the combined work GPL. We still want Piper's German Thorsten voice
(`de_DE-thorsten-high`, CC0 voice data). This is SPEC.md QU-6. This is not legal advice: separate-process use is
the common reading of the GPL, and the owner should confirm it if licensing matters.

## Decision drivers
- Fehlerheft stays MIT; it never imports a GPL package (SPEC.md §2).
- Natural German speech with low latency (speaking-tutor-prd FR4, NFR1).
- Runs natively on Windows 11 (NFR7).

## Options considered
1. Piper's HTTP server, installed separately with `uv tool install` and started by `fehlerheft serve`; we talk to it
   over HTTP.
2. Import `piper-tts` as a library.
3. Kokoro German TTS (permissive licence), in process.
4. A cloud TTS service.

## Decision
**Deciders:** Richard Gledhill (QU-6; the default below applies if unanswered).

Chosen: **Piper as a separate process reached over HTTP**, behind the `Synthesizer` Protocol (ADR-002), never
imported. This is QU-6's default. Kokoro German is the fallback if Piper's German voice proves poor.

## Consequences
- Good: licence boundary is clear; the engine can be replaced without code changes beyond the adapter.
- Bad: one more process to install, start, health-check (`fehlerheft doctor`) and stop.
- Neutral: `certifi` (MPL-2.0, file-level copyleft) arrives unmodified as a transitive dependency of `httpx`. That
  is compatible with MIT, because MPL obligations apply only to modified MPL files.
- Neutral: `nvidia-cublas-cu12` (and `nvidia-cuda-nvrtc-cu12`, which it pulls in under the same NVIDIA licence) is a
  Windows-only runtime dependency (the cuBLAS DLLs CTranslate2 needs) under NVIDIA's
  proprietary redistributable licence, not the GPL; it is installed, never modified or bundled in the Fehlerheft wheel.
  The `av` wheels that faster-whisper pulls in bundle FFmpeg under the LGPL, dynamically linked, which is compatible
  with MIT.

## Confirmation
No GPL-licensed package may become a project dependency; the code-reviewer checks the licences of new dependencies at each checkpoint (SPEC.md §10). Revisit if the Phase 2
listening test rejects the voice (switch to Kokoro) or if the owner's QU-6 answer differs.

## Options in detail
### Import piper-tts
- Pro: simplest to run.
- Con: GPL would apply to Fehlerheft; incompatible with MIT.
### Kokoro German
- Pro: permissive licence, could run in process.
- Con: fallback only; German voice quality is unverified.
### Cloud TTS
- Con: breaks the local-only guarantee and adds cost.
