/** Turns system states into the words the website uses. Unit-tested in words.test.ts. */

import type { AttemptOutcome, JobEvent, JobStatus, JobSummary, StatsSummary, TaskType, WorkersResponse } from "../api/types";

export const STATUS_WORD: Record<JobStatus, string> = {
  PENDING: "Scheduled",
  QUEUED: "Waiting",
  RUNNING: "In progress",
  RETRYING: "Trying again soon",
  COMPLETED: "Done",
  FAILED: "Failed",
  DEAD: "Needs attention",
};

export const STATUS_TONE: Record<JobStatus, string> = {
  PENDING: "text-soft",
  QUEUED: "text-soft",
  RUNNING: "text-accent font-semibold",
  RETRYING: "text-warn",
  COMPLETED: "text-ink",
  FAILED: "text-bad",
  DEAD: "text-bad font-semibold",
};

export const ROLE_NAME: Record<string, string> = {
  writer: "Writer",
  data: "Data clerk",
  web: "Web checker",
  general: "General",
};

export const ROLE_DOES: Record<string, string> = {
  writer: "Reads text and tells you about it.",
  data: "Tidies and compares lists and spreadsheets.",
  web: "Visits websites and checks that they work.",
  general: "Takes the odd jobs that don't belong to anyone else.",
};

/** "web checker"; "general worker" */
export const roleNoun = (role: string): string =>
  role === "general" ? "general worker" : (ROLE_NAME[role] ?? role).toLowerCase();

export const plural = (n: number, one: string, many = `${one}s`): string =>
  `${new Intl.NumberFormat().format(n)} ${n === 1 ? one : many}`;

export const assignedTo = (job: Pick<JobSummary, "role" | "assigned_worker">): string =>
  job.assigned_worker ?? (job.role ? (ROLE_NAME[job.role] ?? job.role) : "Anyone");

export function workSentence(stats: StatsSummary): string {
  const waiting = stats.queue_depth + stats.by_status.RETRYING;
  const running = stats.by_status.RUNNING;
  if (!waiting && !running) return "Nothing waiting.";
  if (!waiting) return `${plural(running, "task")} in progress.`;
  if (!running) return `${plural(waiting, "task")} waiting.`;
  return `${plural(running, "task")} in progress, ${waiting} waiting.`;
}

export function workerSentence(res: WorkersResponse | undefined): string {
  if (!res) return "";
  if (!res.available) return "The workers can't be checked right now.";
  const free = res.workers.filter((w) => w.running < w.concurrency).length;
  if (res.workers.length === 0) return "No workers are running, so new tasks will wait.";
  return free ? `${plural(free, "worker")} free.` : "Every worker is busy.";
}

export function eventWords(e: Pick<JobEvent, "from_status" | "to_status" | "message">): string {
  if (e.from_status === e.to_status) return e.message ?? "updated";
  switch (e.to_status) {
    case "PENDING": return "scheduled";
    case "QUEUED":
      if (e.from_status === null) return "added";
      if (e.from_status === "PENDING") return "due now";
      if (e.from_status === "DEAD" || e.from_status === "FAILED") return "sent back to try again";
      return "ready to try again";
    case "RUNNING": return "started";
    case "COMPLETED": return "finished";
    case "RETRYING": return "didn't work, will try again";
    case "DEAD": return "ran out of tries";
    case "FAILED": return "failed and can't be retried";
  }
}

/** One readable line from a stored error: no traceback, exception name or worker process. */
export function plainError(error: string | null | undefined): string {
  if (!error) return "";
  const line = error.split("\n", 1)[0] ?? "";
  if (line.startsWith("lease expired")) return "The worker stopped responding, so the task was passed on.";
  const late = /^timed out after (\d+)s/.exec(line);
  if (late) return `Took longer than its ${late[1]}-second limit.`;
  if (line.startsWith("job process exited unexpectedly")) return "The program crashed while doing this task.";
  if (line.startsWith("no handler registered")) return "There is no program for this kind of task.";
  return line.replace(/^[A-Za-z]*(?:Error|Exception): /, "");
}

export const OUTCOME_WORD: Record<AttemptOutcome, string> = {
  SUCCEEDED: "Worked",
  ERROR: "Didn't work",
  TIMEOUT: "Ran out of time",
  LEASE_EXPIRED: "Worker stopped",
  CANCELLED: "Interrupted",
};

/** What you'd miss by not giving a task to the kind of worker it's meant for. Empty if nothing. */
export function basicWarning(
  task: Pick<TaskType, "role" | "expert_adds">,
  target: { role?: string; assigned_worker?: string },
  res: WorkersResponse | undefined,
): string {
  if (!task.role || target.role === task.role) return "";
  const missed = `Only a ${roleNoun(task.role)} will also ${task.expert_adds}.`;
  if (target.role) return `This would be the basic version. ${missed}`;
  if (!target.assigned_worker) return `Whoever is free first may only do the basic version. ${missed}`;
  const worker = res?.workers.find((w) => w.worker_id === target.assigned_worker);
  if (!worker || worker.roles.includes(task.role)) return "";
  return `${worker.worker_id} would do the basic version. ${missed}`;
}

/** Why a waiting task may not start: nobody who is on duty may take it. Empty if somebody can. */
export function nobodyFor(target: Pick<JobSummary, "role" | "assigned_worker">, res: WorkersResponse | undefined): string {
  if (!res?.available) return "";
  const { role, assigned_worker: name } = target;
  if (name) {
    return res.workers.some((w) => w.worker_id === name) ? ""
      : `${name} isn't running right now, so this will wait until they are.`;
  }
  if (res.workers.length === 0) return "No workers are running, so this will wait.";
  if (role && !res.workers.some((w) => w.roles.includes(role))) {
    return `No ${(ROLE_NAME[role] ?? role).toLowerCase()} is running right now, so this will wait for one.`;
  }
  return "";
}
