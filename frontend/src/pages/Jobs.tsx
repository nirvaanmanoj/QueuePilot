import { Link, useSearchParams } from "react-router";

import { useJobList, useTaskTypes } from "../api/hooks";
import { JOB_STATUSES, type JobStatus } from "../api/types";
import { More, TaskList } from "../components/TaskList";
import { ErrorNotice, FIELD, PageTitle } from "../components/ui";
import { STATUS_WORD } from "../lib/words";

export function Jobs() {
  // Filters live in the URL, so a filtered view can be bookmarked or shared.
  const [params, setParams] = useSearchParams();
  const wanted = params.get("status");
  const status = JOB_STATUSES.find((s): s is JobStatus => s === wanted);
  const type = params.get("type") ?? "";
  const { data: types } = useTaskTypes();
  const list = useJobList({ status: status && [status], job_type: type || undefined });
  const jobs = list.data?.pages.flatMap((p) => p.items) ?? [];

  const set = (key: string, value: string) =>
    setParams((p) => { if (value) p.set(key, value); else p.delete(key); return p; });

  return (
    <>
      <PageTitle>Tasks</PageTitle>
      <div className="mb-3 flex flex-wrap items-end gap-4">
        <label>Show
          <select className={`${FIELD} mt-1`} value={status ?? ""} onChange={(e) => set("status", e.target.value)}>
            <option value="">Everything</option>
            {JOB_STATUSES.map((s) => <option key={s} value={s}>{STATUS_WORD[s]}</option>)}
          </select>
        </label>
        <label>Kind of task
          <select className={`${FIELD} mt-1`} value={type} onChange={(e) => set("type", e.target.value)}>
            <option value="">Any</option>
            {types?.map((t) => <option key={t.job_type} value={t.job_type}>{t.title}</option>)}
          </select>
        </label>
        {(status || type) && (
          <button type="button" onClick={() => setParams({})} className="py-2 underline underline-offset-4">Clear</button>
        )}
      </div>
      <div className="border-t border-ink">
        {list.error ? <ErrorNotice error={list.error} />
          : list.isPending ? <p className="py-6 text-soft">Loading…</p>
          : jobs.length > 0 ? <><TaskList jobs={jobs} /><More list={list} /></>
          : status || type ? <p className="py-6">No tasks match. <button type="button" onClick={() => setParams({})} className="underline underline-offset-4">Show everything</button></p>
          : <p className="py-6">No tasks yet. <Link to="/submit" className="font-semibold text-accent underline underline-offset-4">Add your first one</Link></p>}
      </div>
    </>
  );
}
