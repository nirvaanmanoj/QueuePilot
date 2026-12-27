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
(2026-11-27) and a redesigned website with task assignment (2026-12-25).
314 backend and 33 frontend tests pass.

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

**Starting it from Claude's tools:** use `Invoke-CimMethod Win32_Process Create`
(hidden, output `*>` to a log file), then wait for that process id. Processes started with
`Start-Process` seem to belong to Claude's session: on 2026-12-25 everything was
force-closed when a session ended and the user found the page dead. Calling the scripts
directly hangs the tool (children inherit its output pipe), and `TaskStop` on a
command that started services can kill them. If the page won't open, check
the ports first; usually nothing is running.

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
| After a reboot a saved pid may belong to another program | `Get-Running` in `queuepilot.ps1` compares start times |
| Python on Windows can lack root certificates | `web.check` adds the `certifi` list (never disable checking) |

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
- Schema drift: `alembic check`. Migrations: 0001 (schema), 0002 (max_attempts ≤ 1000),
  0003 (role, assigned_worker).
- Faster: run the suite as two halves at once (test_reliability + test_worker, and the
  rest), giving the second `POSTGRES_DB=queuepilot_b_test REDIS_KEY_PREFIX=queuepilot-btest`.

## Code map

```
backend/app/queue/claiming.py   the critical SQL: claim (SKIP LOCKED), finish/fail (fenced by lease_token), renew, reaper lock
backend/app/worker/main.py      worker loop: claim, child-process run, timeouts, lease renewal, heartbeats, graceful drain
backend/app/worker/executor.py  EXECUTOR_MODE: pool (default; warm reused processes, replaced on
                                timeout/crash, recycled every 100 jobs) or process (fresh per job); orphan guard
backend/app/dispatcher/main.py  promote PENDING/RETRYING -> QUEUED, reap expired leases
backend/app/services/           submission (idempotency + fingerprint), queries, manual retry
backend/app/handlers/           registry, tasks.py (text/data/web), document.process, demo.*, catalog.py (forms), examples.py
backend/app/api/                routes, error format, ObservabilityMiddleware (request id, metrics)
backend/app/metrics.py          Prometheus metrics + DB-backed state gauges
frontend/src/                   React dashboard (TanStack Query polling every 2 s)
demo/simulate_documents.py      500-doc chaos simulation with invariant checks
scripts/                        queuepilot.ps1, services.ps1, check-all.ps1, run-workers.ps1, run-dispatcher.ps1
```

## Website and tasks

- Look (approved by the user, who disliked the "AI-generated" style): a plain work log.
  White/near-black page, thin rules, one green, IBM Plex Sans. **No** cards, pills, icon
  rows, gradients or grids of number tiles. Colours are tokens in `frontend/src/index.css`.
- Words: "task" not job, "Needs attention" not dead letter; no jargon. All wording lives in
  `frontend/src/lib/words.ts`.
- Never show process ids or hostnames. Workers have names: Ana (writer, general), Ben (data,
  web); names and roles are set in `queuepilot.ps1`.
- New task type = a handler, an entry in `handlers/catalog.py` and an example maker in
  `handlers/examples.py`; the form builds itself from `GET /task-types`. The example button
  must give a **different example on every click** (n counts up; a test checks this) and
  picks the matching role.
- The worker list lives on its own page (`/workers`, linked only from the footer); keep it
  off the dashboard.
- The right worker must do **better** work (user request): handlers check `ctx.expert` (worker
  has the task's role) and do more, never fake slowness for others. `expert_adds` in
  `catalog.py` describes the extra; it feeds the result's note, the form's hint and `/workers`.
  A test compares expert and basic results on the examples. The form starts on the right role.
- Roles are in `backend/app/roles.py` (labels repeated in `words.ts`).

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

## Open items (as of 2026-12-25)

1. Docker Compose, Dockerfiles and CI have never been executed (no Docker).
2. The user asked on 2026-12-27 to put the project on GitHub; check `git remote -v` to see
   whether that has happened.

Ask before committing new work.
