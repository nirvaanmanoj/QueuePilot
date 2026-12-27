import { Link } from "react-router";

import { useDeadLetter, useRetryDeadLetter, useRetryJob } from "../api/hooks";
import type { JobSummary } from "../api/types";
import { More, TaskName } from "../components/TaskList";
import { Button, ErrorNotice, Notice, PageTitle } from "../components/ui";
import { timeAgo } from "../lib/format";
import { plainError, plural } from "../lib/words";

function Row({ job }: { job: JobSummary }) {
  const retry = useRetryJob();
  return (
    <li className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-line py-3">
      <div className="min-w-0 flex-1 basis-72">
        <Link to={`/jobs/${job.id}`} className="block truncate underline decoration-line underline-offset-4 hover:decoration-ink"><TaskName job={job} /></Link>
        <p className="text-bad">{plainError(job.last_error)}</p>
        <p className="text-soft">Gave up {timeAgo(job.dead_lettered_at)} after {plural(job.attempts, "try", "tries")}</p>
        {retry.error && <p role="alert" className="text-bad">{retry.error.message}</p>}
      </div>
      <Button disabled={retry.isPending || retry.isSuccess} onClick={() => retry.mutate({ id: job.id })}>
        {retry.isSuccess ? "Sent back" : "Try again"}
      </Button>
    </li>
  );
}

export function DeadLetter() {
  const list = useDeadLetter();
  const bulk = useRetryDeadLetter();
  const jobs = list.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <>
      <PageTitle intro="These tasks kept failing, so QueuePilot stopped trying. Fix whatever caused it, then try them again. Each gets 3 more tries.">
        Needs attention
      </PageTitle>
      {jobs.length > 1 && (
        <Button className="mb-4" disabled={bulk.isPending} onClick={() => bulk.mutate({})}>Try all of them again</Button>
      )}
      {bulk.data && <div className="mb-4"><Notice>{plural(bulk.data.retried, "task")} sent back to the workers.</Notice></div>}
      {bulk.error && <div className="mb-4"><ErrorNotice error={bulk.error} /></div>}
      <div className="border-t border-ink">
        {list.error ? <ErrorNotice error={list.error} />
          : list.isPending ? <p className="py-6 text-soft">Loading…</p>
          : jobs.length === 0 ? <p className="py-6">Nothing needs attention.</p>
          : <><ul>{jobs.map((job) => <Row key={job.id} job={job} />)}</ul><More list={list} /></>}
      </div>
    </>
  );
}
