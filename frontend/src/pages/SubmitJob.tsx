import { useState } from "react";
import { Link } from "react-router";

import { ApiError } from "../api/client";
import { useJobTypes, useSubmitJob } from "../api/hooks";
import type { JobCreate } from "../api/types";
import { Button, Card } from "../components/ui";

const EXAMPLES: Record<string, string> = {
  "demo.echo": '{\n  "document_id": "doc-001"\n}',
  "demo.sleep": '{\n  "seconds": 3\n}',
  "demo.flaky": '{\n  "fail_times": 2\n}',
  "demo.fail": '{\n  "message": "downstream service unavailable"\n}',
  "demo.crash": "{}",
};

const INPUT = "w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm shadow-sm focus:border-indigo-500 focus:outline-none focus:ring-2 focus:ring-indigo-500/30 dark:border-slate-700 dark:bg-slate-900";

export function SubmitJob() {
  const { data: types = [] } = useJobTypes();
  const submit = useSubmitJob();
  const [jobType, setJobType] = useState("demo.echo");
  const [payload, setPayload] = useState(EXAMPLES["demo.echo"] ?? "{}");
  const [priority, setPriority] = useState(5);
  const [maxAttempts, setMaxAttempts] = useState("");
  const [timeout, setTimeoutSecs] = useState("");
  const [delay, setDelay] = useState("");
  const [idemKey, setIdemKey] = useState("");
  const [jsonError, setJsonError] = useState<string | null>(null);

  function pickType(t: string) {
    setJobType(t);
    if (EXAMPLES[t]) setPayload(EXAMPLES[t]);
  }

  function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    let parsed: unknown;
    try {
      parsed = JSON.parse(payload || "{}");
    } catch (err) {
      setJsonError(`Payload is not valid JSON: ${(err as Error).message}`);
      return;
    }
    if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) {
      setJsonError("Payload must be a JSON object, e.g. {\"key\": \"value\"}");
      return;
    }
    setJsonError(null);
    const body: JobCreate = { job_type: jobType, payload: parsed as Record<string, unknown>, priority };
    if (maxAttempts) body.max_attempts = Number(maxAttempts);
    if (timeout) body.timeout_seconds = Number(timeout);
    if (delay) body.run_at = new Date(Date.now() + Number(delay) * 1000).toISOString();
    submit.mutate({ body, idempotencyKey: idemKey.trim() || undefined });
  }

  const result = submit.data;
  const apiErr = submit.error instanceof ApiError ? submit.error : null;

  return (
    <div className="mx-auto max-w-3xl space-y-4">
      <div>
        <h1 className="text-xl font-semibold tracking-tight">Submit a job</h1>
        <p className="text-sm text-slate-500 dark:text-slate-400">Handy for demos. The <code>demo.*</code> types exercise retries, timeouts and crashes.</p>
      </div>

      <Card>
        <form onSubmit={onSubmit} className="space-y-4">
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="block text-sm font-medium">Job type
              <select className={`${INPUT} mt-1`} value={jobType} onChange={(e) => pickType(e.target.value)}>
                {types.map((t) => <option key={t} value={t}>{t}</option>)}
              </select>
            </label>
            <label className="block text-sm font-medium">Priority: {priority} <span className="font-normal text-slate-500">(9 = most urgent)</span>
              <input className="mt-3 w-full accent-indigo-600" type="range" min={0} max={9} value={priority} onChange={(e) => setPriority(Number(e.target.value))} />
            </label>
          </div>

          <label className="block text-sm font-medium">Payload (JSON)
            <textarea className={`${INPUT} mt-1 h-32 font-mono`} value={payload} onChange={(e) => setPayload(e.target.value)} spellCheck={false} />
          </label>
          {jsonError && <p className="text-sm text-red-700 dark:text-red-300">{jsonError}</p>}

          <div className="grid gap-4 sm:grid-cols-3">
            <label className="block text-sm font-medium">Max attempts
              <input className={`${INPUT} mt-1`} type="number" min={1} max={50} placeholder="default (5)" value={maxAttempts} onChange={(e) => setMaxAttempts(e.target.value)} />
            </label>
            <label className="block text-sm font-medium">Timeout (seconds)
              <input className={`${INPUT} mt-1`} type="number" min={1} max={3600} placeholder="default (60)" value={timeout} onChange={(e) => setTimeoutSecs(e.target.value)} />
            </label>
            <label className="block text-sm font-medium">Delay (seconds)
              <input className={`${INPUT} mt-1`} type="number" min={0} placeholder="run now" value={delay} onChange={(e) => setDelay(e.target.value)} />
            </label>
          </div>

          <label className="block text-sm font-medium">Idempotency key <span className="font-normal text-slate-500">(optional: submit twice with the same key to see duplicate protection)</span>
            <input className={`${INPUT} mt-1 font-mono`} placeholder="e.g. invoice-1001" value={idemKey} onChange={(e) => setIdemKey(e.target.value)} />
          </label>

          <div className="flex justify-end">
            <Button type="submit" variant="primary" disabled={submit.isPending}>{submit.isPending ? "Submitting…" : "Submit job"}</Button>
          </div>
        </form>
      </Card>

      {result && (
        <div role="status" className={`rounded-lg border px-4 py-3 text-sm ${result.replayed
          ? "border-amber-200 bg-amber-50 text-amber-900 dark:border-amber-900 dark:bg-amber-950 dark:text-amber-200"
          : "border-emerald-200 bg-emerald-50 text-emerald-900 dark:border-emerald-900 dark:bg-emerald-950 dark:text-emerald-200"}`}>
          {result.replayed
            ? <>Duplicate detected: this key was already used, so no new job was created. Existing job: </>
            : <>Job created: </>}
          <Link to={`/jobs/${result.job.id}`} className="font-mono font-medium underline">{result.job.id}</Link>
        </div>
      )}
      {apiErr && (
        <div role="alert" className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200">
          <strong className="font-semibold">{apiErr.status === 409 ? "Conflict: " : "Error: "}</strong>{apiErr.message}
          {Array.isArray(apiErr.details) && (
            <ul className="mt-1 list-disc pl-5">
              {(apiErr.details as { field: string; message: string }[]).map((d) => <li key={d.field}>{d.field}: {d.message}</li>)}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
