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
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Components, state machine, schema, claiming, leases, recovery |
| [docs/SEMANTICS.md](docs/SEMANTICS.md) | Exactly what is guaranteed (at-least-once) and how to write idempotent handlers |
| [docs/INTERVIEW_GUIDE.md](docs/INTERVIEW_GUIDE.md) | How to explain the project, and answers to likely questions |

## Quickest start (Windows)

Double-click **`Start QueuePilot.bat`** in the project folder. Everything
starts invisibly in the background and the dashboard opens in your browser.
Double-click **`Stop QueuePilot.bat`** to stop it. (One-time setup first:
`scripts\services.ps1 init`, see below.)

New to the project? Read [docs/STUDY_GUIDE.md](docs/STUDY_GUIDE.md).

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
| POST | `/jobs` | Submit (`job_type`, `payload`, `priority` 0–9, optional `run_at`, `max_attempts`, `timeout_seconds`; header `Idempotency-Key`) |
| GET | `/jobs/{id}` | Job with attempt history and timeline |
| GET | `/jobs?status=&job_type=&limit=&cursor=` | List, newest first, cursor-paginated |
| POST | `/jobs/{id}/retry` | Retry a FAILED/DEAD job (`{"extra_attempts": 3}`) |
| GET | `/dead-letter` · POST `/dead-letter/retry` | Dead-letter queue, bulk retry |
| GET | `/stats/summary` · `/events/recent` · `/workers` · `/job-types` | Monitoring |
| GET | `/health/live` · `/health/ready` · `/metrics` | Health, Prometheus |

Job types: `document.process` (the demo), and `demo.echo`, `demo.sleep`,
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
