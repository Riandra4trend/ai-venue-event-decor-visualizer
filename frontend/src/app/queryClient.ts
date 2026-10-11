/**
 * React Query client with app-wide defaults:
 * - queries: 30 s fresh, 5 min cache; retries only transient failures (network, timeout, 408/429/5xx);
 *   no retries for 4xx (a 404/403 will not become a 200 by retrying).
 * - mutations: no retry; `networkMode: 'always'` so an offline save fails immediately with a clear
 *   message instead of silently pausing.
 * - every mutation error is toasted unless the mutation handles it itself (`onError` option) or opts out
 *   with `meta: { suppressErrorToast: true }`. 401s are left to the auth flow.
 */
import { MutationCache, QueryClient } from '@tanstack/react-query';
import { isAbortError, isApiError } from '@/api/errors';
import { toast } from '@/components/ui/Toast';

declare module '@tanstack/react-query' {
  interface Register {
    mutationMeta: {
      /** Do not show the global error toast for this mutation. */
      suppressErrorToast?: boolean;
    };
  }
}

export function shouldRetryQuery(failureCount: number, error: unknown): boolean {
  if (isAbortError(error)) return false;
  if (isApiError(error)) {
    if (error.status === 0) return failureCount < 2;
    if (error.status === 408 || error.status === 429 || error.status >= 500) return failureCount < 2;
    return false;
  }
  return failureCount < 1;
}

export function retryDelay(attempt: number, error: unknown): number {
  if (isApiError(error) && error.retryAfter !== null) return Math.min(30_000, Math.max(1, error.retryAfter) * 1000);
  return Math.min(10_000, 800 * 2 ** attempt);
}

export function createQueryClient(): QueryClient {
  return new QueryClient({
    mutationCache: new MutationCache({
      onError: (error, _variables, _context, mutation) => {
        if (mutation.options.onError || mutation.meta?.suppressErrorToast) return;
        if (isAbortError(error)) return;
        if (isApiError(error) && error.status === 401) return;
        toast.error(error);
      },
    }),
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        gcTime: 5 * 60_000,
        retry: shouldRetryQuery,
        retryDelay,
        refetchOnWindowFocus: true,
        refetchOnReconnect: true,
      },
      mutations: {
        retry: false,
        networkMode: 'always',
      },
    },
  });
}
