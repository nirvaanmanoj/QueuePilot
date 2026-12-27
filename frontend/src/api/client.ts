import type {
  ActivityEvent,
  Health,
  JobCreate,
  JobDetail,
  JobPage,
  JobStatus,
  RetryResult,
  StatsSummary,
  TaskType,
  WorkersResponse,
} from "./types";

// Same-origin path; the Vite dev server (or nginx in Docker) forwards /api/*.
const BASE = "/api";

/** Error carrying the API's {"error": {code, message, details}} body. */
export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly details: unknown;

  constructor(status: number, code: string, message: string, details?: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<{ data: T; response: Response }> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      ...init,
      headers: { "Content-Type": "application/json", ...init?.headers },
    });
  } catch {
    throw new ApiError(0, "network_error", "Cannot reach the QueuePilot API. Is it running on port 8000?");
  }
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const err = (body as { error?: { code?: string; message?: string; details?: unknown } } | null)?.error;
    throw new ApiError(
      response.status,
      err?.code ?? "http_error",
      err?.message ?? `Request failed with status ${response.status}`,
      err?.details,
    );
  }
  return { data: body as T, response };
}

const get = async <T>(path: string): Promise<T> => (await request<T>(path)).data;

function query(params: Record<string, string | number | boolean | string[] | undefined>): string {
  const qs = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === "") continue;
    if (Array.isArray(value)) value.forEach((v) => qs.append(key, v));
    else qs.set(key, String(value));
  }
  const s = qs.toString();
  return s ? `?${s}` : "";
}

export interface JobFilters {
  status?: JobStatus[];
  job_type?: string;
}

export const api = {
  health: () => get<Health>("/health/ready"),
  stats: () => get<StatsSummary>("/stats/summary"),
  recentEvents: (limit = 25) => get<ActivityEvent[]>(`/events/recent${query({ limit })}`),
  taskTypes: () => get<TaskType[]>("/task-types"),
  /** A made-up example; counting n up gives a new one each time. */
  example: (jobType: string, n: number) =>
    get<Record<string, unknown>>(`/task-types/${encodeURIComponent(jobType)}/example${query({ n })}`),
  workers: () => get<WorkersResponse>("/workers"),

  listJobs: (filters: JobFilters, cursor?: string, limit = 25) =>
    get<JobPage>(`/jobs${query({ ...filters, cursor, limit })}`),
  getJob: (id: string) => get<JobDetail>(`/jobs/${encodeURIComponent(id)}`),

  async submitJob(body: JobCreate, idempotencyKey?: string): Promise<{ job: JobDetail; replayed: boolean }> {
    const headers: Record<string, string> = idempotencyKey ? { "Idempotency-Key": idempotencyKey } : {};
    const { data, response } = await request<JobDetail>("/jobs", {
      method: "POST",
      body: JSON.stringify(body),
      headers,
    });
    return { job: data, replayed: response.headers.get("Idempotent-Replayed") === "true" };
  },

  retryJob: async (id: string, extraAttempts = 3) =>
    (
      await request<JobDetail>(`/jobs/${encodeURIComponent(id)}/retry`, {
        method: "POST",
        body: JSON.stringify({ extra_attempts: extraAttempts }),
      })
    ).data,

  assignJob: async (id: string, target: { role?: string; assigned_worker?: string }) =>
    (await request<JobDetail>(`/jobs/${encodeURIComponent(id)}/assign`, { method: "POST", body: JSON.stringify(target) })).data,

  deadLetter: (cursor?: string, job_type?: string) =>
    get<JobPage>(`/dead-letter${query({ cursor, job_type, limit: 25 })}`),

  retryDeadLetter: async (opts: { job_type?: string; include_failed?: boolean }) =>
    (await request<RetryResult>(`/dead-letter/retry${query(opts)}`, { method: "POST", body: "{}" })).data,
};
