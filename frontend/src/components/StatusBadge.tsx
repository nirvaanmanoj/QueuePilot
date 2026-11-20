import type { AttemptOutcome, JobStatus } from "../api/types";

// State colours always travel with a text label, so they never carry meaning
// on colour alone (colour-blind readers, greyscale printouts).
const STATUS_STYLE: Record<JobStatus, { dot: string; chip: string; label: string; hint: string }> = {
  PENDING: { dot: "bg-slate-400", chip: "bg-slate-100 text-slate-700 ring-slate-300 dark:bg-slate-800 dark:text-slate-300 dark:ring-slate-600", label: "Pending", hint: "Waiting for its scheduled time" },
  QUEUED: { dot: "bg-sky-500", chip: "bg-sky-50 text-sky-800 ring-sky-200 dark:bg-sky-950 dark:text-sky-200 dark:ring-sky-800", label: "Queued", hint: "Ready; waiting for a free worker" },
  RUNNING: { dot: "bg-indigo-500 animate-pulse", chip: "bg-indigo-50 text-indigo-800 ring-indigo-200 dark:bg-indigo-950 dark:text-indigo-200 dark:ring-indigo-800", label: "Running", hint: "A worker holds the lease" },
  RETRYING: { dot: "bg-amber-500", chip: "bg-amber-50 text-amber-900 ring-amber-200 dark:bg-amber-950 dark:text-amber-200 dark:ring-amber-800", label: "Retrying", hint: "Failed; waiting for backoff before the next attempt" },
  COMPLETED: { dot: "bg-emerald-500", chip: "bg-emerald-50 text-emerald-800 ring-emerald-200 dark:bg-emerald-950 dark:text-emerald-200 dark:ring-emerald-800", label: "Completed", hint: "Finished successfully" },
  FAILED: { dot: "bg-orange-600", chip: "bg-orange-50 text-orange-900 ring-orange-200 dark:bg-orange-950 dark:text-orange-200 dark:ring-orange-800", label: "Failed", hint: "Non-retryable error" },
  DEAD: { dot: "bg-red-600", chip: "bg-red-50 text-red-800 ring-red-200 dark:bg-red-950 dark:text-red-200 dark:ring-red-800", label: "Dead-letter", hint: "Retries exhausted; needs a human" },
};

export function StatusBadge({ status }: { status: JobStatus }) {
  const s = STATUS_STYLE[status];
  return (
    <span
      title={s.hint}
      className={`inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium ring-1 ring-inset whitespace-nowrap ${s.chip}`}
    >
      <span aria-hidden className={`size-1.5 rounded-full ${s.dot}`} />
      {s.label}
    </span>
  );
}

export const statusLabel = (status: JobStatus): string => STATUS_STYLE[status].label;
export const statusHint = (status: JobStatus): string => STATUS_STYLE[status].hint;

const OUTCOME_STYLE: Record<AttemptOutcome, string> = {
  SUCCEEDED: "text-emerald-700 dark:text-emerald-300",
  ERROR: "text-orange-700 dark:text-orange-300",
  TIMEOUT: "text-amber-700 dark:text-amber-300",
  LEASE_EXPIRED: "text-red-700 dark:text-red-300",
  CANCELLED: "text-slate-600 dark:text-slate-400",
};

const OUTCOME_LABEL: Record<AttemptOutcome, string> = {
  SUCCEEDED: "Succeeded",
  ERROR: "Error",
  TIMEOUT: "Timed out",
  LEASE_EXPIRED: "Lease expired",
  CANCELLED: "Cancelled",
};

export function OutcomeLabel({ outcome }: { outcome: AttemptOutcome | null }) {
  if (outcome === null) {
    return <span className="text-xs font-medium text-indigo-700 dark:text-indigo-300">In progress</span>;
  }
  return <span className={`text-xs font-semibold ${OUTCOME_STYLE[outcome]}`}>{OUTCOME_LABEL[outcome]}</span>;
}

export const outcomeLabel = (o: AttemptOutcome): string => OUTCOME_LABEL[o];
