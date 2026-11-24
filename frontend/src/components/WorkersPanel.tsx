import { useWorkers } from "../api/hooks";
import { Card, Skeleton } from "./ui";

/**
 * Processing status in plain words. Deliberately shows no worker names,
 * process ids or job ids: those are operational internals (available to
 * operators via GET /workers and Prometheus), not something users need.
 */
export function WorkersPanel() {
  const { data, error, isPending } = useWorkers();

  if (isPending) {
    return <Card title="Processing"><Skeleton className="h-12" /></Card>;
  }

  const workers = data?.workers ?? [];
  const busy = workers.reduce((n, w) => n + w.running, 0);
  const slots = workers.reduce((n, w) => n + w.concurrency, 0);

  let tone: "ok" | "warn" | "down";
  let headline: string;
  let detail: string;
  if (error || !data?.available) {
    tone = "warn";
    headline = "Status unavailable";
    detail = "Can't check the workers right now. Jobs are not affected.";
  } else if (workers.length === 0) {
    tone = "down";
    headline = "Paused";
    detail = "No workers are running, so new jobs will wait in the queue.";
  } else {
    tone = "ok";
    headline = `Healthy · ${workers.length} worker${workers.length === 1 ? "" : "s"} active`;
    detail = `${busy} of ${slots} slots busy`;
  }

  const dot = { ok: "bg-emerald-500", warn: "bg-amber-500", down: "bg-red-500" }[tone];

  return (
    <Card title="Processing">
      <div role="status" className="flex items-start gap-3">
        <span aria-hidden className={`mt-1.5 size-2.5 shrink-0 rounded-full ${dot}`} />
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-slate-900 dark:text-slate-100">{headline}</p>
          <p className="text-xs text-slate-500 dark:text-slate-400">{detail}</p>
          {tone === "ok" && slots > 0 && (
            <div
              className="mt-2 h-1.5 rounded bg-slate-100 dark:bg-slate-800"
              title={`${busy} of ${slots} slots busy`}
            >
              <div
                className="h-full rounded bg-indigo-500 transition-[width] duration-500 dark:bg-indigo-400"
                style={{ width: `${(busy / slots) * 100}%` }}
              />
            </div>
          )}
        </div>
      </div>
    </Card>
  );
}
