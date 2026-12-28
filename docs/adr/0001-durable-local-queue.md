# 0001. Store notes and jobs on the same host

Status: Accepted on 2026-12-28.

## Context

A phone upload needs a durable receipt before it can discard its local copy. A worker may stop after decoding or after any chunk. This installation belongs to one user, with one server and one worker on an ARM64 host.

## Decision

Use FastAPI, local files and SQLite in WAL mode. Write each original to a temporary file, compute SHA-256, flush the file, and rename and flush the parent directory before committing the note and first runs. Deduplicate inside the write transaction by SHA-256. An interruption before the database commit can leave an unreferenced original for recovery. Only a committed note yields a receipt.

Keep note and run metadata, hand edits and chunk checkpoints in SQLite until a user deletes the note. Key chunks by run and position. Store settings per installation. Use a bearer token for access and bind the service to loopback. The API writes a change event with each user-visible state change and retains about 16,000 recent events. A client with an older cursor refreshes its list.

Run inference in a separate process. A host file lock permits one worker. SQLite leases and heartbeat fencing prevent a late write from taking over a reclaimed run. An expired lease can retry, fall back or fail within a bounded number of attempts. Store decoded audio in disposable work directories and re-decode after a crash. Persist completed chunks so re-decoding does not repeat their inference.

## Tradeoffs

A single filesystem and database keep operations small and avoid a broker. This setup needs filesystem backups to recover from drive loss. Original storage grows as notes arrive. Individual upload and decode limits bound per-note cost. Separate database and file commits can leave unreferenced files. A hosted deployment with multiple writers on different machines would need a shared durable file store and a different queue.

Scriberr and AnySub cover local transcription and file organization. Adopting either would still require replacing key parts of its upload and run flow. Speaches is a compatible optional inference service. The source comparison is in [reuse.md](../reuse.md).
