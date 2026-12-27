import { Link } from "react-router";

import { useLatestJobs, useRecentEvents, useStats, useTaskTitle, useWorkers } from "../api/hooks";
import type { StatsSummary } from "../api/types";
import { TaskList } from "../components/TaskList";
import { ErrorNotice, Heading } from "../components/ui";
import { formatDuration, formatNumber, percent, timeAgo } from "../lib/format";
import { eventWords, plural, workerSentence, workSentence } from "../lib/words";

function Activity() {
  const { data } = useRecentEvents(12);
  const title = useTaskTitle();
  return (
    <section>
      <Heading>What just happened</Heading>
      <ol className="pt-2">
        {data?.map((e) => (
          <li key={e.id} className="grid grid-cols-[5.5rem_1fr] gap-3 py-1">
            <span className="text-soft tabular-nums" title={e.created_at}>{timeAgo(e.created_at)}</span>
            <span>
              <Link to={`/jobs/${e.job_id}`} className="underline decoration-line underline-offset-4 hover:decoration-ink">{title(e.job_type)}</Link>
              {" "}{eventWords(e)}
            </span>
          </li>
        ))}
      </ol>
    </section>
  );
}

function Numbers({ s }: { s: StatsSummary }) {
  const o = s.retries.attempts_by_outcome;
  const attempts = Object.values(o).reduce((a, b) => a + b, 0);
  const rows: [string, string][] = [
    ["Tasks so far", formatNumber(s.total)],
    ["Done", formatNumber(s.by_status.COMPLETED)],
    ["Done in the last minute", formatNumber(s.completed_last_minute)],
    ["Scheduled for later", formatNumber(s.by_status.PENDING)],
    ["Failed, can't be retried", formatNumber(s.by_status.FAILED)],
    ["Typical time per task", formatDuration(s.avg_duration_ms)],
    ["Slowest 5% take over", formatDuration(s.p95_duration_ms)],
    ["Tasks that needed another try", formatNumber(s.retries.jobs_with_retries)],
    ["Tries that worked", attempts ? `${percent(o.SUCCEEDED, attempts).toFixed(0)}%` : "—"],
    ["Tries that ran out of time", formatNumber(o.TIMEOUT)],
    ["Rescued from a crashed worker", formatNumber(o.LEASE_EXPIRED)],
  ];
  return (
    <section>
      <Heading>The numbers</Heading>
      <dl className="pt-2">
        {rows.map(([label, value]) => (
          <div key={label} className="flex justify-between gap-4 py-1">
            <dt className="text-soft">{label}</dt>
            <dd className="tabular-nums">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

export function Overview() {
  const { data: stats, error } = useStats();
  const { data: workers } = useWorkers();
  const { data: latest } = useLatestJobs(10);

  if (error && !stats) return <ErrorNotice error={error} />;
  if (!stats || !latest) return <p className="text-soft">Loading…</p>;

  const attention = stats.by_status.DEAD;
  return (
    <div className="space-y-12">
      <h1 className="text-2xl leading-snug sm:text-[2rem]">
        {workSentence(stats)} {workerSentence(workers)}
        {attention > 0 && (
          <>
            {" "}
            <Link to="/dead-letter" className="text-bad underline decoration-1 underline-offset-[6px] hover:decoration-2">
              {plural(attention, "task needs", "tasks need")} attention.
            </Link>
          </>
        )}
      </h1>

      <section>
        <Heading aside={<Link to="/jobs" className="underline underline-offset-4">All tasks</Link>}>Latest tasks</Heading>
        {latest.items.length > 0 ? <TaskList jobs={latest.items} /> : (
          <p className="py-6">
            No tasks yet. <Link to="/submit" className="font-semibold text-accent underline underline-offset-4">Add your first one</Link>; there are examples to start from.
          </p>
        )}
      </section>

      <div className="grid gap-12 md:grid-cols-2">
        <Activity />
        <Numbers s={stats} />
      </div>
    </div>
  );
}
