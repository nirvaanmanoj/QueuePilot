import { type FormEvent, useRef, useState } from "react";
import { Link, useLocation } from "react-router";

import { useExample, useJob, useSubmitJob, useTaskTypes, useWorkers } from "../api/hooks";
import type { JobCreate, TaskField, TaskType } from "../api/types";
import { Result } from "../components/Result";
import { Button, ErrorNotice, FIELD, Notice, PageTitle } from "../components/ui";
import { toTarget, type Who, WhoPicker } from "../components/WhoPicker";
import { basicWarning, plainError, STATUS_WORD } from "../lib/words";

type Values = Record<string, string | boolean>;

const toValues = (payload: Record<string, unknown>): Values =>
  Object.fromEntries(Object.entries(payload).map(([k, v]) => [k, typeof v === "boolean" ? v : String(v)]));

export function toPayload(fields: TaskField[], values: Values): Record<string, unknown> {
  const payload: Record<string, unknown> = {};
  for (const f of fields) {
    const v = values[f.name];
    if (f.kind === "yes_no") payload[f.name] = v === true;
    else if (typeof v === "string" && v.trim() !== "") payload[f.name] = f.kind === "number" ? Number(v) : v;
  }
  return payload;
}

function Field({ field, value, onChange }: { field: TaskField; value: string | boolean | undefined; onChange: (v: string | boolean) => void }) {
  const id = `field-${field.name}`;
  if (field.kind === "yes_no") {
    return (
      <label className="flex items-center gap-2.5">
        <input type="checkbox" className="size-4 accent-accent" checked={value === true} onChange={(e) => onChange(e.target.checked)} />
        {field.label}
      </label>
    );
  }
  const common = {
    id, required: field.required, value: typeof value === "string" ? value : "",
    "aria-describedby": field.help ? `${id}-help` : undefined,
  };
  return (
    <div>
      <label htmlFor={id} className="mb-1 block font-semibold">{field.label}</label>
      {field.kind === "long_text"
        ? <textarea {...common} rows={8} className={FIELD} onChange={(e) => onChange(e.target.value)} />
        : <input
            {...common}
            type={field.kind === "number" ? "number" : "text"}
            min={field.min ?? undefined} max={field.max ?? undefined}
            className={`${FIELD} ${field.kind === "number" ? "max-w-40" : ""}`}
            onChange={(e) => onChange(e.target.value)}
          />}
      {field.help && <p id={`${id}-help`} className="mt-1 text-soft">{field.help}</p>}
    </div>
  );
}

/** Follows the task just added until it's finished, so people see their result here. */
function Added({ id, duplicate, onAnother }: { id: string; duplicate: boolean; onAnother: () => void }) {
  const { data: job } = useJob(id);
  const bad = job?.status === "FAILED" || job?.status === "DEAD";
  return (
    <Notice tone={bad ? "bad" : duplicate ? "warn" : "plain"}>
      {duplicate && <p className="mb-2">You already used that reference, so no second task was added. This is the first one:</p>}
      {job?.result ? <Result result={job.result} />
        : bad ? <p className="text-lg">{plainError(job?.last_error)}</p>
        : <p className="text-lg">{duplicate ? "" : "Added. "}{job ? `${STATUS_WORD[job.status]}…` : ""}</p>}
      <p className="mt-3 flex flex-wrap gap-5">
        <Link to={`/jobs/${id}`} className="underline underline-offset-4">Open this task</Link>
        <button type="button" onClick={onAnother} className="underline underline-offset-4">Add another</button>
      </p>
    </Notice>
  );
}

const PRIORITY = [["5", "Normal"], ["9", "Urgent: do it first"], ["1", "Low: when there's time"]] as const;

function TaskForm({ task, start }: { task: TaskType; start: Values }) {
  const submit = useSubmitJob();
  const example = useExample();
  // Starts somewhere random so a new visit doesn't repeat the last one; +1 per click.
  const next = useRef(Math.floor(Math.random() * 1_000_000));
  const [exampleShown, setExampleShown] = useState(false);
  const [values, setValues] = useState<Values>(start);
  // The right kind of worker does a better job, so they are the starting choice.
  const [who, setWho] = useState<Who>(task.role ? `role:${task.role}` : "");
  const { data: workers } = useWorkers();
  const basic = basicWarning(task, toTarget(who), workers);
  const [priority, setPriority] = useState("5");
  const [startAt, setStartAt] = useState("");
  const [tries, setTries] = useState("");
  const [limit, setLimit] = useState("");
  const [reference, setReference] = useState("");

  function showExample() {
    submit.reset();
    example.mutate({ jobType: task.job_type, n: next.current++ }, {
      onSuccess: (payload) => {
        setValues(toValues(payload));
        setExampleShown(true);
        if (task.role) setWho(`role:${task.role}`); // give it to the kind of worker who does this
      },
    });
  }

  function onSubmit(e: FormEvent) {
    e.preventDefault();
    const body: JobCreate = {
      job_type: task.job_type, payload: toPayload(task.fields, values), priority: Number(priority), ...toTarget(who),
    };
    if (startAt) body.run_at = new Date(startAt).toISOString();
    if (tries) body.max_attempts = Number(tries);
    if (limit) body.timeout_seconds = Number(limit);
    submit.mutate({ body, idempotencyKey: reference.trim() || undefined });
  }

  return (
    <form onSubmit={onSubmit} className="space-y-6">
      <div>
        <h2 className="text-xl font-semibold">{task.title}</h2>
        <p className="mt-1 text-soft">{task.description}</p>
      </div>

      {task.fields.length > 0 && (
        <div>
          <Button onClick={showExample} disabled={example.isPending}>
            {exampleShown ? "Give me another example" : "Give me an example"}
          </Button>
          {!exampleShown && <p className="mt-1.5 text-soft">Fills in the form for you. You get a different one each time.</p>}
          {example.error && <div className="mt-3"><ErrorNotice error={example.error} /></div>}
        </div>
      )}

      {task.fields.map((f) => (
        <Field key={f.name} field={f} value={values[f.name]} onChange={(v) => setValues((old) => ({ ...old, [f.name]: v }))} />
      ))}

      <div className="max-w-sm">
        <label htmlFor="who" className="mb-1 block font-semibold">Who should do it?</label>
        <WhoPicker id="who" value={who} onChange={setWho} />
        {basic && <p role="status" className="mt-1.5 text-soft">{basic}</p>}
      </div>

      <details>
        <summary className="cursor-pointer underline underline-offset-4">More options</summary>
        <div className="mt-4 grid max-w-xl gap-5 sm:grid-cols-2">
          <label>How urgent is it?
            <select className={`${FIELD} mt-1`} value={priority} onChange={(e) => setPriority(e.target.value)}>
              {PRIORITY.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
            </select>
          </label>
          <label>Start at (empty = now)
            <input type="datetime-local" className={`${FIELD} mt-1`} value={startAt} onChange={(e) => setStartAt(e.target.value)} />
          </label>
          <label>Tries before giving up
            <input type="number" min={1} max={50} placeholder="5" className={`${FIELD} mt-1`} value={tries} onChange={(e) => setTries(e.target.value)} />
          </label>
          <label>Time limit per try, in seconds
            <input type="number" min={1} max={3600} placeholder="60" className={`${FIELD} mt-1`} value={limit} onChange={(e) => setLimit(e.target.value)} />
          </label>
          <label className="sm:col-span-2">Your own reference
            <input
              className={`${FIELD} mt-1`} value={reference} maxLength={200} pattern="[\x21-\x7E]*"
              title="Letters, numbers and symbols, without spaces" placeholder="order-1001"
              onChange={(e) => setReference(e.target.value)}
            />
            <span className="mt-1 block text-soft">Adding a task twice with the same reference won't do the work twice.</span>
          </label>
        </div>
      </details>

      {submit.error && <ErrorNotice error={submit.error} />}
      {submit.data
        ? <Added id={submit.data.job.id} duplicate={submit.data.replayed} onAnother={() => { submit.reset(); setValues({}); setExampleShown(false); }} />
        : <Button type="submit" variant="primary" disabled={submit.isPending}>{submit.isPending ? "Adding…" : "Add task"}</Button>}
    </form>
  );
}

export function AddTask() {
  const { data: types, error } = useTaskTypes();
  // "Fix and add again" on a failed task arrives here with that task's details.
  const again = useLocation().state as { job_type: string; payload: Record<string, unknown> } | null;
  const [chosen, setChosen] = useState<string | null>(again?.job_type ?? null);

  if (error) return <ErrorNotice error={error} />;
  if (!types) return <p className="text-soft">Loading…</p>;
  const task = types.find((t) => t.job_type === chosen) ?? types[0];
  if (!task) return <p>There are no tasks to choose from.</p>;

  const choices = (name: TaskType["group"], label: string) => (
    <fieldset aria-label={label}>
      {types.filter((t) => t.group === name).map((t) => (
        <label key={t.job_type} className="flex cursor-pointer items-baseline gap-2.5 py-1 hover:underline">
          <input type="radio" name="task" className="accent-accent" checked={t === task} onChange={() => setChosen(t.job_type)} />
          {t.title}
        </label>
      ))}
    </fieldset>
  );

  return (
    <>
      <PageTitle intro="Choose what you need done, fill in the details, and a worker will do it. You'll see the result here.">Add a task</PageTitle>
      <div className="grid gap-10 md:grid-cols-[15rem_1fr]">
        <div className="space-y-7">
          <div>
            <h2 className="mb-1 font-semibold">What do you need?</h2>
            {choices("everyday", "What do you need?")}
          </div>
          <details open={task.group === "test" || undefined}>
            <summary className="cursor-pointer font-semibold">Test the system</summary>
            <p className="my-1 text-soft">Pretend tasks that show how QueuePilot copes with trouble.</p>
            {choices("test", "Test the system")}
          </details>
        </div>
        <TaskForm key={task.job_type} task={task} start={again?.job_type === task.job_type ? toValues(again.payload) : {}} />
      </div>
    </>
  );
}
