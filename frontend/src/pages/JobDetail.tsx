import { Link, useParams } from "react-router";

import { useJob, useRetryJob } from "../api/hooks";
import type { JobDetail as Job } from "../api/types";
import { OutcomeLabel, StatusBadge } from "../components/StatusBadge";
import { Button, Card, Empty, ErrorNotice, JsonView, Skeleton } from "../components/ui";
import { errorHeadline, formatDateTime, formatDuration, timeAgo } from "../lib/format";

function Field({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">{label}</dt>
      <dd className="mt-0.5 break-all text-sm text-slate-900 dark:text-slate-100">{children}</dd>
    </div>
  );
}

function RetryAction({ job }: { job: Job }) {
  const retry = useRetryJob();
  if (job.status !== "FAILED" && job.status !== "DEAD") return null;
  return (
    <div className="flex items-center gap-3">
      {retry.error && <span className="text-sm text-red-700 dark:text-red-300">{retry.error.message}</span>}
      <Button variant="primary" disabled={retry.isPending} onClick={() => retry.mutate({ id: job.id, extraAttempts: 3 })}>
        {retry.isPending ? "Retrying…" : "Retry (+3 attempts)"}
      </Button>
    </div>
  );
}

export function JobDetail() {
  const { id = "" } = useParams();
  const { data: job, error, isPending } = useJob(id);

  if (error) return <div className="space-y-4"><BackLink /><ErrorNotice error={error} /></div>;
  if (isPending) return <Skeleton className="h-96" />;

  return (
    <div className="space-y-6">
      <BackLink />
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="font-mono text-lg font-semibold">{job.job_type}</h1>
            <StatusBadge status={job.status} />
          </div>
          <p className="mt-1 font-mono text-xs text-slate-500 dark:text-slate-400">{job.id}</p>
        </div>
        <RetryAction job={job} />
      </div>

      {job.last_error && (
        <div className="rounded-lg border border-orange-200 bg-orange-50 px-4 py-3 dark:border-orange-900 dark:bg-orange-950">
          <div className="text-xs font-semibold uppercase tracking-wide text-orange-800 dark:text-orange-300">Last error</div>
          <pre className="mt-1 overflow-x-auto whitespace-pre-wrap font-mono text-xs text-orange-950 dark:text-orange-100">{job.last_error}</pre>
        </div>
      )}

      <Card title="Details">
        <dl className="grid grid-cols-2 gap-x-6 gap-y-4 md:grid-cols-4">
          <Field label="Attempts">{job.attempts} of {job.max_attempts}</Field>
          <Field label="Priority">{job.priority} <span className="text-slate-500">(9 = most urgent)</span></Field>
          <Field label="Timeout">{job.timeout_seconds}s</Field>
          <Field label="Duration">{formatDuration(job.duration_ms)}</Field>
          <Field label="Created">{formatDateTime(job.created_at)}</Field>
          <Field label="Run at">{formatDateTime(job.run_at)}</Field>
          <Field label="Finished">{formatDateTime(job.finished_at)}</Field>
          <Field label="Dead-lettered">{formatDateTime(job.dead_lettered_at)}</Field>
          <Field label="Lease owner">{job.lease_owner ?? "—"}</Field>
          <Field label="Lease expires">{job.lease_expires_at ? timeAgo(job.lease_expires_at) : "—"}</Field>
          <Field label="Idempotency key">{job.idempotency_key ?? "—"}</Field>
        </dl>
      </Card>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card title="Payload"><JsonView value={job.payload} /></Card>
        <Card title="Result">{job.result ? <JsonView value={job.result} /> : <Empty>No result yet.</Empty>}</Card>
      </div>

      <Card title={`Execution history (${job.attempt_history.length} attempt${job.attempt_history.length === 1 ? "" : "s"})`}>
        {job.attempt_history.length === 0 ? <Empty>Not attempted yet.</Empty> : (
          <div className="-mx-4 overflow-x-auto">
            <table className="w-full min-w-[40rem] text-sm">
              <thead>
                <tr className="border-b border-slate-200 text-left text-xs font-medium uppercase tracking-wide text-slate-500 dark:border-slate-800 dark:text-slate-400">
                  <th className="px-4 py-2">#</th><th className="px-2 py-2">Outcome</th><th className="px-2 py-2">Worker</th>
                  <th className="px-2 py-2">Started</th><th className="px-2 py-2 text-right">Duration</th><th className="px-4 py-2">Error</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
                {job.attempt_history.map((a) => (
                  <tr key={a.attempt_number}>
                    <td className="px-4 py-2 tabular-nums">{a.attempt_number}</td>
                    <td className="px-2 py-2"><OutcomeLabel outcome={a.outcome} /></td>
                    <td className="px-2 py-2 font-mono text-xs" title={`lease token ${a.lease_token}`}>{a.worker_id}</td>
                    <td className="px-2 py-2 whitespace-nowrap text-slate-600 dark:text-slate-400">{formatDateTime(a.started_at)}</td>
                    <td className="px-2 py-2 text-right tabular-nums">{formatDuration(a.duration_ms)}</td>
                    <td className="max-w-[22rem] truncate px-4 py-2 text-xs text-slate-600 dark:text-slate-400" title={a.error ?? ""}>{errorHeadline(a.error)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <Card title="Timeline">
        <ol className="relative ml-2 border-l border-slate-200 dark:border-slate-700">
          {job.events.map((e, i) => (
            <li key={i} className="mb-4 ml-4 last:mb-0">
              <span aria-hidden className="absolute -left-[5px] mt-1.5 size-2.5 rounded-full border-2 border-white bg-indigo-500 dark:border-slate-900" />
              <div className="flex flex-wrap items-center gap-2">
                {e.from_status && (<><StatusBadge status={e.from_status} /><span aria-hidden className="text-slate-400">→</span></>)}
                <StatusBadge status={e.to_status} />
                <time className="text-xs text-slate-500 dark:text-slate-400" dateTime={e.created_at}>{formatDateTime(e.created_at)}</time>
              </div>
              {e.message && <p className="mt-1 text-xs text-slate-600 dark:text-slate-400">{e.message}</p>}
            </li>
          ))}
        </ol>
      </Card>
    </div>
  );
}

function BackLink() {
  return <Link to="/jobs" className="text-sm text-indigo-700 hover:underline dark:text-indigo-300">← All jobs</Link>;
}
