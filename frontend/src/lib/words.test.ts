import type { StatsSummary, WorkersResponse } from "../api/types";
import { assignedTo, eventWords, nobodyFor, plainError, workerSentence, workSentence } from "./words";

const stats = (running: number, queued: number, retrying = 0) =>
  ({ queue_depth: queued, by_status: { RUNNING: running, RETRYING: retrying } }) as StatsSummary;

const worker = (id: string, running: number) => ({
  worker_id: id, hostname: "LAPTOP-SECRET", pid: 13392, concurrency: 4, running,
  running_job_ids: ["7222b8af"], started_at: "", last_seen: "", roles: ["writer"],
});
const team = (...running: number[]): WorkersResponse =>
  ({ available: true, workers: running.map((n, i) => worker(`w${i}`, n)) });

it("describes the work", () => {
  expect(workSentence(stats(0, 0))).toBe("Nothing waiting.");
  expect(workSentence(stats(1, 0))).toBe("1 task in progress.");
  expect(workSentence(stats(3, 10, 2))).toBe("3 tasks in progress, 12 waiting.");
});

it("describes the workers without exposing process details", () => {
  expect(workerSentence(team(0, 4))).toBe("1 worker free.");
  expect(workerSentence(team(4, 4))).toBe("Every worker is busy.");
  expect(workerSentence(team())).toContain("No workers are running");
  expect(workerSentence({ available: false, workers: [] })).toContain("can't be checked");
});

it("says who a task is for", () => {
  expect(assignedTo({ role: null, assigned_worker: null })).toBe("Anyone");
  expect(assignedTo({ role: "data", assigned_worker: null })).toBe("Data clerk");
  expect(assignedTo({ role: null, assigned_worker: "Ana" })).toBe("Ana");
});

it("puts events into words", () => {
  expect(eventWords({ from_status: null, to_status: "QUEUED", message: "submitted" })).toBe("added");
  expect(eventWords({ from_status: "QUEUED", to_status: "RUNNING", message: "attempt 1 claimed by Ana" })).toBe("started");
  expect(eventWords({ from_status: "QUEUED", to_status: "QUEUED", message: "assigned to Writer" })).toBe("assigned to Writer");
});

it("puts errors into words", () => {
  expect(plainError("PermanentError: The text is empty\nTraceback")).toBe("The text is empty");
  expect(plainError("lease expired: worker host-123 stopped renewing it")).not.toContain("host-123");
  expect(plainError("timed out after 5s (job process killed)")).toBe("Took longer than its 5-second limit.");
});

it("knows when nobody can take a task", () => {
  expect(nobodyFor({ role: "writer", assigned_worker: null }, team(0))).toBe("");
  expect(nobodyFor({ role: "web", assigned_worker: null }, team(0))).toContain("No web checker");
  expect(nobodyFor({ role: null, assigned_worker: "Zoe" }, team(0))).toContain("Zoe isn't running");
  expect(nobodyFor({ role: null, assigned_worker: null }, team())).toContain("No workers");
});
