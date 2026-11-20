import { useSearchParams } from "react-router";

import { useJobList, useJobTypes } from "../api/hooks";
import { JOB_STATUSES, type JobStatus } from "../api/types";
import { JobTable } from "../components/JobTable";
import { statusLabel } from "../components/StatusBadge";
import { Button, Card, Empty, ErrorNotice, Skeleton } from "../components/ui";

export function Jobs() {
  // Filters live in the URL, so a filtered view can be bookmarked or shared.
  const [params, setParams] = useSearchParams();
  const selected = params.getAll("status").filter((s): s is JobStatus => (JOB_STATUSES as readonly string[]).includes(s));
  const jobType = params.get("type") ?? "";
  const { data: types } = useJobTypes();
  const list = useJobList({ status: selected, job_type: jobType || undefined });

  function toggle(status: JobStatus) {
    const next = selected.includes(status) ? selected.filter((s) => s !== status) : [...selected, status];
    setParams((p) => {
      p.delete("status");
      next.forEach((s) => p.append("status", s));
      return p;
    });
  }

  const jobs = list.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold tracking-tight">Jobs</h1>

      <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filter by status">
        {JOB_STATUSES.map((status) => {
          const on = selected.includes(status);
          return (
            <button
              key={status}
              type="button"
              aria-pressed={on}
              onClick={() => toggle(status)}
              className={`rounded-full px-3 py-1 text-xs font-medium ring-1 ring-inset transition-colors ${on
                ? "bg-indigo-600 text-white ring-indigo-600"
                : "bg-white text-slate-700 ring-slate-300 hover:bg-slate-50 dark:bg-slate-900 dark:text-slate-300 dark:ring-slate-700 dark:hover:bg-slate-800"}`}
            >
              {statusLabel(status)}
            </button>
          );
        })}
        <select
          aria-label="Filter by job type"
          value={jobType}
          onChange={(e) => setParams((p) => { if (e.target.value) p.set("type", e.target.value); else p.delete("type"); return p; })}
          className="ml-auto rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900"
        >
          <option value="">All job types</option>
          {types?.map((t) => <option key={t} value={t}>{t}</option>)}
        </select>
        {(selected.length > 0 || jobType) && (
          <Button onClick={() => setParams({})}>Clear filters</Button>
        )}
      </div>

      <Card>
        {list.error ? <ErrorNotice error={list.error} />
          : list.isPending ? <Skeleton className="h-64" />
          : jobs.length === 0 ? <Empty>No jobs match these filters.</Empty>
          : (
            <>
              <JobTable jobs={jobs} />
              <div className="mt-4 flex items-center justify-between text-xs text-slate-500 dark:text-slate-400">
                <span>Showing {jobs.length} job{jobs.length === 1 ? "" : "s"}, newest first</span>
                {list.hasNextPage && (
                  <Button onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage}>
                    {list.isFetchingNextPage ? "Loading…" : "Load more"}
                  </Button>
                )}
              </div>
            </>
          )}
      </Card>
    </div>
  );
}
