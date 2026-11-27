# QueuePilot: project briefing for Claude

Read this first in every session. It replaces re-reading old chats.
Deeper docs: `README.md` (how to run), `docs/ARCHITECTURE.md` (design),
`docs/SEMANTICS.md` (guarantees), `docs/INTERVIEW_GUIDE.md` (talking points),
`docs/STUDY_GUIDE.md` (beginner explanation of everything; keep it current
when behaviour changes).

## What this is

A reliable background-job platform the user built to learn from and explain in
technical interviews: FastAPI + PostgreSQL (source of truth) + Redis (wake-up
hints and heartbeats only) + worker processes + dispatcher + React dashboard +
Prometheus. All 10 planned phases are **done**, plus a worker process pool
(2026-11-27). 252 backend and 34 frontend tests pass.

## Working with this user

- They're a **beginner**. After any meaningful change, explain it twice: what
  the code does, and the same thing in plain English (the project's analogy:
  API = front desk, PostgreSQL = filing cabinet, Redis = doorbell,
  lease = sticky note, fencing token = ticket number, dead-letter queue = the
  "needs a human" tray). Include the interview term where relevant.
- **Ask before starting big steps.** Present the plan and wait for approval.
- **Never change system settings or install anything globally.** Download tools
  into the project (`.local\`, `.tmp\`), verify checksums, keep everything
  removable.
- Verify for real (tests + a live run) before saying something works; report
  failures honestly.

## Run it

Everything runs as **hidden background processes** (the user asked for no
visible windows). The user starts/stops it by double-clicking
**`Start QueuePilot.bat`** / **`Stop QueuePilot.bat`** in the project folder
(they call `scripts\launch.ps1`, which runs the real work in a separate
invisible PowerShell so closing the window can't kill the services). Same
thing from a terminal:

```powershell
.\scripts\queuepilot.ps1 start      # DBs + API + dispatcher + 2 workers + dashboard
.\scripts\queuepilot.ps1 status
.\scripts\queuepilot.ps1 stop       # add -All to also stop the databases
```

- Dashboard: http://localhost:5173 · API docs: http://localhost:8000/docs · Prometheus: http://localhost:9090
- Logs: `.local\logs\*.log` · PIDs: `.local\pids\*.pid`
- After a laptop restart **nothing is running**; run `start` again.
- Everything: `.\scripts\check-all.ps1` (add `-WithSimulation` for the chaos run)
- Chaos demo: `backend\.venv\Scripts\python.exe demo\simulate_documents.py --documents 100`

When calling these scripts from Claude's tools, launch them via
`Start-Process powershell ... -WindowStyle Hidden -PassThru` with `*>` to a log
file and `WaitForExit()`. Calling them directly hangs the tool, because the
hidden child processes inherit its output pipe. **Never `TaskStop` a command
that started services**: it can kill them.

## Environment (Windows 11, no Docker, no admin)

- Project: `C:\Users\Lenovo\QueuePilot` (git repo, branch `main`, no remote yet).
- **Docker is not installed.** Portable PostgreSQL 18.3, Garnet (a
  Redis-compatible server, which needs the portable .NET 10 in `.local\dotnet`)
  and Prometheus 3.16 live in `.local\`, managed by `scripts\services.ps1`.
  The `docker-compose.yml`, Dockerfiles and `.github/workflows/ci.yml` exist
  but have **never been run**.
- Python 3.13 venv: `backend\.venv\Scripts\python.exe`. Node 26 / npm 11.
- `.env` (git-ignored) holds a random DB password; `.env.example` is the template.

## Gotchas already solved (don't rediscover them)

| Problem | Fix in place |
|---|---|
| `localhost` costs ~2 s per connection (IPv6 tried first) | Use `127.0.0.1` for PostgreSQL and Redis |
| `registry.npmjs.org` is blocked | `frontend/.npmrc` uses `registry.yarnpkg.com` (same packages) |
| pip/temp paths over 260 chars | Set `TEMP`/`TMP`/`PIP_CACHE_DIR` to `C:\Users\Lenovo\QueuePilot\.tmp` when pip-installing |
| PowerShell 5.1 treats a program's stderr as an error | `Invoke-Quiet` in `queuepilot.ps1`; judge programs by exit code |
| Garnet: BLPOP waiters on the same key in different DB numbers block each other | Keys namespaced by `REDIS_KEY_PREFIX` (tests use `queuepilot-test`) |
| Ctrl+C reaches job child processes on Windows | A crash while stopping = "interrupted" → job re-queued |
| Polling a dead child's pipe raises `BrokenPipeError` on Windows | Handled in `executor.py` `_pipe_state()` |
| Git `autocrlf` would break Linux shell scripts | `.gitattributes` keeps LF (CRLF only for `*.ps1`) |
| Every process exports every metric name | Query Prometheus with `sum(...)` |

## Tests

- Backend: `cd backend; .\.venv\Scripts\python.exe -m pytest -q -p no:warnings` (~3 min).
  Integration tests need the services running and use DB `queuepilot_test` +
  Redis DB 15 + key prefix `queuepilot-test`; they never touch dev data.
  They're skipped (not failed) if PostgreSQL is down. **If integration tests
  suddenly all skip or fail together, check for stray worker processes** (e.g.
  `Get-CimInstance Win32_Process -Filter "Name='python.exe'"` matching
  `app.worker`) and whether services are running.
- Frontend: `cd frontend; npx tsc --noEmit -p tsconfig.json; npx vitest run`.
- Lint: `cd backend; .\.venv\Scripts\python.exe -m ruff check app tests ..\demo`.
- Schema drift: `alembic check`. Migrations: 0001 (schema), 0002 (max_attempts ≤ 1000).

## Code map

```
backend/app/queue/claiming.py   the critical SQL: claim (SKIP LOCKED), finish/fail (fenced by lease_token), renew, reaper lock
backend/app/worker/main.py      worker loop: claim, child-process run, timeouts, lease renewal, heartbeats, graceful drain
backend/app/worker/executor.py  EXECUTOR_MODE: pool (default; warm reused processes, replaced on
                                timeout/crash, recycled every 100 jobs) or process (fresh per job); orphan guard
backend/app/dispatcher/main.py  promote PENDING/RETRYING -> QUEUED, reap expired leases
backend/app/services/           submission (idempotency + fingerprint), queries, manual retry
backend/app/handlers/           registry, document.process (idempotent upsert), demo.* handlers
backend/app/api/                routes, error format, ObservabilityMiddleware (request id, metrics)
backend/app/metrics.py          Prometheus metrics + DB-backed state gauges
frontend/src/                   React dashboard (TanStack Query polling every 2 s)
demo/simulate_documents.py      500-doc chaos simulation with invariant checks
scripts/                        queuepilot.ps1, services.ps1, check-all.ps1, run-workers.ps1, run-dispatcher.ps1
```

## Performance (2 workers × 4 slots; benchmark: `.tmpench.py`, needs the system running)

| | process per job (before) | pool (now, default) |
|---|---|---|
| no-op job overhead | 777 ms | 16 ms |
| no-op jobs / s | 9.8 | 56 |
| documents / s (p95) | 2.9 (4.3 s) | 24.9 (0.53 s) |
| 500-doc chaos run | 245 s | 58 s, all checks passed |

Job timeouts are measured from the child's ("started",) message, not hand-over
(fixed 2026-11-27: start-up delays had caused 44/45 false timeouts in a chaos
run). Test aid: env `QUEUEPILOT_TEST_STARTUP_DELAY` makes child processes start late.

Known flake: `test_all_workers_killed_mid_run_then_restarted` failed once in
process mode under heavy load on 2026-11-27 and couldn't be reproduced in 8
reruns (both modes). Investigate if it recurs.

## Open items (as of 2026-11-27)


1. **Paused, waiting for the user:** hiding worker names elsewhere in the
   dashboard. The Processing panel already hides process details (the user
   chose "simple status only"). I then started removing worker names from the
   activity feed and job detail page (`describeEvent()` was added, but nothing
   uses it yet), and the user **stopped those edits**. Don't continue without
   asking; `describeEvent()` may need removing if they don't want it.
2. Docker Compose, Dockerfiles and CI have never been executed (no Docker).
3. No git remote; the user hasn't asked to push anywhere.

Everything else is committed (see `git log`). Ask before committing new work.
