import { useState } from "react";

import { useDeadLetter, useRetryDeadLetter, useRetryJob, useStats } from "../api/hooks";
import type { JobSummary } from "../api/types";
import { JobTable } from "../components/JobTable";
import { Button, Card, Empty, ErrorNotice, Skeleton } from "../components/ui";

function RetryOne({ job }: { job: JobSummary }) {
  const retry = useRetryJob();
  return (
    <Button disabled={retry.isPending || retry.isSuccess} onClick={() => retry.mutate({ id: job.id })}>
      {retry.isSuccess ? "Queued" : retry.isPending ? "…" : "Retry"}
    </Button>
  );
}

export function DeadLetter() {
  const list = useDeadLetter();
  const bulk = useRetryDeadLetter();
  const { data: stats } = useStats();
  const [notice, setNotice] = useState<string | null>(null);
  const jobs = list.data?.pages.flatMap((p) => p.items) ?? [];
  const failed = stats?.by_status.FAILED ?? 0;

  async function retryAll(includeFailed: boolean) {
    const res = await bulk.mutateAsync({ include_failed: includeFailed });
    setNotice(`${res.retried} job${res.retried === 1 ? "" : "s"} sent back to the queue with 3 more attempts each.`);
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight">Dead-letter queue</h1>
          <p className="max-w-2xl text-sm text-slate-500 dark:text-slate-400">
            Jobs that used up every attempt. Fix the cause (a bug, a downstream outage), then retry them:
            each gets 3 more attempts and keeps its full history.
          </p>
        </div>
        <div className="flex gap-2">
          {failed > 0 && (
            <Button disabled={bulk.isPending} onClick={() => retryAll(true)} title="Also retry non-retryable FAILED jobs">
              Retry all + {failed} failed
            </Button>
          )}
          <Button variant="danger" disabled={bulk.isPending || jobs.length === 0} onClick={() => retryAll(false)}>
            {bulk.isPending ? "Retrying…" : "Retry all dead jobs"}
          </Button>
        </div>
      </div>

      {notice && (
        <div role="status" className="rounded-lg border border-emerald-200 bg-emerald-50 px-4 py-2 text-sm text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200">
          {notice}
        </div>
      )}
      {bulk.error && <ErrorNotice error={bulk.error} />}

      <Card>
        {list.error ? <ErrorNotice error={list.error} />
          : list.isPending ? <Skeleton className="h-48" />
          : jobs.length === 0 ? <Empty>The dead-letter queue is empty. Nothing needs attention.</Empty>
          : (
            <>
              <JobTable jobs={jobs} action={(job) => <RetryOne job={job} />} />
              {list.hasNextPage && (
                <div className="mt-4 text-right">
                  <Button onClick={() => list.fetchNextPage()} disabled={list.isFetchingNextPage}>Load more</Button>
                </div>
              )}
            </>
          )}
      </Card>
    </div>
  );
}
