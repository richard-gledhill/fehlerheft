---
title: ADR-004 SQLite via the standard library
status: Accepted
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

# ADR-004 Store data in one SQLite file via the standard-library sqlite3 module

## Context and problem
Fehlerheft keeps sessions, turns, corrections and review results on the learner's machine. We need durable local
storage with no server and few dependencies (speaking-tutor-prd NFR8).

## Decision drivers
- Local, single-file storage with no server (NFR8).
- Fewest dependencies; works unchanged on Windows 11 (NFR7).
- Queries the review needs (history, per-error counts) are simple SQL.

## Options considered
1. One SQLite file via stdlib `sqlite3`, with a hand-written, versioned schema.
2. SQLAlchemy or another ORM over SQLite.
3. JSON files per session.

## Decision
**Deciders:** Richard Gledhill.

Chosen: **stdlib `sqlite3` with a hand-written, versioned schema**, because it meets NFR8 with no added dependency
and the data model is small.

## Consequences
- Good: no dependency; transactions and queries for free; one file to back up.
- Bad: we write SQL and schema migrations by hand.
- Neutral: access sits in one storage module so a later change touches one place.

## Confirmation
Tests run against a `tmp_path` database and a schema-version check. Revisit if the model outgrows hand-written SQL.

## Options in detail
### SQLAlchemy / ORM
- Pro: migrations tooling, typed models.
- Con: a large dependency and a second abstraction for a handful of tables.
### JSON files
- Pro: trivial to start, human-readable.
- Con: no transactions or queries; cross-session review needs loading everything; corruption risk on a crash.
