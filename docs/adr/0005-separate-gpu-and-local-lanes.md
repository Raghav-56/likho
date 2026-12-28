# 0005. Kaggle work and local work run in separate lanes

Status: Accepted on 2026-12-28.

A Kaggle session can take from two minutes to an hour, most of it waiting. The worker first handled local and Kaggle Runs in one loop, so a `now` note would have waited for a whole GPU session to end. The worker now has two lanes with their own claims and leases: one for local inference, one Run at a time because of memory and CPU, and one that supervises at most one Kaggle session. Both live in the same worker process and share the one-worker lock from [0001](0001-durable-local-queue.md).

Two worker services were the alternative. They would isolate crashes better, but need a second lock, a second unit to monitor and coordination for falling back from Kaggle to local work. The lease already covers a crash of either lane.

## Added on 2026-12-29: what goes into a session, and what comes out

A session takes 96 chunks. The Run that is due first gets all the room it needs, then the next one. Before, every Run got an equal share, so an urgent note could need a second session because a note due tomorrow had taken half of the first. Forecasts count the same 96 chunks.

Each Run's audio travels in its own archive. If a Run is cancelled or deleted before the upload, its archive is emptied, and if no Run is left the session is cancelled. Audio already uploaded stays in the private session until that session ends.

If Kaggle does not confirm that a session closed, the worker keeps trying: after one minute, then less often, up to every 30 minutes. A batch that never reached Kaggle does not count towards the daily limit.
