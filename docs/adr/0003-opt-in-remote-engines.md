# 0003. Keep remote engines opt-in

Status: Accepted on 2026-12-28.

## Context

Quick and Better must run on the user's ARM64 host. Best should collect queued notes into a private Kaggle T4 session without keeping it alive between batches. An engine failure should leave the original and any previous transcript usable.

## Decision

Model IDs, revisions and language overrides live in the runtime model file. Local, OpenAI-compatible, Sarvam, Kaggle and fake adapters return the same timed chunk result. OpenAI-compatible and Sarvam engines require their own configured keys and explicit selection. Best uses Kaggle only when a notebook and nonzero daily ceiling are configured. The worker verifies the notebook's private flag before uploading audio.

Use kaggle-compute for the interactive session. Send compressed chunks under opaque run and chunk IDs. Copy results as checkpoints and match them by ID. Limit the pending volume in each session. A long run can span successive sessions without repeating completed chunks. Reserve time under a rolling 24-hour ceiling before requesting a session.

A detached supervisor keeps the runner's session records under Likho's data directory and requests cleanup even if the worker dies. It has an outer deadline, never asks to retain a session, and retries cancellation of recorded sessions before starting a new one. If the upstream API cannot cancel a session, pause further Kaggle work until recovery succeeds. Local Better is the fallback for a failed remote run. Keep a completed Quick preview available when the primary run has no result.

## Tradeoffs

Kaggle's experimental session API can accept cancellation without proving that the GPU allocation ended. Keep the cancellation state in the runner log and retry known orphaned sessions. Network outages can delay recovery. A conservative time reservation can send a job to local inference before the full daily allocation is spent.
