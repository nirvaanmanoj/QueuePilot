# Explaining QueuePilot in an interview

## The 30-second pitch

> "QueuePilot is a background-job platform I built to understand reliable
> distributed execution. PostgreSQL is the source of truth; workers claim jobs
> atomically with `SELECT … FOR UPDATE SKIP LOCKED`, hold time-limited leases
> with fencing tokens, and a dispatcher recovers jobs from crashed workers when
> their lease expires. Failed jobs retry with exponential backoff and jitter,
> then go to a dead-letter queue. Submissions are idempotent. Execution is
> at-least-once, so handlers are idempotent too. I proved it with a chaos
> simulation: 500 documents while a worker was hard-killed every 5 seconds,
> 41 kills, zero jobs lost, zero duplicate results."

## The 2-minute walkthrough (draw this)

1. **Client → API**: validates, fingerprints the request, `INSERT … ON CONFLICT
   (idempotency_key) DO NOTHING`, commits, *then* pushes a wake-up token to Redis.
2. **Worker**: wakes on the token (or polls), claims N jobs in one statement,
   runs each in its own process, renews leases every lease/3.
3. **Finish**: one guarded UPDATE: `WHERE id = … AND lease_token = :mine`.
4. **Failure**: one statement records the attempt and picks RETRYING / DEAD / FAILED.
5. **Dispatcher**: promotes due jobs; reaps expired leases (crash recovery).
6. **Observability**: dashboard (live state), Prometheus (trends + alerts), JSON logs (detail).

## Questions you will get, with answers

**Why not just use Redis (or RabbitMQ/Kafka) as the queue?**
Jobs need durable state, history and queries ("show me dead jobs of type X").
PostgreSQL gives transactions, constraints and `SKIP LOCKED`, which is enough
for thousands of jobs per second. Redis here is only an optimisation (instant
wake-up), so losing it costs latency, never correctness. At much larger scale
I'd consider a log like Kafka, but then I'd need an outbox to keep it
consistent with the database.

**How do you stop two workers running the same job?**
Claiming is one atomic statement with `FOR UPDATE SKIP LOCKED`: a row locked by
one claimer is invisible to the others. Tested with 8 threads racing over 300
jobs, and 3 real processes over 150 jobs: every job claimed exactly once.

**What happens if a worker crashes mid-job?**
It stops renewing its lease. After `LEASE_SECONDS` the dispatcher's reaper
records the attempt as `LEASE_EXPIRED` and schedules a retry; another worker
picks it up. The job processes of the dead worker exit by themselves (orphan guard).

**What if a worker is only *paused* (GC, VM freeze) and then comes back?**
That's the zombie case. By then its job has a new owner and a new fencing token.
Its "complete" UPDATE says `WHERE lease_token = 7`, the row now has 8, so 0 rows
change and its result is discarded. The worker also notices at its next renewal
and kills the job.

**So is it exactly-once?**
No, and nobody can promise that for external side effects. If the worker sends
an email and dies before recording success, the job runs again. The guarantee
is at-least-once execution and at-most-one *recorded* result per attempt; the
handler must be idempotent. The demo handler upserts on `document_id`; the
simulation showed 13 documents executed twice, and still exactly one row each.

**Why processes instead of threads or asyncio?**
Timeouts. A Python thread can't be killed safely; a process can. It also
contains crashes (segfault, `os._exit`, OOM) to that one job.

**Didn't that make it slow?**
It did at first: starting a fresh process per job cost ~0.8 s, so ~10 no-op
jobs/s. I measured it, then switched to a **pool of warm processes** per
worker that are reused, killed and replaced on timeout or crash, and retired
every 100 jobs. Result: overhead 777 ms → 16 ms, document throughput 2.9 →
24.9/s, and the 500-document chaos run went from 245 s to 58 s with all
invariants still passing. The trade-off is that consecutive jobs share a
process, so leftover global state could leak between them; recycling bounds
that, and a `process` mode keeps full isolation available.

**Why exponential backoff with jitter?**
Without backoff a broken dependency is hammered; without jitter, 500 jobs that
failed together retry together and knock it over again (thundering herd).

**How does idempotent submission work under concurrency?**
The unique constraint is the referee, not application code. "Check then insert"
races; `INSERT … ON CONFLICT DO NOTHING` doesn't. The losing requests read the
winner's row and compare request fingerprints (same → replay 200, different → 409).
Tested with 20 simultaneous identical requests: one 201, nineteen 200s, one job.

**How do you send work to particular workers?**
A job can name a role or a worker, and the claim query only returns jobs the
worker may take. Doing it inside the same atomic statement means there's no
"claimed it, but it wasn't mine" step to undo. Tested with 6 workers racing over
180 jobs, and with a crashed writer's job going only to another writer. The cost:
a job for one worker waits if that worker is away, so the page says so and lets
you reassign it. A worker outside the job's role can still take it if asked to, but
runs a basic version that is labelled as such (graceful degradation); the worker
decides that from its own roles, so the payload can't claim expertise.

**How would you scale it?**
API: stateless, add replicas. Workers: `docker compose up --scale worker=N`.
The database is the bottleneck: tune the partial indexes, batch claims (already
done), archive old jobs/events, add read replicas for the dashboard. Separate
queues per job type if one type shouldn't starve others.

**How do you know it's healthy in production?**
Alert on symptoms: oldest queued job age (are we keeping up?), dead-letter
growth, failure rate, no live workers, jobs recovered from crashed workers.

**What was the hardest bug?**
Pick a real one:
* *Windows Ctrl+C race*: the console signal reached job processes before they
  could ignore it, so jobs looked FAILED during graceful shutdown. Fix: a job
  killed while the worker is stopping is "interrupted" → re-queued.
* *Garnet BLPOP across databases*: waiters on the same key in different DB
  numbers blocked each other's wake-ups; found by an experiment, fixed by
  namespacing keys per environment. The system kept working meanwhile because
  Redis is only a hint, which shows why that design choice matters.
* *False timeouts in the worker pool*: 44 of 45 timeouts in a chaos run were
  false. The timeout clock started at hand-over, so a replacement process
  still starting up on a loaded machine ate the job's time, which caused a
  cascade of replacements. Fixed by starting the clock when the child reports
  "started"; proven by a regression test that fails without the fix.
* *Simulator orphan*: the chaos thread could start a replacement worker after
  shutdown had snapshotted the worker list; fixed with a lock and a stopping flag.

## Numbers worth remembering

| | |
|---|---|
| Tests | 314 backend (unit + integration against real PostgreSQL/Redis), 33 frontend |
| Chaos run | 500 docs: 0 lost, 0 duplicate results (process-per-job: 245 s; worker pool: 58 s) |
| Worker pool speed-up | overhead 777 ms → 16 ms per job; documents 2.9 → 24.9 per second |
| Duplicate storm | 50 re-submissions → 0 new jobs; 5 conflicting reuses → 409 |
| Lease / renewal | 30 s / every 10 s (configurable) |
| Backoff | 2 s × 2ⁿ, capped at 5 min, ×0.5–1.0 jitter |
