# QueuePilot

A reliable background-job execution platform: **FastAPI + PostgreSQL + Redis**,
multiple worker processes with leases and fencing tokens, retries with
exponential backoff, a dead-letter queue, idempotent submission, a live
**React** dashboard, **Prometheus** metrics and alerts, and a chaos-tested
document-processing demo.

> **500 documents, a worker hard-killed every 5 s (41 kills): 0 jobs lost,
> 0 duplicate results.** Run it yourself with `demo\simulate_documents.py`.

| Doc | What's in it |
|---|---|
| [docs/STUDY_GUIDE.md](docs/STUDY_GUIDE.md) | **Start here.** Everything explained for a beginner: the analogy, the life of a job, the core ideas, the demo, the real bugs |
| [docs/INTERVIEW_GUIDE.md](docs/INTERVIEW_GUIDE.md) | How to pitch the project, and answers to the questions you'll be asked |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, state machine, schema, claiming, leases, recovery, performance |
| [docs/SEMANTICS.md](docs/SEMANTICS.md) | Exactly what is guaranteed (at-least-once) and how to write idempotent handlers |

## Quickest start (Windows)

Double-click **`Start QueuePilot.bat`** in the project folder. Everything
starts invisibly in the background and the dashboard opens in your browser.
Double-click **`Stop QueuePilot.bat`** to stop it. (One-time setup first:
`scripts\services.ps1 init`, see below.)

## Adding a task

Open the website and choose **Add a task**. Pick what you need, press **Give me an
example** (a new one every click) or fill in the form yourself, and choose who
should do it.

| Task | What anyone can do | Best done by | What only they add |
|---|---|---|---|
| Analyse text | Word count and reading time | Writer | Key sentence, most used words, questions asked, how easy it reads |
| Clean up a list | Removes exact duplicates and blank rows | Data clerk | Sees through capitals and spacing; points out typos, bad emails, missing columns |
| Compare two lists | What's in both, and what's missing from each | Data clerk | Matches despite capitals, spacing or a one-letter slip |
| Check a website | Is it up, and how fast did it answer? | Web checker | Visits three times, page title, certificate expiry |
| Find broken links | Tries the first 5 links on a page | Web checker | Tries 30, and tries failures again |
| Split people into teams | Shares names out evenly, in list order | General | Mixes them at random, suggests leaders |
| Process a document (simulated) | Pretend work, to see how jobs are shared out | General | Says what it's mostly about |

*Who should do it* starts on the right role, and can be anyone, a role, or one worker
by name. If somebody else does it, the result says what was left out. If that person
isn't running the task waits, says so, and can be given to someone else. The
standard two workers are **Ana** (writer, general) and **Ben** (data clerk, web
checker); `-Workers 1` to `4` splits the roles differently, always covering all. The
**About the workers** link at the foot of every page lists them and what they do.

**Adding a new kind of task** takes no website changes: write a
`@handler("my.task")` function in `backend/app/handlers/`, describe its form
in `catalog.py` (with `expert_adds` and a check of `ctx.expert` if one role should do it better), and add an example maker in `examples.py` (all in that folder).

## Learn and explain the project

A summary of the [study guide](docs/STUDY_GUIDE.md) and the
[interview guide](docs/INTERVIEW_GUIDE.md). Read those for the full versions.

### The pitch

**30 seconds:** *"QueuePilot is a background-job platform I built to understand
reliable distributed execution. PostgreSQL is the source of truth; workers
claim jobs atomically with `SELECT … FOR UPDATE SKIP LOCKED`, hold time-limited
leases with fencing tokens, and a dispatcher recovers jobs from crashed
workers when their lease expires. Failed jobs retry with exponential backoff
and jitter, then go to a dead-letter queue. Submissions are idempotent;
execution is at-least-once, so handlers are idempotent too. I proved it with a
chaos simulation: 500 documents while a worker was hard-killed every 5
seconds: zero jobs lost, zero duplicate results."*

### The office analogy

| Real thing | In the office |
|---|---|
| API | Front desk: takes and checks the forms |
| PostgreSQL | Filing cabinet: if it's not in the cabinet, it didn't happen |
| Redis | Doorbell: "new work!" (only a hint; workers also check the cabinet) |
| Workers | Employees doing the jobs, several at once |
| Lease / fencing token | Sticky note "Ana has this until 3:05" / its ticket number |
| Dispatcher | Manager doing rounds: re-queues due jobs, rescues abandoned ones |
| Dead-letter queue | The "needs a human" tray |

### The life of a job

1. **Submit**: the API validates the job, saves it as QUEUED, *then* rings the doorbell.
2. **Claim**: a worker grabs ready jobs in one atomic SQL statement, with a lease and a new fencing token.
3. **Run**: the job runs in a separate process; the worker renews the lease every 10 s.
4. **Finish**: COMPLETED, written only if the worker's token still matches.
5. **Fail**: RETRYING with growing waits, DEAD after the last attempt, FAILED at once for bad input.
6. **Crash**: the lease expires, the dispatcher records LEASE_EXPIRED, and another worker retries it.

### The seven core ideas (with the term to say)

| Idea | In one line | Interview term |
|---|---|---|
| One place is always right | All job state lives in PostgreSQL; Redis loses nothing if it dies | Single source of truth, no dual writes |
| No two workers take the same job | One atomic statement skips rows others are locking | `FOR UPDATE SKIP LOCKED` |
| Crashed work comes back | Ownership expires unless renewed | Leases + heartbeat renewal, reaper |
| Late workers can't overwrite | Every write checks the current ticket number | Fencing tokens |
| Failures retry politely | 2 s, 4 s, 8 s… with randomness, then a "needs a human" tray | Exponential backoff + jitter, DLQ |
| Duplicates are harmless | Same request twice = one job; a job run twice = one result | Idempotency; at-least-once delivery |
| You can see everything | Live dashboard, metrics over time, alerts, traceable logs | Observability |

### The proof

- **314 backend tests + 33 frontend tests**, many against a real PostgreSQL,
  Redis and real worker processes: crashes, lease expiry, zombie workers,
  retries, timeouts, duplicates (20 identical requests at once → 1 job).
- **Chaos run:** 500 documents with a worker killed every 5 s: **0 lost,
  0 duplicate results**.
- **Performance:** a reusable process pool cut per-job overhead from 777 ms
  to 16 ms (documents 2.9 → 24.9 per second).

### "What was the hardest bug?" (pick one)

- **False timeouts:** 44 of 45 timeouts in a chaos run were false: process
  start-up was eating the jobs' time and causing a cascade. Proved with data,
  fixed, and covered by a test that fails without the fix.
- **Windows Ctrl+C race:** graceful shutdown made jobs look FAILED. Fix: a
  job killed while stopping is "interrupted" and re-queued.
- **Garnet (Redis) bug:** waiters in different databases blocked each other's
  wake-ups; fixed by giving each environment its own key names. The system
  kept working meanwhile, because Redis is only a hint.

### A 5-minute live demo

1. Double-click **Start QueuePilot.bat**; the dashboard opens.
2. **Add a task** → *Clean up a list* → **Give me an example** → **Add task**: the clean list appears.
3. Add one for a **Writer** and one for **Ben**, and see who did each.
4. *Test the system* → *Fail, then succeed*: open it and watch it work on the third try.
5. Under *More options*, add two tasks with the same **reference**: only one is created.
6. *Always fail* with 2 tries → it lands in **Needs attention** → **Try again**.
7. Run `backend\.venv\Scripts\python.exe demo\simulate_documents.py --documents 100`
   and watch workers get killed and jobs recover, ending in **"ALL CHECKS PASSED"**.

**Be honest about limits:** execution is at-least-once, not exactly-once; the
dashboard polls every 2 s; reused pool processes can share leftover state
(recycled every 100 jobs); the Docker setup is written but hasn't been run on
this machine.

## Quick start A: Windows, no Docker (portable services)

From the project folder, in PowerShell:

```powershell
# One-time: random DB password in .env, database cluster, dev + test databases
powershell -ExecutionPolicy Bypass -File .\scripts\services.ps1 init
cd backend; .\.venv\Scripts\python.exe -m alembic upgrade head; cd ..
cd frontend; npm install; cd ..          # first time only

# Each session
powershell -ExecutionPolicy Bypass -File .\scripts\services.ps1 start     # PostgreSQL, Garnet, Prometheus
backend\.venv\Scripts\python.exe -m uvicorn app.api.main:app --app-dir backend   # API on :8000
powershell -ExecutionPolicy Bypass -File .\scripts\run-dispatcher.ps1
powershell -ExecutionPolicy Bypass -File .\scripts\run-workers.ps1 -Count 2
npm --prefix frontend run dev                                              # dashboard on :5173
```

Then open **http://localhost:5173** (dashboard), **http://localhost:8000/docs**
(interactive API) and **http://localhost:9090** (Prometheus).

The portable PostgreSQL 18.3, Garnet (Redis-compatible), .NET runtime and
Prometheus live in `.local\` (git-ignored). Deleting it removes them and all data.

## Quick start B: Docker Compose

```bash
cp .env.example .env        # then set POSTGRES_PASSWORD
docker compose up -d --build
```

Dashboard **http://localhost:3000**, API **http://localhost:8000/docs**,
Prometheus **http://localhost:9090**. Scale with `--scale worker=5`; simulate
crashes with `docker compose kill -s SIGKILL worker`. (Stop the portable
services first; they use the same ports.)

## The demo: 500 documents under chaos

```powershell
backend\.venv\Scripts\python.exe demo\simulate_documents.py               # --documents N, --no-chaos, --seed N
```

Starts a dispatcher and 3 workers (and the API if needed), submits 500
`document.process` jobs with idempotency keys, re-submits 50 (must create 0
jobs) and reuses 5 keys with different content (must get 409), while a chaos
monkey hard-kills a random worker every 5 s and handlers inject transient
errors, crashes, crash-after-write and timeouts. Then it **verifies against
PostgreSQL** that nothing was lost or duplicated and prints a report. Watch it
on the dashboard while it runs.

## Testing

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check-all.ps1                  # everything
powershell -ExecutionPolicy Bypass -File .\scripts\check-all.ps1 -WithSimulation  # + chaos run
```

That runs ruff (lint), `alembic check`, the backend suite (unit tests plus
integration tests against real PostgreSQL/Redis and real worker processes),
and the frontend type check, tests and build. The same checks run in GitHub
Actions (`.github/workflows/ci.yml`) on every push.

Tests cover: successful execution, duplicate submissions (including 20
concurrent), worker crashes (hard kill), lease expiration and renewal, zombie
workers (fencing), automatic retries, retry exhaustion → dead-letter,
timeouts, concurrent workers and claimers, concurrent dispatchers, graceful
shutdown, recovery after restarting all workers, metrics and heartbeats.

## API

| Method | Path | Purpose |
|---|---|---|
| POST | `/jobs` | Submit (`job_type`, `payload`, `priority` 0–9, optional `run_at`, `max_attempts`, `timeout_seconds`, `role` or `assigned_worker`; header `Idempotency-Key`) |
| GET | `/jobs/{id}` | Job with attempt history and timeline |
| GET | `/jobs?status=&job_type=&limit=&cursor=` | List, newest first, cursor-paginated |
| POST | `/jobs/{id}/retry` | Retry a FAILED/DEAD job (`{"extra_attempts": 3}`) |
| POST | `/jobs/{id}/assign` | Give a waiting job to a `role`, an `assigned_worker`, or (`{}`) anyone |
| GET | `/task-types` | Task forms used by the website; `/task-types/{type}/example?n=` makes an example |
| GET | `/dead-letter` · POST `/dead-letter/retry` | Dead-letter queue, bulk retry |
| GET | `/stats/summary` · `/events/recent` · `/workers` · `/job-types` | Monitoring |
| GET | `/health/live` · `/health/ready` · `/metrics` | Health, Prometheus |

Job types: `text.analyse`, `data.clean`, `data.compare`, `web.check`, `web.links`,
`team.split`, `document.process` (the demo), and `demo.echo`, `demo.sleep`,
`demo.flaky`, `demo.fail`, `demo.crash` for exercising the machinery.

## Configuration

All settings are environment variables (see [.env.example](.env.example)):
database and Redis connection, `WORKER_CONCURRENCY`, `LEASE_SECONDS`,
`POLL_INTERVAL_SECONDS`, `SHUTDOWN_GRACE_SECONDS`, `DISPATCH_INTERVAL_SECONDS`,
`DEFAULT_MAX_ATTEMPTS`, `DEFAULT_TIMEOUT_SECONDS`, `BACKOFF_BASE_SECONDS`,
`BACKOFF_MAX_SECONDS`, `REDIS_KEY_PREFIX`, `EXECUTOR_MODE` (`pool` = warm reusable job
processes, the default; `process` = a fresh process per job), `POOL_MAX_JOBS_PER_PROCESS`. No credential has a default in code.

## Layout

```
backend/
  app/api/            FastAPI app, routes, error format, observability middleware
  app/queue/          claiming.py (the SQL), backoff.py, signals.py (Redis doorbell)
  app/worker/         worker loop (leases, timeouts, shutdown) + child-process executor
  app/dispatcher/     promote due jobs, reap expired leases
  app/handlers/       registry, document.process, demo.* handlers
  app/services/       submission (idempotency), queries, manual retry
  app/models.py       tables + enforced invariants      alembic/  migrations
  tests/unit, tests/integration
frontend/             React + TypeScript + Tailwind dashboard (Vite)
demo/                 simulate_documents.py (chaos simulation)
infra/                Prometheus configs + alert rules, Postgres init script
scripts/              services.ps1, run-workers.ps1, run-dispatcher.ps1, check-all.ps1
docs/                 ARCHITECTURE, SEMANTICS, INTERVIEW_GUIDE
```
