/**
 * Hand-written shapes shared by all features (stable parts of the API contract, ARCHITECTURE §2.8/§3).
 * Feature-specific DTOs come from the generated `schema.d.ts`:
 *   import type { components } from '@/api/schema';
 *   type VenueOut = components['schemas']['VenueOut'];
 */
import type { JobStatus } from '@/lib/enums';

/** Every list endpoint returns this envelope. */
export interface ListResponse<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface ApiErrorBody {
  error: { code: string; message: string; details: unknown };
}

export interface JobError {
  code: string;
  message: string;
  details?: unknown;
}

/** `GET /api/v1/jobs/{id}` (§2.8). */
export interface JobOut<TResult = unknown> {
  id: string;
  type: string;
  status: JobStatus;
  /** 0..1 */
  progress: number;
  progress_message: string | null;
  result: TResult | null;
  error: JobError | null;
  attempts: number;
  created_at: string;
  started_at: string | null;
  finished_at: string | null;
  entity_type: string | null;
  entity_id: string | null;
}

/** Pagination query accepted by list endpoints (`limit` ≤ 200). */
export interface PageParams {
  limit?: number;
  offset?: number;
}
