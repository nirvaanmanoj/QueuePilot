// Data-fetching hooks. TanStack Query caches responses, refetches them on an
// interval (that's what makes the dashboard "live"), de-duplicates identical
// requests, and lets mutations mark cached data as stale.

import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type JobFilters } from "./client";
import type { JobCreate } from "./types";

/** How often live views poll the API. */
export const REFRESH_MS = 2000;

export const useHealth = () =>
  useQuery({ queryKey: ["health"], queryFn: api.health, refetchInterval: 5000, retry: false });

export const useStats = () => useQuery({ queryKey: ["stats"], queryFn: api.stats, refetchInterval: REFRESH_MS });

export const useRecentEvents = (limit = 25) =>
  useQuery({ queryKey: ["events", limit], queryFn: () => api.recentEvents(limit), refetchInterval: REFRESH_MS });

export const useWorkers = () =>
  useQuery({ queryKey: ["workers"], queryFn: api.workers, refetchInterval: REFRESH_MS });

export const useTaskTypes = () =>
  useQuery({ queryKey: ["task-types"], queryFn: api.taskTypes, staleTime: 60_000 });

/** Friendly name for a job type; falls back to the technical one. */
export function useTaskTitle(): (jobType: string) => string {
  const { data } = useTaskTypes();
  return (jobType) => data?.find((t) => t.job_type === jobType)?.title ?? jobType;
}

export const useLatestJobs = (limit: number) =>
  useQuery({ queryKey: ["latest", limit], queryFn: () => api.listJobs({}, undefined, limit), refetchInterval: REFRESH_MS });

export const useJob = (id: string) =>
  useQuery({ queryKey: ["job", id], queryFn: () => api.getJob(id), refetchInterval: REFRESH_MS });

/** Cursor-paginated list ("Load more"); every loaded page refreshes live. */
export const useJobList = (filters: JobFilters) =>
  useInfiniteQuery({
    queryKey: ["jobs", filters],
    queryFn: ({ pageParam }) => api.listJobs(filters, pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: REFRESH_MS,
  });

export const useDeadLetter = (jobType?: string) =>
  useInfiniteQuery({
    queryKey: ["dead-letter", jobType],
    queryFn: ({ pageParam }) => api.deadLetter(pageParam, jobType),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_cursor ?? undefined,
    refetchInterval: REFRESH_MS,
  });

function useInvalidateAll() {
  const qc = useQueryClient();
  return () => qc.invalidateQueries();
}

export function useRetryJob() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: ({ id, extraAttempts }: { id: string; extraAttempts?: number }) =>
      api.retryJob(id, extraAttempts),
    onSuccess: invalidate,
  });
}

export const useExample = () =>
  useMutation({ mutationFn: ({ jobType, n }: { jobType: string; n: number }) => api.example(jobType, n) });

export function useAssignJob() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: ({ id, target }: { id: string; target: { role?: string; assigned_worker?: string } }) => api.assignJob(id, target),
    onSuccess: invalidate,
  });
}

export function useRetryDeadLetter() {
  const invalidate = useInvalidateAll();
  return useMutation({ mutationFn: api.retryDeadLetter, onSuccess: invalidate });
}

export function useSubmitJob() {
  const invalidate = useInvalidateAll();
  return useMutation({
    mutationFn: ({ body, idempotencyKey }: { body: JobCreate; idempotencyKey?: string }) =>
      api.submitJob(body, idempotencyKey),
    onSuccess: invalidate,
  });
}
