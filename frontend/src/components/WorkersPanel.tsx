import { Link } from "react-router";

import { useWorkers } from "../api/hooks";
import { shortId, timeAgo } from "../lib/format";
import { Card, Empty, ErrorNotice, Skeleton } from "./ui";

/** Live workers from their Redis heartbeats (a key that expires if a worker dies). */
export function WorkersPanel() {
  const { data, error, isPending } = useWorkers();

  const busy = data?.workers.reduce((n, w) => n + w.running, 0) ?? 0;
  const slots = data?.workers.reduce((n, w) => n + w.concurrency, 0) ?? 0;

  return (
    <Card
      title={`Workers${data ? ` · ${data.workers.length} alive` : ""}`}
      action={data && slots > 0 && (
        <span className="text-xs text-slate-500 tabular-nums dark:text-slate-400">{busy}/{slots} slots busy</span>
      )}
    >
      {error ? <ErrorNotice error={error} />
        : isPending ? <Skeleton className="h-24" />
        : !data.available ? <Empty>Worker list unavailable: Redis is unreachable (jobs are unaffected).</Empty>
        : data.workers.length === 0 ? <Empty>No workers running. Start one with <code>python -m app.worker</code>.</Empty>
        : (
          <ul className="divide-y divide-slate-100 dark:divide-slate-800">
            {data.workers.map((w) => (
              <li key={w.worker_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2 text-sm">
                <span aria-hidden className="size-2 rounded-full bg-emerald-500" />
                <span className="font-mono text-xs font-medium">{w.worker_id}</span>
                <span className="text-xs text-slate-500 dark:text-slate-400">pid {w.pid}</span>
                <span className="ml-auto flex items-center gap-2">
                  <span className="text-xs text-slate-500 dark:text-slate-400">
                    running <span className="font-semibold tabular-nums text-slate-800 dark:text-slate-200">{w.running}/{w.concurrency}</span>
                  </span>
                  <span className="text-xs text-slate-400" title={w.last_seen}>seen {timeAgo(w.last_seen)}</span>
                </span>
                {w.running_job_ids.length > 0 && (
                  <span className="flex basis-full flex-wrap gap-1 pl-5">
                    {w.running_job_ids.map((id) => (
                      <Link key={id} to={`/jobs/${id}`} className="rounded bg-indigo-50 px-1.5 font-mono text-[11px] text-indigo-700 hover:underline dark:bg-indigo-950 dark:text-indigo-300">
                        {shortId(id)}
                      </Link>
                    ))}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
    </Card>
  );
}
