import type { ReactNode } from "react";
import { Link } from "react-router";

import type { JobSummary } from "../api/types";
import { errorHeadline, formatDuration, shortId, timeAgo } from "../lib/format";
import { StatusBadge } from "./StatusBadge";

export function JobTable({ jobs, action }: { jobs: JobSummary[]; action?: (job: JobSummary) => ReactNode }) {
  return (
    <div className="-mx-4 overflow-x-auto">
      <table className="w-full min-w-[46rem] text-sm">
        <thead>
          <tr className="border-b border-slate-200 text-left text-xs font-medium uppercase tracking-wide text-slate-500 dark:border-slate-800 dark:text-slate-400">
            <th className="px-4 py-2">Job</th>
            <th className="px-2 py-2">Type</th>
            <th className="px-2 py-2">Status</th>
            <th className="px-2 py-2 text-right">Attempts</th>
            <th className="px-2 py-2 text-right">Duration</th>
            <th className="px-2 py-2">Created</th>
            <th className="px-2 py-2">Last error</th>
            {action && <th className="px-4 py-2"><span className="sr-only">Actions</span></th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100 dark:divide-slate-800">
          {jobs.map((job) => (
            <tr key={job.id} className="hover:bg-slate-50 dark:hover:bg-slate-800/50">
              <td className="px-4 py-2">
                <Link to={`/jobs/${job.id}`} className="font-mono text-xs font-medium text-indigo-700 hover:underline dark:text-indigo-300">
                  {shortId(job.id)}
                </Link>
                {job.priority !== 5 && (
                  <span title="Priority (9 = most urgent)" className="ml-2 rounded bg-slate-100 px-1 text-[10px] font-medium text-slate-600 dark:bg-slate-800 dark:text-slate-400">
                    P{job.priority}
                  </span>
                )}
              </td>
              <td className="px-2 py-2 font-mono text-xs text-slate-700 dark:text-slate-300">{job.job_type}</td>
              <td className="px-2 py-2"><StatusBadge status={job.status} /></td>
              <td className="px-2 py-2 text-right tabular-nums">{job.attempts}/{job.max_attempts}</td>
              <td className="px-2 py-2 text-right tabular-nums text-slate-600 dark:text-slate-400">{formatDuration(job.duration_ms)}</td>
              <td className="px-2 py-2 whitespace-nowrap text-slate-600 dark:text-slate-400" title={job.created_at}>{timeAgo(job.created_at)}</td>
              <td className="max-w-[16rem] truncate px-2 py-2 text-xs text-slate-500 dark:text-slate-400" title={job.last_error ?? ""}>
                {errorHeadline(job.last_error)}
              </td>
              {action && <td className="px-4 py-2 text-right">{action(job)}</td>}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
