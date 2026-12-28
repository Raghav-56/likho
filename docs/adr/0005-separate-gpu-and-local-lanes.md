# 0005. Kaggle work and local work run in separate lanes

Status: Accepted on 2026-12-28.

A Kaggle session can take from two minutes to an hour, most of it waiting. The worker first handled local and Kaggle Runs in one loop, so a `now` note would have waited for a whole GPU session to end. The worker now has two lanes with their own claims and leases: one for local inference, one Run at a time because of memory and CPU, and one that supervises at most one Kaggle session. Both live in the same worker process and share the one-worker lock from [0001](0001-durable-local-queue.md).

Two worker services were the alternative. They would isolate crashes better, but need a second lock, a second unit to monitor and coordination for falling back from Kaggle to local work. The lease already covers a crash of either lane.
