# Scheduler

Requests are ordered: a read a program waits for, then warm-ups, then fetch-ahead, then background work. One transfer serves
all who wait for the same piece. Workers, requests and bytes in flight are limited; an oversized piece runs alone instead of
blocking forever (proven in `DriverScheduler` and `DriverCoalesce`).
