# QueuePilot architecture

QueuePilot runs background jobs reliably: every accepted job is executed **at
least once**, survives worker crashes, is retried with backoff, and ends in a
final state you can inspect. This document explains how, and why it is built
this way.

## 1. Components

```mermaid
flowchart TB
    client["Client / demo / dashboard"] -->|REST + Idempotency-Key| api["FastAPI API"]
    api -->|"INSERT job (source of truth)"| pg[("PostgreSQL")]
    api -.->|"wake-up token, after commit"| redis[("Redis")]
    dispatcher["Dispatcher<br/>promote due jobs · reap expired leases"] --> pg
    dispatcher -.-> redis
    redis -.->|BLPOP doorbell| workers
    subgraph workers["Worker processes ×N"]
        w["supervisor loop<br/>claim · renew lease · record"] --> c["pool of warm job processes"]
    end
    workers -->|"claim / renew / finish (fenced)"| pg
    workers -.->|heartbeat (TTL)| redis
    dash["React dashboard"] -->|polls /api| api
    prom["Prometheus"] -->|scrapes /metrics| api & dispatcher & workers
```

| Component | Responsibility | State it owns |
|---|---|---|
| **PostgreSQL** | The source of truth: jobs, attempts, timeline, results | Everything durable |
| **API** (FastAPI) | Validate, deduplicate (idempotency), persist, report | None (stateless, scale freely) |
| **Dispatcher** | Move PENDING/RETRYING → QUEUED when due; recover RUNNING jobs whose lease expired | None |
| **Workers** | Claim jobs atomically, run each in a child process, renew leases, record outcomes | Only in-flight child processes |
| **Redis** | Wake-up signals ("doorbell"), worker heartbeats | Nothing that matters if lost |
| **Dashboard** | Live view, retry actions | None |
| **Prometheus** | Metrics history and alert rules | Time series |

**Key decision: Redis never holds a job.** If Redis loses every key, nothing
is lost or run twice: workers fall back to polling PostgreSQL every
`POLL_INTERVAL_SECONDS`, and heartbeats are only for visibility. That avoids
the *dual-write problem* (two stores that can disagree about whether a job exists).

## 2. Job lifecycle

```mermaid
stateDiagram-v2
    [*] --> PENDING: submitted with future run_at
    [*] --> QUEUED: submitted, due now
    PENDING --> QUEUED: dispatcher, run_at reached
    QUEUED --> RUNNING: worker claims (lease + token)
    RUNNING --> COMPLETED: success
    RUNNING --> RETRYING: error / timeout / lease expired, attempts left
    RETRYING --> QUEUED: dispatcher, backoff elapsed
    RUNNING --> DEAD: attempts exhausted (dead-letter queue)
    RUNNING --> FAILED: PermanentError (never retried)
    RUNNING --> QUEUED: worker shut down mid-job
    DEAD --> QUEUED: manual retry (+N attempts)
    FAILED --> QUEUED: manual retry
    COMPLETED --> [*]
```

Every transition is one SQL statement guarded by the current status (and, for
anything after a claim, the lease token), and each writes a `job_events` row
in the same statement, so the timeline can never disagree with the status.

## 3. Database schema

| Table | Purpose | Notable constraints |
|---|---|---|
| `jobs` | Current state of each job | `UNIQUE(idempotency_key)`; `CHECK` priority 0–9, attempts ≥ 0; **`CHECK (status <> 'RUNNING' OR lease present)`**; partial indexes for the claim, due and reaper queries; trigger keeps `updated_at` correct even for raw SQL |
| `job_attempts` | One row per execution attempt (retry history) | `UNIQUE(job_id, attempt_number)`; outcome SUCCEEDED / ERROR / TIMEOUT / LEASE_EXPIRED / CANCELLED |
| `job_events` | Append-only status timeline | FK, cascade delete |
| `processed_documents` | Output of the demo handler | PK `document_id` makes the handler idempotent |

The dead-letter queue is **not a table**: it is `status = 'DEAD'` plus
`dead_lettered_at`. One source of truth: a job can't be "in the DLQ" and
"running" at once because two tables disagreed.

## 4. Atomic claiming

```sql
WITH picked AS (
    SELECT id FROM jobs
     WHERE status = 'QUEUED' AND run_at <= now()
       AND (assigned_worker IS NULL OR assigned_worker = :worker)   -- routing
       AND (role IS NULL OR role = ANY(:roles))
     ORDER BY priority DESC, run_at
     LIMIT :free_slots
       FOR UPDATE SKIP LOCKED            -- rows another worker is claiming are skipped
), claimed AS (
    UPDATE jobs SET status = 'RUNNING', lease_owner = :worker,
                    lease_expires_at = now() + :lease, lease_token = lease_token + 1,
                    attempts = attempts + 1, started_at = now()
      FROM picked WHERE jobs.id = picked.id
    RETURNING ...
)
-- + INSERT job_attempts, INSERT job_events, in the same statement
```

* `FOR UPDATE SKIP LOCKED` lets many workers claim at the same time without
  blocking each other, and without two of them getting the same row.
* One statement = one transaction: the claim, the attempt row and the event
  all happen together or not at all.
* All times use the **database clock** (`now()`), so worker clock skew can't
  make a lease look valid or expired when it isn't.

**Routing.** `role` and `assigned_worker` (at most one, enforced by a CHECK) limit
who may claim a job; both NULL means anyone. A worker without `--roles` covers
every role. Jobs waiting for an absent worker don't block others: the query skips
them. `POST /jobs/{id}/assign` changes the target while a job is still waiting.
A wake-up token isn't addressed, so a routed job can wait up to
`POLL_INTERVAL_SECONDS` when the token wakes the wrong worker.

**Skill.** The worker sets `JobContext.expert` when the job type's catalogue role is
one of its own; handlers do their thorough version only then. Otherwise the
result carries a `note` saying what the specialist would have added.

Tested by 8 threads racing over 300 jobs (each claimed exactly once) and 3
real worker processes over 150 jobs.

## 5. Leases, fencing and crash recovery

```mermaid
sequenceDiagram
    participant W1 as Worker 1
    participant DB as PostgreSQL
    participant D as Dispatcher
    participant W2 as Worker 2
    W1->>DB: claim job (token 7, lease 30s)
    loop every lease/3
        W1->>DB: renew WHERE token = 7
    end
    Note over W1: crashes / freezes
    D->>DB: lease expired? → attempt LEASE_EXPIRED, job RETRYING
    D->>DB: backoff elapsed → QUEUED
    W2->>DB: claim job (token 8)
    W2->>DB: complete WHERE token = 8 ✓
    Note over W1: wakes up (zombie)
    W1->>DB: complete WHERE token = 7 → 0 rows, discarded
```

* **Lease**: a claim is valid until `lease_expires_at`; workers renew every
  `LEASE_SECONDS / 3` in one UPDATE for all their jobs.
* **Fencing token**: `lease_token` increments on every claim, and every later
  write includes `AND lease_token = :mine`. A stale owner's write matches 0 rows.
* **Reaper** (in the dispatcher): RUNNING jobs whose lease expired are failed
  with `LEASE_EXPIRED` and go through the normal retry decision. It uses
  `SKIP LOCKED` too, so several dispatchers can run safely: no leader election.
* **Orphan guard**: each job process watches its parent and exits if the
  worker dies, so a killed worker never leaves unsupervised work behind.
* A worker that finds its lease was lost while renewing kills that job at once.

## 6. Retries, timeouts, dead-letter

`delay = min(BACKOFF_MAX, BACKOFF_BASE × 2^(attempt−1)) × random(0.5, 1.0)`:
exponential, capped, with jitter so that a burst of failures doesn't retry in
lock-step (thundering herd). One SQL statement records the failed attempt and
decides: `PermanentError` → **FAILED**; attempts exhausted → **DEAD**;
otherwise → **RETRYING** at `now() + delay`.

Timeouts are real: jobs run in child processes, never threads, because a
Python thread can't be killed safely and a process can. There are two modes
(`EXECUTOR_MODE`):

* **`pool` (default)**: each worker keeps one warm process per slot with the
  libraries already loaded, and reuses it for job after job. A process is
  **killed and replaced** on timeout or lost lease, **replaced** if it
  crashes, and **retired** after `POOL_MAX_JOBS_PER_PROCESS` jobs (100) to
  bound memory leaks and leftover state.
* **`process`**: a brand-new process per job: strongest isolation, slower.

A job's **timeout clock starts when its process reports it has begun the
handler**, not when the job was handed over, so process start-up on a busy
machine never counts against the job. A process that hasn't started within
60 s is killed and the attempt retried.

Measured on the same machine (2 workers × 4 slots):

| | process per job | pool |
|---|---|---|
| Overhead per no-op job | 777 ms | 16 ms |
| No-op jobs / s | 9.8 | 56 |
| Documents / s (p95 latency) | 2.9 (4.3 s) | 24.9 (0.53 s) |
| 500 docs under chaos | 245 s | 58 s |

## 7. Idempotency and delivery semantics

* **Submission** is idempotent: `Idempotency-Key` + unique constraint +
  `INSERT … ON CONFLICT DO NOTHING` + a SHA-256 fingerprint of the request
  (same key + same content → replay `200`; different content → `409`).
  20 identical concurrent requests create exactly one job.
* **Execution** is **at-least-once**. A job can run again if its worker dies
  after doing the work but before recording it, so handlers must be idempotent
  (e.g. upsert on a natural key). Full discussion: [SEMANTICS.md](SEMANTICS.md).

## 8. Observability

* **Structured JSON logs** with `job_id`, `worker_id`, and a `request_id` on
  everything logged during an API request (`X-Request-ID`, propagated by nginx).
* **Prometheus**: each process exposes counters/histograms (HTTP traffic,
  executions by outcome, execution time, lease renewals/losses, promotions,
  recoveries). The API also exposes **state gauges read from PostgreSQL at
  scrape time** (jobs per status, oldest queued job age, live workers).
  Labels are bounded (route templates, job types), never ids.
* **Alert rules**: API down, no live workers with jobs waiting, queue falling
  behind, dead-letter growing, high failure rate, workers crashing.
* **Heartbeats**: workers refresh a Redis key with a 6 s TTL; the dashboard's
  Workers panel lists who's alive and what they're running.

## 9. Known limitations and next steps

| Limitation | Why it's acceptable here | What production would add |
|---|---|---|
| Pool processes are reused, so one job's global state could leak into the next | Recycled every 100 jobs; `EXECUTOR_MODE=process` for full isolation | Per-handler isolation settings |
| Each document job opens its own DB connection | Cheap at this scale | A connection kept per pool process |
| Polling dashboard (2 s) | Simple and robust | Server-sent events / WebSockets |
| Idempotency keys kept forever | Small scale | Expire after 24 h |
| Strict priority can starve low-priority jobs | Documented trade-off | Priority aging |
| Single PostgreSQL | It's the source of truth; vertical scaling goes far | Replicas for reads, partitioning `job_events` by time |
| Counters reset when a process restarts | `rate()`/`increase()` handle resets | Same |
