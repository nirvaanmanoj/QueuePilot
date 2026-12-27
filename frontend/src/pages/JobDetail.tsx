import { useState } from "react";
import { Link, useParams } from "react-router";

import { useAssignJob, useJob, useRetryJob, useTaskTypes, useWorkers } from "../api/hooks";
import type { JobDetail as Job } from "../api/types";
import { Result } from "../components/Result";
import { TaskName } from "../components/TaskList";
import { Button, ErrorNotice, Heading, Notice } from "../components/ui";
import { fromJob, toTarget, WhoPicker } from "../components/WhoPicker";
import { formatDateTime, formatDuration, timeAgo } from "../lib/format";
import { assignedTo, eventWords, nobodyFor, OUTCOME_WORD, plainError, STATUS_TONE, STATUS_WORD } from "../lib/words";

const isWaiting = (job: Job) => job.status === "PENDING" || job.status === "QUEUED" || job.status === "RETRYING";

function Reassign({ job }: { job: Job }) {
  const [who, setWho] = useState(fromJob(job));
  const assign = useAssignJob();
  return (
    <form
      className="max-w-sm"
      onSubmit={(e) => { e.preventDefault(); assign.mutate({ id: job.id, target: toTarget(who) }); }}
    >
      <label htmlFor="who" className="mb-1 block">Give it to</label>
      <WhoPicker id="who" value={who} onChange={setWho} warn={who !== fromJob(job)} />
      <Button type="submit" className="mt-3" disabled={who === fromJob(job) || assign.isPending}>Change</Button>
      {assign.error && <div className="mt-3"><ErrorNotice error={assign.error} /></div>}
    </form>
  );
}

function Input({ job }: { job: Job }) {
  const { data: types } = useTaskTypes();
  const fields = types?.find((t) => t.job_type === job.job_type)?.fields ?? [];
  const given = fields.filter((f) => job.payload[f.name] !== undefined);
  if (given.length === 0) return null;
  return (
    <section>
      <Heading>What was asked for</Heading>
      <dl className="space-y-3 pt-2">
        {given.map((f) => {
          const value = job.payload[f.name];
          return (
            <div key={f.name}>
              <dt className="text-soft">{f.label}</dt>
              <dd className="max-h-60 overflow-auto break-words whitespace-pre-wrap">{typeof value === "boolean" ? (value ? "Yes" : "No") : String(value)}</dd>
            </div>
          );
        })}
      </dl>
    </section>
  );
}

export function JobDetail() {
  const { id = "" } = useParams();
  const { data: job, error } = useJob(id);
  const { data: workers } = useWorkers();
  const retry = useRetryJob();

  if (error && !job) return <ErrorNotice error={error} />;
  if (!job) return <p className="text-soft">Loading…</p>;

  const stuck = isWaiting(job) ? nobodyFor(job, workers) : "";
  const gaveUp = job.status === "DEAD";
  const badInput = job.status === "FAILED";

  return (
    <div className="space-y-10">
      <div>
        <Link to="/jobs" className="underline underline-offset-4">All tasks</Link>
        <h1 className="mt-4 line-clamp-2 text-2xl leading-snug sm:text-[2rem]"><TaskName job={job} /></h1>
        <p className="mt-2">
          <span className={STATUS_TONE[job.status]}>{STATUS_WORD[job.status]}</span>
          <span className="text-soft">
            {" "}· for {assignedTo(job).toLowerCase() === "anyone" ? "anyone" : assignedTo(job)} · added {timeAgo(job.created_at)}
            {job.status === "PENDING" && ` · starts ${formatDateTime(job.run_at)}`}
            {job.duration_ms !== null && ` · took ${formatDuration(job.duration_ms)}`}
          </span>
        </p>
      </div>

      {stuck && <Notice tone="warn">{stuck}</Notice>}

      {job.result && <section><Heading>Result</Heading><div className="pt-3"><Result result={job.result} /></div></section>}

      {job.last_error && job.status !== "COMPLETED" && (
        <Notice tone={gaveUp || badInput ? "bad" : "warn"}>
          <p>{plainError(job.last_error)}</p>
          {job.status === "RETRYING" && <p className="text-soft">QueuePilot will try again by itself.</p>}
          {badInput && (
            <p className="mt-3">
              Trying again won't help, because the details would be the same.{" "}
              <Link to="/submit" state={{ job_type: job.job_type, payload: job.payload }} className="underline underline-offset-4">Fix and add again</Link>
            </p>
          )}
          {gaveUp && (
            <div className="mt-3">
              <Button disabled={retry.isPending} onClick={() => retry.mutate({ id: job.id, extraAttempts: 3 })}>Try again (3 more tries)</Button>
            </div>
          )}
          {retry.error && <p role="alert" className="mt-2 text-bad">{retry.error.message}</p>}
        </Notice>
      )}

      {isWaiting(job) && <Reassign key={fromJob(job)} job={job} />}

      <div className="grid gap-10 md:grid-cols-2">
        <Input job={job} />
        <section>
          <Heading>What happened</Heading>
          <ol className="pt-2">
            {job.events.map((e, i) => (
              <li key={i} className="grid grid-cols-[5.5rem_1fr] gap-3 py-1">
                <span className="text-soft tabular-nums" title={formatDateTime(e.created_at)}>{timeAgo(e.created_at)}</span>
                <span className="first-letter:uppercase">{eventWords(e)}</span>
              </li>
            ))}
          </ol>
        </section>
      </div>

      {job.attempt_history.length > 0 && (
        <section>
          <Heading>Tries ({job.attempts} of {job.max_attempts})</Heading>
          <ul>
            {job.attempt_history.map((a) => (
              <li key={a.attempt_number} className="grid grid-cols-[1fr_auto] gap-x-6 border-b border-line py-2.5 sm:grid-cols-[9rem_9rem_1fr_6rem]">
                <span>{a.outcome ? OUTCOME_WORD[a.outcome] : "In progress"}</span>
                <span className="truncate text-soft">{a.worker_id}</span>
                <span className="order-last col-span-2 text-soft sm:order-none sm:col-span-1">{plainError(a.error)}</span>
                <span className="hidden text-right text-soft tabular-nums sm:block">{formatDuration(a.duration_ms)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}

      <details>
        <summary className="cursor-pointer underline underline-offset-4">Technical details</summary>
        <pre className="mt-3 max-h-96 overflow-auto border border-line bg-wash p-3 font-mono text-sm break-words whitespace-pre-wrap">
          {JSON.stringify({
            id: job.id, type: job.job_type, status: job.status, priority: job.priority,
            timeout_seconds: job.timeout_seconds, run_at: job.run_at, reference: job.idempotency_key,
            payload: job.payload, result: job.result, error: job.last_error,
          }, null, 2).replaceAll("\\n", "\n    ")}
        </pre>
      </details>
    </div>
  );
}
