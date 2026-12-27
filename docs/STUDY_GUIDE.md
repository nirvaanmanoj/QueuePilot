# QueuePilot study guide: everything you need to explain it

Read this top to bottom once, then use [INTERVIEW_GUIDE.md](INTERVIEW_GUIDE.md)
to rehearse answers. Each idea is explained three ways: **in plain English**,
**how the code does it**, and **the term to say in an interview**.

---

## 1. What QueuePilot is, in one paragraph

Many tasks are too slow or too unreliable to do while a user waits: resizing
images, sending emails, processing uploaded documents. A **background job
system** accepts those tasks, stores them safely, and has separate **worker**
programs do them later, retrying if something goes wrong. QueuePilot is such a
system, built to show it can **survive crashes without losing or duplicating
work**. It includes a live dashboard, metrics, and a demo that processes 500
documents while workers are deliberately killed.

**The one-sentence version:** *"A background-job platform where PostgreSQL is
the source of truth, workers claim jobs atomically and hold leases, crashed
work is recovered automatically, and failures retry with backoff into a
dead-letter queue."*

---

## 2. The office analogy (use it to explain the architecture)

| Real thing | In the office | What it does |
|---|---|---|
| **API** (FastAPI) | Front desk | Takes requests, checks the forms, files them, answers questions |
| **PostgreSQL** | Filing cabinet | Where every job lives. **If it's not in the cabinet, it didn't happen.** |
| **Redis** | Doorbell | Rings to tell workers "new work!" Only a hint: if it breaks, workers check the cabinet every 2 s anyway |
| **Workers** | Employees | Take jobs from the cabinet and do them; several work at once |
| **Lease** | Sticky note "Ana has this until 3:05" | Proves who owns a job; must be refreshed while working |
| **Fencing token** | Ticket number on the sticky note | Only the current ticket holder may hand in results |
| **Dispatcher** | Manager doing rounds | Puts scheduled/retrying jobs back in the ready tray; rescues jobs whose sticky note expired |
| **Dead-letter queue** | "Needs a human" tray | Jobs that failed too many times |
| **Dashboard** | Control-room screen | Shows everything live |
| **Prometheus** | Instrument recorder | Records numbers over time and raises alarms |

```
Client ──► API ──► PostgreSQL ◄── Dispatcher
             │          ▲
             └─► Redis ─┤ (doorbell: wake up!)
                        │
                     Workers ──► pool of warm job processes
Dashboard ──► API          Prometheus ──► /metrics of every process
```

---

## 3. The life of a job (walk through this in interviews)

1. **Submit.** A client sends `POST /jobs` with a type (e.g.
   `document.process`) and data. The API validates it, saves it to PostgreSQL
   as **QUEUED** (or **PENDING** if scheduled for later), *then* rings the
   Redis doorbell.
2. **Claim.** An idle worker wakes up and, in **one SQL statement**, grabs up
   to N ready jobs, marks them **RUNNING**, writes its name and an expiry time
   on them (the **lease**), and increments their **fencing token**.
3. **Run.** Each job runs in its **own child process**. While it runs, the
   worker **renews the lease** every 10 seconds.
4. **Finish.** Success → **COMPLETED** with the result. The update only works
   if the worker's ticket number still matches (**fencing**).
5. **Fail.** Error → if attempts remain, **RETRYING** with a growing wait
   (**exponential backoff**), later put back to QUEUED by the dispatcher. Out
   of attempts → **DEAD** (dead-letter queue). Bad input → **FAILED** at once.
6. **Crash.** If the worker dies, it stops renewing. When the lease expires,
   the dispatcher records **LEASE_EXPIRED** and the job is retried elsewhere.

Every step writes a row to a **timeline** (`job_events`) and every try to
**attempt history** (`job_attempts`). That's what the job detail page shows.

**States:** PENDING → QUEUED → RUNNING → COMPLETED / RETRYING / DEAD / FAILED.

---

## 4. The core ideas

### 4.1 Source of truth
* **Plain:** one place is always right: the filing cabinet.
* **Code:** all job state is in PostgreSQL; Redis only holds hints
  (`app/queue/signals.py`) and heartbeats. Losing Redis loses nothing.
* **Say:** "PostgreSQL is the single source of truth; Redis is an optimisation,
  so I avoid the *dual-write problem*."

### 4.2 Atomic claiming
* **Plain:** two employees can never grab the same form, even at the same instant.
* **Code:** `SELECT … FOR UPDATE SKIP LOCKED` inside one UPDATE statement
  (`app/queue/claiming.py`). Rows another worker is locking are skipped.
* **Say:** "Claiming is atomic with `FOR UPDATE SKIP LOCKED`; tested with 8
  threads racing over 300 jobs: each claimed exactly once."

### 4.3 Leases and crash recovery
* **Plain:** a sticky note with an expiry time. Keep refreshing it while you
  work. If you vanish, it expires and someone else takes over.
* **Code:** `lease_expires_at`; workers renew every `LEASE_SECONDS/3`; the
  dispatcher's **reaper** recovers expired ones.
* **Say:** "Leases with heartbeat renewal; expired leases are reaped and retried."

### 4.4 Fencing tokens
* **Plain:** if a frozen employee wakes up after their job was reassigned,
  their old ticket number is rejected, so they can't overwrite the new result.
* **Code:** `lease_token` +1 on every claim; every write has
  `WHERE lease_token = :mine`; a stale write changes 0 rows.
* **Say:** "Fencing tokens protect against zombie workers."

### 4.5 Retries, backoff, dead-letter queue
* **Plain:** after a failure, wait a bit longer each time (2 s, 4 s, 8 s…),
  with some randomness so everyone doesn't retry at once. After too many
  tries, put it in the "needs a human" tray.
* **Code:** `app/queue/backoff.py`; one SQL statement decides RETRYING / DEAD / FAILED.
* **Say:** "Exponential backoff with jitter to avoid a thundering herd; a DLQ
  for exhausted retries; non-retryable errors fail fast."

### 4.6 Idempotency (two kinds!)
* **Submission:** if a client sends the same request twice (network
  hiccup), we create the job **once**. The `Idempotency-Key` header, a unique
  constraint and `INSERT … ON CONFLICT DO NOTHING`. Same key + different
  content → 409.
* **Execution:** a job can **run twice** (worker dies after doing the work but
  before saying "done"). So handlers are written to be safe to repeat: the
  document handler **upserts** one row per document.
* **Say:** "Submission is idempotent; execution is **at-least-once**, so
  handlers are idempotent. Exactly-once is impossible for external side effects."

### 4.7 Observability
* **Plain:** you can see what's happening now (dashboard), how it changes over
  time (Prometheus), and the details of any request (logs).
* **Code:** Prometheus counters/histograms per process; state gauges read from
  PostgreSQL; JSON logs with `job_id` / `request_id`; Redis heartbeats; 6 alert rules.
* **Say:** "Metrics, logs and alerts on symptoms: queue age, dead-letter growth,
  failure rate, no live workers."

---

### 4.8 Task routing (who may do what)
* **Plain:** every form has an "assigned to" box: anyone, a role ("a writer"),
  or a name ("Ben"). Employees skip forms that aren't for them. If Ben is off,
  his forms wait, and you can hand them to someone else.
* **Code:** `jobs.role` / `jobs.assigned_worker`, checked *inside* the claim
  statement, so it's as race-free as claiming itself. Workers start with
  `--roles writer,general`.
* **Say:** "Capability-based routing, enforced in the atomic claim query."
* **Skill:** anyone can fill in any form, but the right person does it better. A
  writer asked to check a website looks once; the web checker looks three times
  and checks its security certificate too. In code the worker passes the task
  `expert=True` only if the task's role is one of its own, and the task then does
  the thorough version. Nobody is slowed down on purpose; the basic version
  simply does less, and its result says so. (Say: "graceful degradation: a
  non-specialist still gives a useful, clearly labelled result.")
* **A nice detail:** *Split people into teams* is random, but seeded with the
  task's own id, so if a crash makes it run twice the teams come out the same.
  (Say: "deterministic, so it's idempotent.")
* **Trade-off:** the doorbell doesn't know who a job is for, so it may wake the
  wrong worker; the right one then finds the job at its next check (within 2 s).

## 5. Why these technologies

| Choice | Why |
|---|---|
| **FastAPI** | Validation with type hints (Pydantic), automatic API docs |
| **PostgreSQL** | Transactions, constraints, `SKIP LOCKED`: the database enforces correctness |
| **Redis** | Instant wake-up instead of constant polling; self-expiring heartbeats |
| **Processes, not threads** | Timeouts actually work (a process can be killed, a thread can't), and a crash only kills that job |
| **A pool of reusable processes** | Starting a new Python process per job cost ~0.8 s; reusing warm ones cut it to ~16 ms (5–8× more jobs per second). Broken, timed-out or old processes are replaced automatically |
| **SQLAlchemy + Alembic** | Typed models; versioned, reversible schema migrations |
| **React + TanStack Query** | Live dashboard by polling every 2 s, with caching |
| **Prometheus** | Industry standard for metrics and alerting |

---

## 6. The proof: what you can say you tested

* **314 backend tests** (many against a real PostgreSQL and Redis, with real
  worker processes) and **33 frontend tests**.
* Covered: successful runs, duplicate submissions (20 at the same instant →
  1 job), worker crashes (hard kill), lease expiry and renewal, zombie
  workers, retries, retry exhaustion, timeouts, concurrent workers and
  dispatchers, graceful shutdown, restarting all workers mid-run.
* **Chaos simulation:** 500 documents, a worker killed every 5 s (41 kills),
  136 jobs recovered, **0 lost, 0 duplicate results**. 13 documents really ran
  twice, and the idempotent handler absorbed it.

---

## 7. How to demo it live (5 minutes)

1. Double-click **Start QueuePilot.bat**; the dashboard opens.
2. **Add a task** → *Clean up a list* → **Give me an example** → **Add task**.
   The clean list appears on the page. Add another for a **Writer** or **Ben**.
3. *Test the system* → *Fail, then succeed* (fail twice). Open it: it works on
   the third try. Then, under *More options*, use the same **reference** twice:
   only one task is created.
4. *Always fail* with 2 tries → it appears in **Needs attention**; click
   **Try again**.
5. In a terminal, run the chaos demo and watch the dashboard:
   `backend\.venv\Scripts\python.exe demo\simulate_documents.py --documents 100`
   → workers get killed, jobs recover, the report ends with
   **"ALL CHECKS PASSED"**.
6. Optional: http://localhost:9090 (Prometheus) to show metrics and alert rules.

---

## 8. Honest limitations (interviewers love these)

| Limitation | Better version |
|---|---|
| Pool processes are reused, so one job's leftover state could affect the next | Recycled every 100 jobs; `EXECUTOR_MODE=process` gives a fresh process per job |
| Dashboard polls every 2 s | Server-sent events / WebSockets push updates |
| Idempotency keys are kept forever | Expire them after 24 h |
| Strict priority can starve low-priority jobs | Priority aging |
| One PostgreSQL server | Read replicas, archiving old jobs |
| Docker setup written but not yet run on this machine | Run `docker compose up` once Docker is installed |

---

## 9. Real bugs found and fixed (great "hardest bug" stories)

1. **Windows Ctrl+C race.** Ctrl+C reached job processes still starting up,
   so jobs looked FAILED during a graceful shutdown. Fix: a job killed while
   the worker is stopping is "interrupted" and re-queued.
2. **Garnet (Redis) bug.** Two programs waiting on the same key name in
   different databases blocked each other's wake-ups. Found by experiment;
   fixed by giving each environment its own key names. The system kept working
   meanwhile because Redis is only a hint, which proves why that design matters.
3. **Simulator orphan.** The chaos thread could start a replacement worker
   after shutdown, leaving a stray process that stole test jobs. Fixed with a
   lock and a "stopping" flag.
4. **Migration naming bug.** Constraint names were prefixed twice
   (`ck_jobs_ck_jobs_…`); PostgreSQL rolled the failed migration back
   automatically, because schema changes are transactional.

---

5. **False timeouts from the worker pool.** A chaos run showed 45 timeouts
   where only ~1 document was meant to hang. Re-computing each document's
   planned fault proved **44 of 45 were false**. Cause: a job's timeout clock
   started when it was handed to a pool process, so a *replacement* process
   still loading its libraries on a busy laptop used up the job's 5 s, timed
   out, got replaced, and the next job hit the same thing (a cascade). Fix:
   the clock starts only when the process reports it has actually begun the
   job, plus a 60 s limit for processes that never start. A regression test
   **fails without the fix and passes with it**; the same chaos run then had
   1 timeout (the genuine one).

6. **The dispatcher that wasn't there.** After a laptop restart, Windows gave the
   dispatcher's old process number to PostgreSQL, so the start script believed
   the dispatcher was running. Retries would have silently stopped, and "Stop"
   could have killed an unrelated program. Fix: also check that the process
   started before its number was saved. (Say: "PID reuse".)

### Performance story (measure → fix → measure)

* **Measured:** a job that does nothing took 777 ms; >90% of every job was
  starting a new Python process and loading libraries.
* **Fixed:** a pool of warm processes per worker (one per slot), reused job
  after job, killed and replaced on timeout or crash, retired every 100 jobs.
* **Measured again:** 16 ms overhead; 56 tiny jobs/s (was 9.8); 24.9
  documents/s (was 2.9); the 500-document chaos run took 58 s (was 245 s),
  still with 0 lost and 0 duplicates.
* **Plain English:** instead of building a new office room for each task and
  demolishing it after, keep a few rooms ready and only rebuild one if
  something goes wrong in it.

## 10. Glossary

| Term | Meaning |
|---|---|
| **At-least-once** | Every job runs one or more times; never zero |
| **Idempotent** | Doing it twice has the same effect as doing it once |
| **Lease** | Time-limited ownership of a job |
| **Fencing token** | Number that increases on every claim; stale owners are rejected |
| **SKIP LOCKED** | PostgreSQL: skip rows another transaction has locked |
| **Backoff / jitter** | Waiting longer between retries / adding randomness to the wait |
| **Dead-letter queue (DLQ)** | Where permanently failed jobs go for a human |
| **Reaper** | The part that recovers jobs whose lease expired |
| **Heartbeat** | A periodic "I'm alive" signal (here: Redis keys with a short expiry) |
| **Thundering herd** | Many clients retrying at the same moment and overloading something |
| **Transaction** | A group of changes that all happen or none do |
| **Migration** | A versioned script that changes the database structure |
| **p95** | 95% of values are below this (better than an average for latency) |
| **Cardinality** | Number of distinct label values in metrics (keep it bounded) |
| **Process pool** | A fixed set of ready-to-use worker processes, reused instead of started per task |
