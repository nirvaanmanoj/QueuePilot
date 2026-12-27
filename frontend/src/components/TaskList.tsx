import type { ReactNode } from "react";
import { Link } from "react-router";

import { useTaskTitle } from "../api/hooks";
import type { JobSummary } from "../api/types";
import { timeAgo } from "../lib/format";
import { assignedTo, STATUS_TONE, STATUS_WORD } from "../lib/words";

export function TaskName({ job }: { job: Pick<JobSummary, "job_type" | "subject"> }) {
  const title = useTaskTitle();
  return (
    <>
      {title(job.job_type)}
      {job.subject && <span className="text-soft"> – {job.subject}</span>}
    </>
  );
}

export function TaskList({ jobs }: { jobs: JobSummary[] }) {
  return (
    <ul>
      {jobs.map((job) => (
        <li key={job.id} className="border-b border-line">
          <Link
            to={`/jobs/${job.id}`}
            className="grid grid-cols-[1fr_auto] items-baseline gap-x-6 py-2.5 hover:bg-wash sm:grid-cols-[1fr_7rem_9.5rem_5.5rem]"
          >
            <span className="min-w-0 truncate"><TaskName job={job} /></span>
            <span className="hidden truncate text-soft sm:block">{assignedTo(job)}</span>
            <span className={STATUS_TONE[job.status]}>{STATUS_WORD[job.status]}</span>
            <span className="hidden text-right text-soft tabular-nums sm:block" title={job.created_at}>{timeAgo(job.created_at)}</span>
          </Link>
        </li>
      ))}
    </ul>
  );
}

export function More({ list }: { list: { hasNextPage: boolean; isFetchingNextPage: boolean; fetchNextPage: () => unknown } }): ReactNode {
  if (!list.hasNextPage) return null;
  return (
    <button type="button" onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage} className="mt-5 border border-ink px-4 py-1.5 hover:bg-wash">
      {list.isFetchingNextPage ? "Loading…" : "Show more"}
    </button>
  );
}
