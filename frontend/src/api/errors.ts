/**
 * API error model. Every failed request (backend error envelope, FastAPI default `{detail}`, proxy HTML
 * pages, network failures and timeouts) is normalized into one `ApiError`:
 *
 *   { status, code, message, details, requestId, retryAfter }
 *
 * - Backend envelope (§2.5): `{"error": {"code": "venue.not_found", "message": "<localized>", "details": …,
 *   "request_id": …}}`. The server message is already localized via Accept-Language and is used as-is; the
 *   request id comes from the `X-Request-ID` header, else from the envelope.
 * - Anything else gets a stable code (`not_found`, `rate_limited`, `network_error`, …) and a message
 *   localized on the client (`common:errors.*`).
 * - `status` is 0 for failures without an HTTP response (network, timeout).
 * - Aborted requests are NOT converted: the original `AbortError` is rethrown so React Query and callers can
 *   tell cancellation from failure (see `isAbortError`).
 */
import i18n from '@/i18n';

export interface ValidationIssue {
  loc: Array<string | number>;
  msg: string;
  type?: string;
}

export interface ApiErrorInit {
  status: number;
  code: string;
  message?: string;
  details?: unknown;
  requestId?: string | null;
  retryAfter?: number | null;
  cause?: unknown;
}

const STATUS_CODES: Record<number, string> = {
  400: 'bad_request',
  401: 'unauthorized',
  403: 'forbidden',
  404: 'not_found',
  405: 'method_not_allowed',
  408: 'timeout',
  409: 'conflict',
  410: 'gone',
  413: 'payload_too_large',
  415: 'unsupported_media',
  422: 'validation_error',
  429: 'rate_limited',
  500: 'internal_error',
  502: 'bad_gateway',
  503: 'service_unavailable',
  504: 'gateway_timeout',
};

/** i18n key (in `common`) of the generic message for a status/code. */
export function fallbackMessageKey(status: number, code?: string): string {
  if (code === 'network_error') return 'errors.network';
  if (code === 'timeout' || status === 408 || status === 504) return 'errors.timeout';
  if (code === 'aborted') return 'errors.aborted';
  if (code === 'bad_response') return 'errors.badResponse';
  switch (status) {
    case 400:
      return 'errors.badRequest';
    case 401:
      return 'errors.unauthorized';
    case 403:
      return 'errors.forbidden';
    case 404:
      return 'errors.notFound';
    case 410:
      return 'errors.gone';
    case 409:
      return 'errors.conflict';
    case 413:
      return 'errors.payloadTooLarge';
    case 415:
      return 'errors.unsupportedMedia';
    case 422:
      return 'errors.validation';
    case 429:
      return 'errors.rateLimited';
    case 502:
    case 503:
      return 'errors.unavailable';
    default:
      return status >= 500 ? 'errors.server' : 'errors.generic';
  }
}

function localizedFallback(status: number, code?: string): string {
  return i18n.t(fallbackMessageKey(status, code), { ns: 'common' });
}

export class ApiError extends Error {
  /** HTTP status; 0 when no response was received (network error, timeout). */
  readonly status: number;
  /** Stable machine code, e.g. `venue.not_found`, `validation_error`, `network_error`. */
  readonly code: string;
  readonly details: unknown;
  readonly requestId: string | null;
  /** Seconds to wait before retrying (from `Retry-After`), when provided. */
  readonly retryAfter: number | null;

  constructor(init: ApiErrorInit) {
    super(init.message || localizedFallback(init.status, init.code), init.cause !== undefined ? { cause: init.cause } : undefined);
    this.name = 'ApiError';
    this.status = init.status;
    this.code = init.code;
    this.details = init.details ?? null;
    this.requestId = init.requestId ?? null;
    this.retryAfter = init.retryAfter ?? null;
  }

  get isNetworkError(): boolean {
    return this.code === 'network_error';
  }
  get isTimeout(): boolean {
    return this.code === 'timeout';
  }
  get isUnauthorized(): boolean {
    return this.status === 401;
  }
  get isForbidden(): boolean {
    return this.status === 403;
  }
  get isNotFound(): boolean {
    return this.status === 404 || this.status === 410;
  }
  get isConflict(): boolean {
    return this.status === 409;
  }
  get isValidation(): boolean {
    return this.status === 422 || this.code === 'validation_error';
  }
  get isRateLimited(): boolean {
    return this.status === 429;
  }
  get isServerError(): boolean {
    return this.status >= 500;
  }

  /**
   * Field-level messages from validation details: FastAPI issues `[{loc: ['body','email'], msg}]` become
   * `{ email: msg }` (nested paths joined with dots); `{field: message}` objects are passed through.
   */
  fieldErrors(): Record<string, string> {
    return extractFieldErrors(this.details);
  }
}

export function extractFieldErrors(details: unknown): Record<string, string> {
  const out: Record<string, string> = {};
  if (Array.isArray(details)) {
    for (const item of details) {
      if (!item || typeof item !== 'object') continue;
      const issue = item as Partial<ValidationIssue> & { field?: string; message?: string };
      const msg = typeof issue.msg === 'string' ? issue.msg : typeof issue.message === 'string' ? issue.message : null;
      if (!msg) continue;
      let key: string | null = null;
      if (Array.isArray(issue.loc)) {
        const parts = issue.loc.filter((p, i) => !(i === 0 && (p === 'body' || p === 'query' || p === 'path' || p === 'header')));
        key = parts.length ? parts.map(String).join('.') : null;
      } else if (typeof issue.field === 'string') {
        key = issue.field;
      }
      if (key && !(key in out)) out[key] = msg.replace(/^Value error, /, '');
    }
  } else if (details && typeof details === 'object') {
    const maybeFields = (details as { fields?: unknown }).fields ?? details;
    if (maybeFields && typeof maybeFields === 'object' && !Array.isArray(maybeFields)) {
      for (const [k, v] of Object.entries(maybeFields as Record<string, unknown>)) {
        if (typeof v === 'string') out[k] = v;
        else if (Array.isArray(v) && typeof v[0] === 'string') out[k] = v[0];
      }
    }
  }
  return out;
}

export function isApiError(error: unknown): error is ApiError {
  return error instanceof ApiError;
}

/** True for cancellations (`AbortController.abort()`, React Query cancellation, unmounts). */
export function isAbortError(error: unknown): boolean {
  if (!error || typeof error !== 'object') return false;
  const e = error as { name?: string; code?: string };
  return e.name === 'AbortError' || (error instanceof ApiError && error.code === 'aborted');
}

/** Parses `Retry-After` (delta-seconds or HTTP date) into seconds. */
export function parseRetryAfter(value: string | null | undefined, now: number = Date.now()): number | null {
  if (!value) return null;
  const trimmed = value.trim();
  if (/^\d+$/.test(trimmed)) return Number(trimmed);
  const at = Date.parse(trimmed);
  if (Number.isNaN(at)) return null;
  return Math.max(0, Math.ceil((at - now) / 1000));
}

/**
 * Builds an ApiError from a status and an already-parsed body (object, string or null).
 */
export function normalizeErrorBody(
  status: number,
  body: unknown,
  meta: { requestId?: string | null; retryAfter?: number | null } = {},
): ApiError {
  let code: string | undefined;
  let message: string | undefined;
  let details: unknown = null;
  let bodyRequestId: string | null = null;

  if (body && typeof body === 'object' && !Array.isArray(body)) {
    const obj = body as Record<string, unknown>;
    const env = obj.error;
    if (env && typeof env === 'object' && !Array.isArray(env)) {
      const e = env as Record<string, unknown>;
      if (typeof e.code === 'string' && e.code) code = e.code;
      if (typeof e.message === 'string' && e.message.trim()) message = e.message;
      if (typeof e.request_id === 'string' && e.request_id) bodyRequestId = e.request_id;
      details = e.details ?? null;
    } else if (typeof env === 'string' && env.trim()) {
      code = env;
    }
    if ('detail' in obj && details === null) {
      const detail = obj.detail;
      if (Array.isArray(detail)) {
        code ??= 'validation_error';
        details = detail;
      } else if (detail !== undefined && detail !== null) {
        details = detail;
      }
    }
  } else if (typeof body === 'string' && body.trim()) {
    details = body.length > 500 ? `${body.slice(0, 500)}…` : body;
  }

  code ??= STATUS_CODES[status] ?? (status >= 500 ? 'internal_error' : `http_${status}`);
  return new ApiError({
    status,
    code,
    message: message ?? localizedFallback(status, code),
    details,
    requestId: meta.requestId ?? bodyRequestId,
    retryAfter: meta.retryAfter ?? null,
  });
}

/** Reads and normalizes an error `Response` (body read once; never throws). */
export async function errorFromResponse(response: Response): Promise<ApiError> {
  let body: unknown = null;
  try {
    const text = await response.text();
    const type = response.headers.get('content-type') ?? '';
    if (text) {
      if (type.includes('json') || /^\s*[{[]/.test(text)) {
        try {
          body = JSON.parse(text);
        } catch {
          body = text;
        }
      } else {
        body = text;
      }
    }
  } catch {
    body = null;
  }
  return normalizeErrorBody(response.status, body, {
    requestId: response.headers.get('x-request-id'),
    retryAfter: parseRetryAfter(response.headers.get('retry-after')),
  });
}

const isOffline = (): boolean => typeof navigator !== 'undefined' && navigator.onLine === false;

export function networkError(cause?: unknown): ApiError {
  const message = isOffline() ? i18n.t('errors.offline', { ns: 'common' }) : undefined;
  return new ApiError({ status: 0, code: 'network_error', message, cause });
}

export function timeoutError(cause?: unknown): ApiError {
  return new ApiError({ status: 0, code: 'timeout', cause });
}

export function badResponseError(status: number, cause?: unknown): ApiError {
  return new ApiError({ status, code: 'bad_response', cause });
}

/**
 * Converts any thrown value into an ApiError (aborts stay aborts, so check `isAbortError` first).
 */
export function toApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  if (error instanceof TypeError) return networkError(error); // fetch() network failures are TypeErrors
  if (error && typeof error === 'object' && (error as { name?: string }).name === 'TimeoutError') {
    return timeoutError(error);
  }
  return new ApiError({
    status: 0,
    code: 'client_error',
    message: i18n.t('errors.generic', { ns: 'common' }),
    cause: error,
  });
}

/**
 * User-facing message for any error (localized). Only `ApiError`s carry server/HTTP-specific text; other
 * exceptions (bugs, unexpected values) get the generic message so internals never leak to users.
 */
export function getErrorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (isAbortError(error)) return i18n.t('errors.aborted', { ns: 'common' });
  return i18n.t('errors.generic', { ns: 'common' });
}

export const serverErrorReference = (error: unknown): string | null =>
  error instanceof ApiError && error.isServerError ? error.requestId : null;
