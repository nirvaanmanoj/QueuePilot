// Mirrors backend/app/schemas.py. Keep the two in sync: the TypeScript
// compiler then catches any page that reads a field the API doesn't send.

export const JOB_STATUSES = [
  "PENDING",
  "QUEUED",
  "RUNNING",
  "RETRYING",
  "COMPLETED",
  "FAILED",
  "DEAD",
] as const;
export type JobStatus = (typeof JOB_STATUSES)[number];

export const ATTEMPT_OUTCOMES = ["SUCCEEDED", "ERROR", "TIMEOUT", "LEASE_EXPIRED", "CANCELLED"] as const;
export type AttemptOutcome = (typeof ATTEMPT_OUTCOMES)[number];

export interface JobSummary {
  id: string;
  job_type: string;
  status: JobStatus;
  priority: number;
  attempts: number;
  max_attempts: number;
  run_at: string;
  created_at: string;
  updated_at: string;
  finished_at: string | null;
  duration_ms: number | null;
  last_error: string | null;
  dead_lettered_at: string | null;
  role: string | null;
  assigned_worker: string | null;
  /** What the task is about: a web address, a document name, the first words of a text. */
  subject: string | null;
}

export interface Attempt {
  attempt_number: number;
  worker_id: string;
  lease_token: number;
  started_at: string;
  finished_at: string | null;
  outcome: AttemptOutcome | null;
  error: string | null;
  duration_ms: number | null;
}

export interface JobEvent {
  from_status: JobStatus | null;
  to_status: JobStatus;
  message: string | null;
  created_at: string;
}

export interface JobDetail extends JobSummary {
  payload: Record<string, unknown>;
  result: Record<string, unknown> | null;
  timeout_seconds: number;
  idempotency_key: string | null;
  lease_owner: string | null;
  lease_expires_at: string | null;
  started_at: string | null;
  attempt_history: Attempt[];
  events: JobEvent[];
}

export interface JobPage {
  items: JobSummary[];
  next_cursor: string | null;
}

export interface StatsSummary {
  total: number;
  by_status: Record<JobStatus, number>;
  queue_depth: number;
  scheduled: number;
  avg_duration_ms: number | null;
  p95_duration_ms: number | null;
  completed_last_minute: number;
  retries: {
    jobs_with_retries: number;
    total_retries: number;
    attempts_by_outcome: Record<AttemptOutcome, number>;
  };
}

export interface ActivityEvent extends JobEvent {
  id: number;
  job_id: string;
  job_type: string;
}

export interface JobCreate {
  job_type: string;
  payload: Record<string, unknown>;
  priority?: number;
  run_at?: string;
  max_attempts?: number;
  timeout_seconds?: number;
  role?: string;
  assigned_worker?: string;
}

export interface RetryResult {
  retried: number;
  job_ids: string[];
}

export interface WorkerInfo {
  worker_id: string;
  hostname: string;
  pid: number;
  concurrency: number;
  running: number;
  running_job_ids: string[];
  started_at: string;
  last_seen: string;
  roles: string[];
}

export interface TaskField {
  name: string;
  label: string;
  kind: "text" | "long_text" | "number" | "yes_no";
  help: string;
  required: boolean;
  min: number | null;
  max: number | null;
}

export interface TaskType {
  job_type: string;
  title: string;
  description: string;
  role: string | null;
  /** What only that role does: "A web checker would also ..." */
  expert_adds: string;
  group: "everyday" | "test";
  fields: TaskField[];
}

export interface WorkersResponse {
  available: boolean;
  workers: WorkerInfo[];
}

export interface Health {
  status: string;
  checks: Record<string, string>;
}
