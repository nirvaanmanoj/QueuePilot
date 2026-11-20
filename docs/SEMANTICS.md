# Delivery semantics: what QueuePilot guarantees (and what it doesn't)

**Short version:** every accepted job is executed **at least once**, and at most
**one** result is ever recorded for each attempt. QueuePilot does **not**
promise exactly-once *execution*. No queue can, for work that has effects
outside its own database. Handlers must therefore be **idempotent**.

---

## 1. What is guaranteed

| Guarantee | How |
|---|---|
| An accepted job is never lost | The job row is committed to PostgreSQL before the API answers `201`. Redis holds no job data. |
| A job is claimed by one worker at a time | `UPDATE … WHERE id IN (SELECT … FOR UPDATE SKIP LOCKED)`: one atomic statement. |
| A crashed worker's job is recovered | Workers renew leases every `LEASE_SECONDS/3`. The dispatcher re-queues RUNNING jobs whose lease expired (`LEASE_EXPIRED`). |
| A stale worker can't overwrite anything | **Fencing token**: every claim increments `lease_token`, and every later write requires `WHERE lease_token = :mine`. |
| A client retry doesn't create a second job | `Idempotency-Key` header + unique constraint + `INSERT … ON CONFLICT DO NOTHING`. |
| A job that keeps failing doesn't retry forever | `max_attempts`, then `DEAD` (dead-letter queue). |

## 2. Where a job can execute more than once

Fencing protects **QueuePilot's own records**. It cannot un-send an email. A job
may run again in these cases:

1. **Crash after the work, before the record.** The handler charged a card,
   then the worker lost power before writing `COMPLETED`. The lease expires and
   the job is retried, so the card is charged again unless the handler is
   idempotent.
2. **Paused worker ("zombie").** A worker freezes (GC pause, VM suspended,
   network partition) for longer than its lease. The job is recovered and run
   by another worker. When the first one wakes, its *result is rejected* by
   fencing, but any external side effect it made while frozen already happened.
3. **Timeout.** The process is killed after `timeout_seconds`. It may have
   finished part, or all, of its external work.
4. **Interrupted shutdown.** A job still running when the shutdown grace
   period ends is stopped and re-queued.

That's why the honest guarantee is **at-least-once**. "Exactly-once" is
achievable only *within a single transactional system*, for example when a
handler's entire effect is a write to the same PostgreSQL database, committed
in the same transaction as the job's state change.

## 3. Writing idempotent handlers

A handler is idempotent if running it twice has the same effect as running it
once. Techniques, from best to worst:

1. **Upsert on a natural key.** The demo document handler writes
   `INSERT … ON CONFLICT (document_id) DO UPDATE …`. Re-processing a document
   updates its single row instead of adding a duplicate (`processing_count`
   shows how many times it really ran).
2. **Pass an idempotency key downstream.** Payment providers and many APIs
   accept one. Use something stable across retries, such as
   `f"{ctx.job_id}"` or a business id from the payload. Don't use the attempt
   number, because it changes on every retry.
3. **Check-then-act inside one transaction** with a unique constraint as the
   final guard.
4. **Raise `PermanentError`** for inputs that can never succeed, so they go to
   `FAILED` instead of being retried pointlessly.

`JobContext` gives every handler `job_id`, `attempt`, `max_attempts`,
`lease_token` and `worker_id` for this purpose.

## 4. Idempotent submission (`Idempotency-Key`)

| Request | Response |
|---|---|
| First `POST /jobs` with key `K` | `201 Created`, new job |
| Same key, **identical** request | `200 OK`, the original job, header `Idempotent-Replayed: true` |
| Same key, **different** request | `409 Conflict` with `existing_job_id` |
| No key | Always a new job |

"Identical" means the same SHA-256 fingerprint of `job_type`, `payload` (key
order ignored), `priority`, `run_at` (compared as an instant), `max_attempts`
and `timeout_seconds`. Concurrent identical requests are safe: PostgreSQL's
unique index lets exactly one insert win, and the rest wait for it, then
replay it.

Keys are kept as long as the job row exists. Production systems often expire
keys after 24 h to bound storage, which is a reasonable trade-off but
deliberately out of scope here.

## 5. Failure outcomes at a glance

| Situation | Attempt outcome | Next job status |
|---|---|---|
| Handler raised, attempts left | `ERROR` | `RETRYING` (backoff), then `QUEUED` |
| Exceeded `timeout_seconds` | `TIMEOUT` | `RETRYING` / `DEAD` |
| Worker died / froze | `LEASE_EXPIRED` | `RETRYING` / `DEAD` |
| Handler raised `PermanentError` | `ERROR` | `FAILED` |
| Last attempt failed | `ERROR`/`TIMEOUT`/`LEASE_EXPIRED` | `DEAD` (dead-letter queue) |
| Worker shut down mid-job | `CANCELLED` | `QUEUED` |
| Human clicked "retry" | — | `QUEUED` with `max_attempts = attempts + N` |
