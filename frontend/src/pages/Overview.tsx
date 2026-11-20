import { Link } from "react-router";

import { useRecentEvents, useStats } from "../api/hooks";
import { ATTEMPT_OUTCOMES, JOB_STATUSES } from "../api/types";
import { outcomeLabel, StatusBadge, statusHint, statusLabel } from "../components/StatusBadge";
import { BarList, Card, Empty, ErrorNotice, Skeleton, StatCard } from "../components/ui";
import { WorkersPanel } from "../components/WorkersPanel";
import { formatDuration, formatNumber, percent, shortId, timeAgo } from "../lib/format";

function ActivityFeed() {
  const { data, error, isPending } = useRecentEvents(20);
  if (error) return <ErrorNotice error={error} />;
  if (isPending) return <Skeleton className="h-64" />;
  if (data.length === 0) return <Empty>No activity yet. Submit a job to get started.</Empty>;
  return (
    <ol className="-my-1 divide-y divide-slate-100 dark:divide-slate-800">
      {data.map((e) => (
        <li key={e.id} className="flex flex-wrap items-center gap-x-2 gap-y-1 py-2 text-sm">
          <span className="w-16 shrink-0 text-xs text-slate-500 tabular-nums dark:text-slate-400" title={e.created_at}>
            {timeAgo(e.created_at)}
          </span>
          <Link to={`/jobs/${e.job_id}`} className="font-mono text-xs text-indigo-700 hover:underline dark:text-indigo-300">
            {shortId(e.job_id)}
          </Link>
          <span className="font-mono text-xs text-slate-600 dark:text-slate-400">{e.job_type}</span>
          <span className="flex items-center gap-1">
            {e.from_status && (<><StatusBadge status={e.from_status} /><span aria-hidden className="text-slate-400">→</span></>)}
            <StatusBadge status={e.to_status} />
          </span>
          {e.message && (
            <span className="min-w-0 basis-full truncate pl-[4.5rem] text-xs text-slate-500 sm:basis-auto sm:pl-0 dark:text-slate-400" title={e.message}>
              {e.message}
            </span>
          )}
        </li>
      ))}
    </ol>
  );
}

export function Overview() {
  const { data: s, error, isPending } = useStats();

  if (error) return <ErrorNotice error={error} />;
  if (isPending) {
    return (
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        {Array.from({ length: 10 }, (_, i) => <Skeleton key={i} />)}
      </div>
    );
  }

  const b = s.by_status;
  const attemptsTotal = ATTEMPT_OUTCOMES.reduce((n, o) => n + s.retries.attempts_by_outcome[o], 0);
  const successRate = percent(s.retries.attempts_by_outcome.SUCCEEDED, attemptsTotal);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Overview</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">Live view of every job. Refreshes every 2 seconds.</p>
      </div>

      <div className="grid grid-cols-2 gap-3 sm:grid-cols-3 lg:grid-cols-5">
        <StatCard label="Total jobs" value={formatNumber(s.total)} />
        <StatCard label="Pending" value={formatNumber(b.PENDING)} sub="scheduled for later" />
        <StatCard label="Queue depth" value={formatNumber(s.queue_depth)} sub="ready, waiting for a worker" />
        <StatCard label="Running" value={formatNumber(b.RUNNING)} />
        <StatCard label="Retrying" value={formatNumber(b.RETRYING)} sub="waiting out backoff" />
        <StatCard label="Completed" value={formatNumber(b.COMPLETED)} sub={`${formatNumber(s.completed_last_minute)} in the last minute`} />
        <StatCard label="Failed" value={formatNumber(b.FAILED)} sub="non-retryable" />
        <StatCard label="Dead-letter" value={formatNumber(b.DEAD)} sub={b.DEAD > 0 ? <Link className="underline" to="/dead-letter">review →</Link> : "retries exhausted"} emphasis={b.DEAD > 0} />
        <StatCard label="Avg execution" value={formatDuration(s.avg_duration_ms)} sub={`p95 ${formatDuration(s.p95_duration_ms)}`} />
        <StatCard label="Attempt success" value={attemptsTotal ? `${successRate.toFixed(1)}%` : "—"} sub={`${formatNumber(attemptsTotal)} attempts`} />
      </div>

      <div className="grid gap-6 lg:grid-cols-5">
        <div className="space-y-6 lg:col-span-2">
          <WorkersPanel />
          <Card title="Jobs by status">
            <BarList
              ariaLabel="Number of jobs in each status"
              items={JOB_STATUSES.map((st) => ({ key: st, label: statusLabel(st), value: b[st], hint: statusHint(st) }))}
            />
          </Card>
          <Card title="Retry statistics">
            <dl className="mb-4 grid grid-cols-2 gap-3 text-sm">
              <div>
                <dt className="text-slate-500 dark:text-slate-400">Jobs that needed retries</dt>
                <dd className="text-lg font-semibold tabular-nums">{formatNumber(s.retries.jobs_with_retries)}</dd>
              </div>
              <div>
                <dt className="text-slate-500 dark:text-slate-400">Total retries</dt>
                <dd className="text-lg font-semibold tabular-nums">{formatNumber(s.retries.total_retries)}</dd>
              </div>
            </dl>
            <h3 className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">Attempts by outcome</h3>
            <BarList
              ariaLabel="Number of attempts by outcome"
              items={ATTEMPT_OUTCOMES.map((o) => ({ key: o, label: outcomeLabel(o), value: s.retries.attempts_by_outcome[o] }))}
            />
          </Card>
        </div>
        <Card title="Recent activity" className="lg:col-span-3" action={<Link to="/jobs" className="text-xs font-medium text-indigo-700 hover:underline dark:text-indigo-300">All jobs →</Link>}>
          <ActivityFeed />
        </Card>
      </div>
    </div>
  );
}
