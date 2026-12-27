import { Link } from "react-router";

import { useTaskTypes, useWorkers } from "../api/hooks";
import type { WorkerInfo } from "../api/types";
import { ErrorNotice, Heading, PageTitle } from "../components/ui";
import { plural, ROLE_DOES, ROLE_NAME, roleNoun } from "../lib/words";

function Worker({ worker }: { worker: WorkerInfo }) {
  const { data: types } = useTaskTypes();
  return (
    <section>
      <Heading aside={<span className="text-soft">{worker.running > 0 ? `Working on ${plural(worker.running, "task")}` : "Free"}</span>}>
        {worker.worker_id}
      </Heading>
      <dl>
        {worker.roles.map((role) => (
          <div key={role} className="grid gap-x-8 border-b border-line py-3 sm:grid-cols-[9rem_1fr]">
            <dt className="font-semibold">{ROLE_NAME[role] ?? role}</dt>
            <dd>
              {ROLE_DOES[role]}
              <ul className="mt-1.5 space-y-1.5">
                {types?.filter((t) => t.role === role).map((t) => (
                  <li key={t.job_type}>
                    <Link to="/submit" state={{ job_type: t.job_type, payload: {} }} className="underline decoration-line underline-offset-4 hover:decoration-ink">
                      {t.title}
                    </Link>
                    {t.expert_adds && <span className="block text-soft">Only a {roleNoun(role)} will {t.expert_adds}.</span>}
                  </li>
                ))}
              </ul>
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

/** Kept off the dashboard on purpose; reached from the link at the foot of each page. */
export function Workers() {
  const { data, error } = useWorkers();
  return (
    <>
      <PageTitle intro="Who does the work, and what each of them is there for. Anyone can do any task, but only the right worker does the thorough version.">Workers</PageTitle>
      {error && !data ? <ErrorNotice error={error} />
        : !data ? <p className="text-soft">Loading…</p>
        : !data.available ? <p>The workers can't be checked right now. Tasks are not affected.</p>
        : data.workers.length === 0 ? <p>No workers are running, so new tasks will wait. Running Start QueuePilot brings them back.</p>
        : <div className="space-y-10">{data.workers.map((w) => <Worker key={w.worker_id} worker={w} />)}</div>}
    </>
  );
}
