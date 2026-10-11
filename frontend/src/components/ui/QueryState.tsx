/**
 * Renders the standard loading / error (with retry) / forbidden / not-found / empty states of a React
 * Query result, and the content once data is available.
 *
 *   const q = useQuery(...);
 *   <QueryState query={q} loading={<SkeletonCards />} empty={<EmptyState … />}>
 *     {(data) => <VenueGrid venues={data.items} />}
 *   </QueryState>
 */
import { type ReactNode } from 'react';
import { isApiError } from '@/api/errors';
import { ErrorState } from './ErrorState';
import { LoadingBlock } from './Spinner';

export interface QueryLike<T> {
  data: T | undefined;
  error: unknown;
  isPending: boolean;
  isError: boolean;
  isFetching?: boolean;
  refetch: () => unknown;
}

export interface QueryStateProps<T> {
  query: QueryLike<T>;
  children: (data: T) => ReactNode;
  loading?: ReactNode;
  empty?: ReactNode;
  /** Default: arrays with no elements and `{items: []}` list envelopes are empty. */
  isEmpty?: (data: T) => boolean;
  /** Custom rendering for 404 (e.g. a "venue not found" page). */
  notFound?: ReactNode;
  /** Custom rendering for 403. */
  forbidden?: ReactNode;
  compact?: boolean;
}

export function defaultIsEmpty(data: unknown): boolean {
  if (data === null || data === undefined) return true;
  if (Array.isArray(data)) return data.length === 0;
  if (typeof data === 'object' && Array.isArray((data as { items?: unknown }).items)) {
    return (data as { items: unknown[] }).items.length === 0;
  }
  return false;
}

export function QueryState<T>({ query, children, loading, empty, isEmpty, notFound, forbidden, compact }: QueryStateProps<T>) {
  if (query.isPending && query.data === undefined && !query.isError) return <>{loading ?? <LoadingBlock />}</>;
  if (query.isError && query.data === undefined) {
    const err = query.error;
    if (isApiError(err) && err.isNotFound && notFound) return <>{notFound}</>;
    if (isApiError(err) && err.isForbidden && forbidden) return <>{forbidden}</>;
    return (
      <ErrorState
        error={err}
        compact={compact}
        onRetry={() => {
          void query.refetch();
        }}
        retrying={query.isFetching}
      />
    );
  }
  const data = query.data as T;
  if (empty !== undefined && (isEmpty ? isEmpty(data) : defaultIsEmpty(data))) return <>{empty}</>;
  return <>{children(data)}</>;
}
