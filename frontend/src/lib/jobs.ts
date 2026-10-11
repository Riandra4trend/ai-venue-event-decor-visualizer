/**
 * Background job polling (ARCHITECTURE §2.8: `GET /api/v1/jobs/{id}`, `POST /jobs/{id}/cancel`).
 *
 *   const { status, progress, result, error, isTerminal } = useJob<PreviewResult>(jobId, {
 *     onSuccess: () => queryClient.invalidateQueries({ queryKey: ['previews'] }),
 *   });
 *
 * Polls with backoff 0.5 s → ×1.5 → 3 s cap and stops on a terminal status (succeeded/failed/cancelled)
 * or when the job no longer exists. Transient network errors keep polling (with backoff).
 */
import { useCallback, useEffect, useRef } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import { ApiError, isAbortError, isApiError } from '@/api/errors';
import type { JobOut } from '@/api/types';
import { isTerminalJobStatus, type JobStatus } from './enums';

export const jobKeys = {
  all: ['jobs'] as const,
  detail: (id: string) => ['jobs', id] as const,
};

export const JOB_POLL_MIN_MS = 500;
export const JOB_POLL_MAX_MS = 3000;

/** Delay before poll number `attempt` (0-based): 500, 750, 1125, 1688, 2531, 3000, 3000… */
export function jobPollInterval(attempt: number): number {
  const n = Math.max(0, Math.floor(attempt));
  return Math.min(JOB_POLL_MAX_MS, Math.round(JOB_POLL_MIN_MS * 1.5 ** n));
}

export function fetchJob<TResult = unknown>(jobId: string, signal?: AbortSignal): Promise<JobOut<TResult>> {
  return api.get<JobOut<TResult>>(`/jobs/${encodeURIComponent(jobId)}`, { signal });
}

export function cancelJob(jobId: string): Promise<JobOut> {
  return api.post<JobOut>(`/jobs/${encodeURIComponent(jobId)}/cancel`);
}

function isGone(error: unknown): boolean {
  return isApiError(error) && (error.status === 404 || error.status === 403 || error.status === 410);
}

/**
 * Promise-based polling for non-React flows. Resolves with the terminal job (any terminal status);
 * rejects on abort, on a missing job, or after `timeoutMs`.
 */
export async function waitForJob<TResult = unknown>(
  jobId: string,
  options: { signal?: AbortSignal; timeoutMs?: number; onUpdate?: (job: JobOut<TResult>) => void } = {},
): Promise<JobOut<TResult>> {
  const started = Date.now();
  let attempt = 0;
  let networkFailures = 0;
  for (;;) {
    if (options.signal?.aborted) throw new DOMException('Aborted', 'AbortError');
    try {
      const job = await fetchJob<TResult>(jobId, options.signal);
      networkFailures = 0;
      options.onUpdate?.(job);
      if (isTerminalJobStatus(job.status)) return job;
    } catch (err) {
      if (isAbortError(err) || isGone(err)) throw err;
      if (isApiError(err) && err.status > 0 && err.status < 500 && err.status !== 429) throw err;
      networkFailures += 1;
      if (networkFailures > 8) throw err;
    }
    if (options.timeoutMs && Date.now() - started > options.timeoutMs) {
      throw new ApiError({ status: 0, code: 'timeout' });
    }
    const delay = jobPollInterval(attempt++);
    await new Promise<void>((resolve, reject) => {
      const onAbort = () => {
        clearTimeout(timer);
        reject(new DOMException('Aborted', 'AbortError'));
      };
      const timer = setTimeout(() => {
        options.signal?.removeEventListener('abort', onAbort);
        resolve();
      }, delay);
      options.signal?.addEventListener('abort', onAbort, { once: true });
    });
  }
}

export interface UseJobOptions<TResult> {
  enabled?: boolean;
  /** Job object already returned by the enqueueing endpoint (avoids an initial loading state). */
  initialJob?: JobOut<TResult> | null;
  onSuccess?: (job: JobOut<TResult>) => void;
  /** Called when the job fails or is cancelled. */
  onError?: (job: JobOut<TResult>) => void;
  onSettled?: (job: JobOut<TResult>) => void;
}

export interface UseJobResult<TResult> {
  job: JobOut<TResult> | undefined;
  /** Job status, or undefined while there is no job id / before the first response. */
  status: JobStatus | undefined;
  /** 0..1 */
  progress: number;
  progressMessage: string | null;
  result: TResult | null;
  /** Job failure (`job.error`) or the polling error (e.g. job not found). */
  error: { code: string; message: string } | null;
  isPolling: boolean;
  isTerminal: boolean;
  isRunning: boolean;
  isSucceeded: boolean;
  isFailed: boolean;
  isCancelled: boolean;
  cancel: () => Promise<void>;
  refetch: () => void;
}

export function useJob<TResult = unknown>(
  jobId: string | null | undefined,
  options: UseJobOptions<TResult> = {},
): UseJobResult<TResult> {
  const queryClient = useQueryClient();
  const callbacks = useRef(options);
  useEffect(() => {
    callbacks.current = options;
  });

  const enabled = !!jobId && options.enabled !== false;
  const initial = options.initialJob && options.initialJob.id === jobId ? options.initialJob : undefined;

  const query = useQuery<JobOut<TResult>, Error>({
    queryKey: jobKeys.detail(jobId ?? ''),
    queryFn: ({ signal }) => fetchJob<TResult>(jobId as string, signal),
    enabled,
    initialData: initial,
    initialDataUpdatedAt: initial ? 0 : undefined, // stale → poll immediately
    staleTime: 0,
    gcTime: 10 * 60_000,
    refetchOnWindowFocus: (q) => !(q.state.data && isTerminalJobStatus(q.state.data.status)),
    refetchInterval: (q) => {
      const data = q.state.data;
      if (data && isTerminalJobStatus(data.status)) return false;
      if (isGone(q.state.error)) return false;
      return jobPollInterval(q.state.dataUpdateCount + q.state.errorUpdateCount);
    },
    retry: (count, error) => !isGone(error) && !(isApiError(error) && error.status === 401) && count < 3,
    retryDelay: (count) => jobPollInterval(count + 1),
  });

  const job = enabled ? query.data : undefined;
  const status = job?.status;
  const terminal = isTerminalJobStatus(status);

  const firedFor = useRef<string | null>(null);
  useEffect(() => {
    if (!job || !isTerminalJobStatus(job.status)) return;
    const key = `${job.id}:${job.status}`;
    if (firedFor.current === key) return;
    firedFor.current = key;
    const cb = callbacks.current;
    if (job.status === 'succeeded') cb.onSuccess?.(job);
    else cb.onError?.(job);
    cb.onSettled?.(job);
  }, [job]);

  const cancel = useCallback(async () => {
    if (!jobId) return;
    const updated = await cancelJob(jobId);
    queryClient.setQueryData(jobKeys.detail(jobId), updated);
    await queryClient.invalidateQueries({ queryKey: jobKeys.detail(jobId) });
  }, [jobId, queryClient]);

  const pollError = enabled && query.error && !isAbortError(query.error) ? query.error : null;
  const error = job?.error
    ? { code: job.error.code, message: job.error.message }
    : pollError
      ? {
          code: isApiError(pollError) ? pollError.code : 'client_error',
          message: pollError.message,
        }
      : null;

  return {
    job,
    status,
    progress: Math.min(1, Math.max(0, job?.progress ?? (status === 'succeeded' ? 1 : 0))),
    progressMessage: job?.progress_message ?? null,
    result: status === 'succeeded' ? ((job?.result ?? null) as TResult | null) : null,
    error,
    isPolling: enabled && !terminal && !isGone(query.error),
    isTerminal: terminal,
    isRunning: status === 'queued' || status === 'running',
    isSucceeded: status === 'succeeded',
    isFailed: status === 'failed' || (!!pollError && isGone(pollError)),
    isCancelled: status === 'cancelled',
    cancel,
    refetch: () => {
      void query.refetch();
    },
  };
}
