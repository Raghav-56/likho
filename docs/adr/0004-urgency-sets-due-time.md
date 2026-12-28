# 0004. Urgency sets a due time, separate from quality

Status: Accepted on 2026-12-28. Asked for by the owner: upload, say how urgent it is and how good it should be, and come back later.

Every Run carries an Urgency (`now`, `hour`, `day`) and a Quality, chosen independently. Urgency becomes one stored value, `due_at` (5 minutes, 1 hour or 24 hours after the request), and all ordering uses that value: the queue takes the Run with the earliest due time first. A Kaggle session starts when a waiting Run would miss its due time by waiting longer, or when the waiting audio fills a session. It then takes along every other waiting Run that fits. `now` notes start a session 20 seconds after the last one arrives, and at most a minute after the first, because people often share several voice notes in a row. `day` notes share one and save GPU hours.

A waiting Run with an earlier due time interrupts the local Run in progress between two chunks. Finished chunks are already saved, so the interrupted Run loses only its audio decode and perhaps a model load. This applies to every Urgency, not only `now`: a three-hour recording takes over half an hour on this CPU, long enough to make an `hour` note late behind a `day` one. Two Runs cannot keep interrupting each other, because their due times do not change while they wait.

## Considered options

- **Priority numbers.** Low-priority notes can wait forever unless an ageing rule is added. A due time ages by itself.
- **One "speed" choice combining urgency and quality.** It cannot express "best quality, no hurry", the case where batching saves most.
- **Lower the quality to meet the due time.** Rejected. The person asked for that quality. A late Best Run is shown as late, with its Quick Preview already readable.

## Consequences

A due time is a target. Kaggle can queue for many minutes, so the app shows an estimate and says when a Run is late.
