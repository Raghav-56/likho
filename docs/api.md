# Likho HTTP API

The server listens on `127.0.0.1:8765` by default. Scripts send `Authorization: Bearer TOKEN` with every request. The web app signs in once and uses a session cookie, so `<audio>`, downloads and `EventSource` work directly. A cookie request that changes state must be same-origin. `GET /health`, the sign-in routes and the app's static files need no credentials. Anything else returns 401 without them. A PWA share target can stage shared files in its service worker and then upload them with the usual authenticated request. The phone needs HTTPS for installation, recording and share targets.

Dates are RFC 3339 UTC strings. Segment times and durations are seconds. IDs are opaque strings. Fields shown as `null` may be populated later. API errors have a string `detail` on expected operational errors. FastAPI field validation uses an array in `detail`.

## Choices

| Field | Accepted values | Initial default |
| --- | --- | --- |
| `language` | `auto`, `en`, `hi`, `hinglish` | `auto` |
| `script` | `auto`, `devanagari`, `roman` | `auto` |
| `quality` | `quick`, `better`, `best` | `quick` |
| `urgency` | `now`, `hour`, `day` | `hour` |
| `translate` | boolean | false |
| `preview` | boolean, applies to Best | true |
| `engine` | `local`, `kaggle`, `openai`, `sarvam`, `fake` when enabled | chosen by quality |

Omit a field to use the saved default. Quick and Better choose Local and Best chooses Kaggle. If Kaggle is unavailable or fails, Best can finish with Local Better. Urgency sets `due_at` to 5 minutes, 1 hour or 24 hours after the request. It orders the queue and never changes the quality. The transcript records the actual engine and model and explains the fallback. Translation requires a compatible engine and produces English.

- `GET /api/settings` returns the six defaults as a flat object, plus `engines`, an array of enabled engine IDs, and `max_bytes` and `max_seconds`.
- `PATCH /api/settings` takes a JSON object with any subset of the six defaults and returns the same shape.

## Save and list notes

`POST /api/notes` accepts multipart form data. Append each upload under `files`. Add at most one form field for each choice. A successful request returns HTTP 202.

```json
{
  "items": [
    {"filename": "voice.opus", "duplicate": false, "note": {"id": "…"}, "error": null},
    {"filename": "empty.ogg", "duplicate": false, "note": null, "error": "The file is empty."}
  ]
}
```

The abbreviated `note` here is the full note object below. Each part succeeds or fails on its own. Byte-identical files return the existing note and `duplicate: true`, with its runs and edits. Use rerun to apply new settings to an existing note. The original is durable when a part returns a note ID. Decoding happens in the worker, so corrupt, silent, or over-duration audio can appear as a failed run after upload. The default limits are 200 MB per file and 3 hours of decoded audio. Set `LIKHO_MAX_BYTES` to fit your proxy. For Cloudflare Free, set it below 100 MB and send one Note per request.

`GET /api/notes?q=&limit=50&offset=0` returns `{"items": [Note, …]}`, most recent first. Search covers filenames, transcripts and edits. `limit` accepts 1 to 200. Add `view=summary` for lists: `segments` is empty and each text is cut to 300 characters. `GET /api/notes/{id}` returns one Note.

```json
{
  "id": "…",
  "filename": "voice.opus",
  "content_type": "audio/ogg",
  "size_bytes": 12345,
  "sha256": "…",
  "duration_seconds": null,
  "created_at": "2026-12-28T16:25:00Z",
  "updated_at": "2026-12-28T16:25:00Z",
  "status": "queued",
  "shown_transcript_id": null,
  "transcripts": [
    {
      "id": "…",
      "status": "queued",
      "engine": "local",
      "actual_engine": null,
      "language": "auto",
      "detected_language": null,
      "script": "auto",
      "requested_script": "auto",
      "quality": "quick",
      "urgency": "hour",
      "due_at": "2026-12-28T17:25:00Z",
      "estimated_ready_at": "2026-12-28T16:27:00Z",
      "queue_position": 1,
      "is_preview": false,
      "translate": false,
      "model_id": null,
      "model_revision": null,
      "text": "",
      "edited_text": null,
      "translation": null,
      "segments": [],
      "error": null,
      "fallback_reason": null,
      "attempts": 0,
      "chunks_done": 0,
      "chunks_total": null,
      "created_at": "2026-12-28T16:25:00Z",
      "started_at": null,
      "finished_at": null,
      "elapsed_seconds": null
    }
  ]
}
```

Status values are `queued`, `preparing`, `transcribing`, `waiting_for_gpu`, `done`, `failed`, and `cancelled`. `estimated_ready_at` and `queue_position` are null when unknown or finished. A run is late when `due_at` has passed and it is not finished. The note status describes the latest requested run. While a Best run waits, its Quick preview or an earlier successful run can still be shown. `shown_transcript_id` points at the preferred completed run if one exists. A transcript's `segments` contains `{"start": 0.0, "end": 1.2, "text": "Hello"}` objects. During a run, text and segments can contain completed chunks. After completion `script` reports the output script when it can be determined. `translation` holds the separate English output when requested and supported.

## Run, edit, delete, play and export

| Request | Result |
| --- | --- |
| `POST /api/notes/{id}/rerun` | Takes the choices as a JSON object. Returns the full Note with the new run at HTTP 202. An identical active run is returned once. |
| `PATCH /api/notes/{id}/transcripts/{transcript_id}` | Takes `{"text":"…"}` to save an edit or `{"text":null}` to clear it. Returns the full Note. |
| `PATCH /api/notes/{id}/runs/{transcript_id}` | Takes `{"urgency":"now"}` for an unfinished run. Resets `due_at` from the moment of the change. 409 if the run has finished. Returns the full Note. |
| `PATCH /api/notes/{id}/runs/{transcript_id}` | Takes `{"script":"roman"}`, `devanagari` or `auto`, at any time. A finished transcript is spelled again at once, under the same ID. If it has a hand edit, the edit stays and the new script gets its own transcript. A Best run and its preview change together. 409 for a failed or cancelled run. Returns the full Note. |
| `POST /api/notes/{id}/runs/{transcript_id}/cancel` | Cancels an unfinished run and its preview. Other transcripts stay. Returns the full Note. |
| `DELETE /api/notes/{id}` | Returns 204. Active work loses its claim. |
| `GET /api/notes/{id}/audio` | Original bytes with HTTP range support. The browser's codec support determines whether it can play the original. |
| `GET /api/notes/{id}/export/{format}?transcript_id=…` | Attachment. Formats are `txt`, `srt`, `vtt`, and `json`. Omit the ID for the shown transcript. Returns 409 if neither a completed transcript nor usable partial text is available. |

A rerun that changes only `script` is finished when the response arrives. It has the same effect as the `script` change above.

Text export prefers the hand edit. Captions keep the engine's timed text because a hand edit does not provide new timing. JSON includes both and the transcript's provenance.

## Sign in

| Request | Result |
| --- | --- |
| `POST /api/session` | Takes `{"password":"…"}`. Returns 204 and sets the session cookie, 401 for a wrong password, or 429 with `Retry-After` after repeated failures. |
| `GET /api/session` | Returns `{"signed_in": true}` or 401. |
| `DELETE /api/session` | Signs this browser out, and ends its notifications and live updates. `?all=true` does this for every browser. |

## Queue

`GET /api/queue` returns `{"items": [{"note_id":"…","transcript_id":"…","filename":"…","quality":"best","urgency":"day","status":"waiting_for_gpu","due_at":"…","estimated_ready_at":"…"}], "gpu": {"enabled": true, "active": false, "next_start_at": "…", "hours_left_today": 1.5}, "worker_seen_at": "…"}`, in each lane's work order. `lanes_seen_at` holds separate `local` and `kaggle` timestamps. A value older than a minute means that lane has missed its heartbeat. `worker_seen_at` is the latest of the two.

## Notifications

`GET /api/push/key` returns `{"key":"…"}`, the public VAPID key. `POST /api/push/subscriptions` takes the browser's `PushSubscription` JSON and returns 204. `DELETE /api/push/subscriptions` takes `{"endpoint":"…"}`. The push payload is `{"run_id":"…","note_id":"…","filename":"…","status":"done"}`. Use the Run ID to deduplicate notifications and as the notification tag.

## Live updates

`GET /api/events` opens a server-sent events stream. It emits `event: change` with `data: {"note_id":"…","kind":"updated"}` or `kind: "deleted"`. Fetch the affected note or refresh the list. Event IDs can be sent in the `Last-Event-ID` header on reconnect. With no last ID, open the stream, then fetch a fresh list once it connects. The server sends a comment at least every 15 seconds. If the cursor is too old, it emits `event: reset` with `data: {}` and a fresh event ID. Refresh the list and keep the stream open. `GET /health` returns `status: "ok"` when the server can read the database. It also reports `lanes.local` and `lanes.kaggle` as `running` or `unseen`.

## OpenAI compatibility

`POST /v1/audio/transcriptions` accepts multipart fields `file`, `model`, `language`, `response_format` and an optional `temperature` of 0. Omit `language` for auto. Model aliases are `whisper-1`, `gpt-4o-mini-transcribe`, `quick`, `better` and `best`. The first two select Likho Quick. Supported response formats are `json` (default), `verbose_json`, `text`, `srt`, and `vtt`. With `response_format=verbose_json`, `timestamp_granularities[]=segment` requests segment timestamps. The endpoint saves the note and waits for the selected run. Set `LIKHO_WAIT_SECONDS` below your proxy timeout. If the wait expires, HTTP 504 includes the Note ID and the queue continues. One file per request.
