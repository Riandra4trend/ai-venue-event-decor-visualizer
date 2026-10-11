/**
 * HTTP client for the Decor Visualizer API (ARCHITECTURE §6).
 *
 *   const venue = await api.get<VenueOut>(`/venues/${id}`, { signal });
 *   await api.post('/venues', { name });
 *   await api.upload<PhotoOut>(`/venues/${id}/photos`, form, { onProgress: (p) => setPct(p.fraction) });
 *
 * - Paths are relative to `/api/v1` (`API_BASE`); absolute URLs and root paths under `/api/` or `/files/`
 *   are used as-is.
 * - Sends `Accept-Language` (UI locale), `Authorization: Bearer …` and `X-Org-Id` (current org).
 * - On 401 it refreshes the session once (single-flight) and retries; if that fails the session is cleared
 *   and AuthProvider sends the user to /login.
 * - JSON bodies are serialized automatically; FormData/Blob/URLSearchParams/strings are sent as-is.
 * - 204/empty responses resolve to `undefined`. Errors reject with `ApiError` (see errors.ts); aborts
 *   reject with the original `AbortError`.
 * - Query values: arrays repeat the key (`?ids=a&ids=b`, FastAPI style) unless `arrayFormat: 'comma'`;
 *   `null`/`undefined` are skipped; Dates become ISO strings.
 */
import { getLocale } from '@/i18n';
import { clearTokens, getAccessToken, getOrgId, refreshTokens, reportOrgAccessLost } from '@/lib/auth/tokens';
import { API_BASE, DEFAULT_TIMEOUT_MS } from './config';
import {
  ApiError,
  badResponseError,
  errorFromResponse,
  isAbortError,
  networkError,
  normalizeErrorBody,
  parseRetryAfter,
  timeoutError,
} from './errors';

export type QueryPrimitive = string | number | boolean | Date | null | undefined;
export type QueryParams = Record<string, QueryPrimitive | readonly QueryPrimitive[]>;

export interface RequestOptions {
  query?: QueryParams;
  signal?: AbortSignal;
  headers?: Record<string, string>;
  /** How to read a successful response (default `json`). `response` returns the raw Response. */
  responseType?: 'json' | 'blob' | 'text' | 'response';
  /** Milliseconds before the request fails with `timeout` (default 60 s; 0 disables). */
  timeoutMs?: number;
  arrayFormat?: 'repeat' | 'comma';
  /** Set false to send the request without credentials (no Authorization / X-Org-Id, no refresh). */
  auth?: boolean;
}

export interface UploadProgress {
  loaded: number;
  /** Total bytes when known. */
  total: number | null;
  /** 0..1 when the total is known. */
  fraction: number | null;
}

export interface UploadOptions {
  method?: 'POST' | 'PUT' | 'PATCH';
  query?: QueryParams;
  signal?: AbortSignal;
  headers?: Record<string, string>;
  onProgress?: (progress: UploadProgress) => void;
  /** Milliseconds for the whole upload (default: none). */
  timeoutMs?: number;
  auth?: boolean;
}

export interface ApiClient {
  readonly base: string;
  get<T>(path: string, options?: RequestOptions): Promise<T>;
  post<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T>;
  put<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T>;
  patch<T>(path: string, body?: unknown, options?: RequestOptions): Promise<T>;
  delete<T = void>(path: string, options?: RequestOptions & { body?: unknown }): Promise<T>;
  upload<T>(path: string, formData: FormData, options?: UploadOptions): Promise<T>;
  /** Absolute-path URL for `path` + query (no credentials — for public/signed resources). */
  url(path: string, query?: QueryParams, arrayFormat?: 'repeat' | 'comma'): string;
}

/* ------------------------------------------------------------------------------------------------ */
/* URL building                                                                                      */
/* ------------------------------------------------------------------------------------------------ */

function serializeValue(value: Exclude<QueryPrimitive, null | undefined>): string {
  if (value instanceof Date) return Number.isNaN(value.getTime()) ? '' : value.toISOString();
  return String(value);
}

/** `{a: 1, b: ['x','y'], c: null}` → `a=1&b=x&b=y` (no leading `?`). */
export function buildQuery(query?: QueryParams, arrayFormat: 'repeat' | 'comma' = 'repeat'): string {
  if (!query) return '';
  const params = new URLSearchParams();
  for (const [key, raw] of Object.entries(query)) {
    if (raw === undefined || raw === null) continue;
    if (Array.isArray(raw)) {
      const values = (raw as readonly QueryPrimitive[])
        .filter((v): v is Exclude<QueryPrimitive, null | undefined> => v !== null && v !== undefined)
        .map(serializeValue);
      if (!values.length) continue;
      if (arrayFormat === 'comma') params.append(key, values.join(','));
      else for (const v of values) params.append(key, v);
    } else {
      const v = serializeValue(raw as Exclude<QueryPrimitive, null | undefined>);
      if (raw instanceof Date && !v) continue;
      params.append(key, v);
    }
  }
  return params.toString();
}

export function resolvePath(path: string, base: string = API_BASE): string {
  if (/^https?:\/\//i.test(path)) return path;
  if (path.startsWith('/api/') || path.startsWith('/files/') || path === '/api') return path;
  const p = path.startsWith('/') ? path : `/${path}`;
  return `${base}${p === '/' ? '' : p}`;
}

export function buildUrl(
  path: string,
  query?: QueryParams,
  arrayFormat: 'repeat' | 'comma' = 'repeat',
  base: string = API_BASE,
): string {
  const url = resolvePath(path, base);
  const qs = buildQuery(query, arrayFormat);
  if (!qs) return url;
  return `${url}${url.includes('?') ? '&' : '?'}${qs}`;
}

/** `ws(s)://<host>/api/v1/ws/...?...` for the current page origin. */
export function buildWsUrl(path: string, query?: QueryParams): string {
  const rel = buildUrl(path, query);
  if (/^wss?:\/\//i.test(rel)) return rel;
  if (typeof window === 'undefined') return rel;
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
  return `${proto}//${window.location.host}${rel}`;
}

/* ------------------------------------------------------------------------------------------------ */
/* Core                                                                                              */
/* ------------------------------------------------------------------------------------------------ */

export interface ClientConfig {
  base: string;
  /** Attach the user session (Authorization, X-Org-Id) and refresh on 401. */
  auth: boolean;
  /** Extra headers computed per request (e.g. share-page voter token). */
  extraHeaders?: () => Record<string, string>;
  /** Observe every ApiError (e.g. to clear a stale share session). */
  onError?: (error: ApiError, request: { method: string; path: string; headers: Headers }) => void;
}

function isBodyInit(body: unknown): body is BodyInit {
  return (
    typeof body === 'string' ||
    (typeof FormData !== 'undefined' && body instanceof FormData) ||
    (typeof Blob !== 'undefined' && body instanceof Blob) ||
    (typeof URLSearchParams !== 'undefined' && body instanceof URLSearchParams) ||
    body instanceof ArrayBuffer ||
    ArrayBuffer.isView(body)
  );
}

interface LinkedSignal {
  signal: AbortSignal;
  timedOut: () => boolean;
  dispose: () => void;
}

/** Combines the caller's signal with an optional timeout. */
function linkSignal(external: AbortSignal | undefined, timeoutMs: number): LinkedSignal {
  const controller = new AbortController();
  let timedOut = false;
  const onAbort = () => controller.abort(external?.reason);
  if (external) {
    if (external.aborted) controller.abort(external.reason);
    else external.addEventListener('abort', onAbort, { once: true });
  }
  const timer =
    timeoutMs > 0
      ? setTimeout(() => {
          timedOut = true;
          controller.abort(new DOMException('The request timed out', 'TimeoutError'));
        }, timeoutMs)
      : null;
  return {
    signal: controller.signal,
    timedOut: () => timedOut,
    dispose: () => {
      if (timer) clearTimeout(timer);
      external?.removeEventListener('abort', onAbort);
    },
  };
}

function abortError(reason?: unknown): unknown {
  if (reason && typeof reason === 'object' && (reason as { name?: string }).name === 'AbortError') return reason;
  return new DOMException('The request was aborted', 'AbortError');
}

async function parseBody<T>(response: Response, type: RequestOptions['responseType']): Promise<T> {
  if (type === 'response') return response as unknown as T;
  if (type === 'blob') return (await response.blob()) as unknown as T;
  if (type === 'text') return (await response.text()) as unknown as T;
  if (response.status === 204 || response.status === 205) return undefined as T;
  const text = await response.text();
  if (!text.trim()) return undefined as T;
  try {
    return JSON.parse(text) as T;
  } catch (err) {
    throw badResponseError(response.status, err);
  }
}

/** Ends the session after an unrecoverable 401 (AuthProvider reacts to the token change). */
function endSession(): void {
  if (getAccessToken()) clearTokens('expired');
}

/** Error codes meaning "this user is not (or no longer) a member of the organization in X-Org-Id". */
export const ORG_ACCESS_LOST_CODES: ReadonlySet<string> = new Set(['org.not_member', 'org.no_membership']);

export function createClient(config: ClientConfig): ApiClient {
  const buildHeaders = (extra: Record<string, string> | undefined, accessToken: string | null, useAuth: boolean) => {
    const headers = new Headers();
    headers.set('Accept', 'application/json');
    headers.set('Accept-Language', getLocale());
    if (useAuth) {
      if (accessToken) headers.set('Authorization', `Bearer ${accessToken}`);
      const orgId = getOrgId();
      if (orgId) headers.set('X-Org-Id', orgId);
    }
    const computed = config.extraHeaders?.();
    for (const [k, v] of Object.entries(computed ?? {})) if (v) headers.set(k, v);
    for (const [k, v] of Object.entries(extra ?? {})) headers.set(k, v);
    return headers;
  };

  const report = (error: ApiError, method: string, path: string, headers: Headers) => {
    try {
      config.onError?.(error, { method, path, headers });
    } catch {
      /* observer errors must not mask the request error */
    }
  };

  async function request<T>(method: string, path: string, body: unknown, options: RequestOptions = {}): Promise<T> {
    const url = buildUrl(path, options.query, options.arrayFormat, config.base);
    const useAuth = config.auth && options.auth !== false;
    const linked = linkSignal(options.signal, options.timeoutMs ?? DEFAULT_TIMEOUT_MS);
    try {
      const send = async (accessToken: string | null) => {
        const headers = buildHeaders(options.headers, accessToken, useAuth);
        let payload: BodyInit | undefined;
        if (body !== undefined && body !== null) {
          if (isBodyInit(body)) payload = body;
          else {
            payload = JSON.stringify(body);
            headers.set('Content-Type', 'application/json');
          }
        }
        try {
          const response = await fetch(url, {
            method,
            headers,
            body: payload,
            signal: linked.signal,
            credentials: 'same-origin',
          });
          return { response, headers };
        } catch (err) {
          if (linked.timedOut()) throw timeoutError(err);
          if (options.signal?.aborted || isAbortError(err)) throw abortError(options.signal?.reason ?? err);
          throw networkError(err);
        }
      };

      const token = useAuth ? getAccessToken() : null;
      let { response, headers } = await send(token);

      if (response.status === 401 && useAuth && token) {
        let refreshed: Awaited<ReturnType<typeof refreshTokens>>;
        try {
          refreshed = await refreshTokens(token);
        } catch (err) {
          if (err instanceof ApiError) report(err, method, path, headers);
          throw err;
        }
        if (refreshed) ({ response, headers } = await send(refreshed.accessToken));
        if (!refreshed || response.status === 401) {
          const error = await errorFromResponse(response);
          endSession();
          report(error, method, path, headers);
          throw error;
        }
      }

      if (!response.ok) {
        const error = await errorFromResponse(response);
        report(error, method, path, headers);
        throw error;
      }
      try {
        return await parseBody<T>(response, options.responseType);
      } catch (err) {
        if (err instanceof ApiError) throw err;
        if (linked.timedOut()) throw timeoutError(err);
        if (options.signal?.aborted || isAbortError(err)) throw abortError(options.signal?.reason ?? err);
        throw networkError(err);
      }
    } finally {
      linked.dispose();
    }
  }

  function upload<T>(path: string, formData: FormData, options: UploadOptions = {}): Promise<T> {
    const method = options.method ?? 'POST';
    const url = buildUrl(path, options.query, 'repeat', config.base);
    const useAuth = config.auth && options.auth !== false;

    const attempt = (accessToken: string | null) =>
      new Promise<{ status: number; text: string; getHeader: (n: string) => string | null; headers: Headers }>(
        (resolve, reject) => {
          if (options.signal?.aborted) {
            reject(abortError(options.signal.reason));
            return;
          }
          const xhr = new XMLHttpRequest();
          const headers = buildHeaders(options.headers, accessToken, useAuth);
          xhr.open(method, url, true);
          headers.forEach((value, key) => {
            if (key.toLowerCase() !== 'content-type') xhr.setRequestHeader(key, value); // browser sets the multipart boundary
          });
          xhr.responseType = 'text';
          if (options.timeoutMs && options.timeoutMs > 0) xhr.timeout = options.timeoutMs;
          const onAbort = () => xhr.abort();
          options.signal?.addEventListener('abort', onAbort, { once: true });
          const done = () => options.signal?.removeEventListener('abort', onAbort);
          if (options.onProgress) {
            xhr.upload.onprogress = (e) => {
              const total = e.lengthComputable && e.total > 0 ? e.total : null;
              options.onProgress?.({ loaded: e.loaded, total, fraction: total ? Math.min(1, e.loaded / total) : null });
            };
          }
          xhr.onload = () => {
            done();
            resolve({ status: xhr.status, text: xhr.responseText ?? '', getHeader: (n) => xhr.getResponseHeader(n), headers });
          };
          xhr.onerror = () => {
            done();
            reject(networkError());
          };
          xhr.ontimeout = () => {
            done();
            reject(timeoutError());
          };
          xhr.onabort = () => {
            done();
            reject(abortError(options.signal?.reason));
          };
          xhr.send(formData);
        },
      );

    const toError = (res: { status: number; text: string; getHeader: (n: string) => string | null }) => {
      let body: unknown = res.text;
      try {
        body = res.text ? JSON.parse(res.text) : null;
      } catch {
        /* keep text */
      }
      return normalizeErrorBody(res.status, body, {
        requestId: res.getHeader('x-request-id'),
        retryAfter: parseRetryAfter(res.getHeader('retry-after')),
      });
    };

    return (async () => {
      const token = useAuth ? getAccessToken() : null;
      let res = await attempt(token);
      if (res.status === 401 && useAuth && token) {
        const refreshed = await refreshTokens(token);
        if (refreshed) res = await attempt(refreshed.accessToken);
        if (!refreshed || res.status === 401) {
          const error = toError(res);
          endSession();
          report(error, method, path, res.headers);
          throw error;
        }
      }
      if (res.status === 0) throw networkError();
      if (res.status < 200 || res.status >= 300) {
        const error = toError(res);
        report(error, method, path, res.headers);
        throw error;
      }
      options.onProgress?.({ loaded: 1, total: 1, fraction: 1 });
      if (res.status === 204 || !res.text.trim()) return undefined as T;
      try {
        return JSON.parse(res.text) as T;
      } catch (err) {
        throw badResponseError(res.status, err);
      }
    })();
  }

  return {
    base: config.base,
    get: (path, options) => request('GET', path, undefined, options),
    post: (path, body, options) => request('POST', path, body, options),
    put: (path, body, options) => request('PUT', path, body, options),
    patch: (path, body, options) => request('PATCH', path, body, options),
    delete: (path, options) => request('DELETE', path, options?.body, options),
    upload,
    url: (path, query, arrayFormat) => buildUrl(path, query, arrayFormat, config.base),
  };
}

/**
 * Authenticated client for `/api/v1`. A 403 `org.not_member` (membership removed while the tab was open)
 * makes AuthProvider reload the session and fall back to an organization the user still belongs to.
 */
export const api: ApiClient = createClient({
  base: API_BASE,
  auth: true,
  onError: (error, request) => {
    if (error.status === 403 && ORG_ACCESS_LOST_CODES.has(error.code)) {
      reportOrgAccessLost(request.headers.get('X-Org-Id'));
    }
  },
});

/**
 * Downloads an authenticated resource (PDF, PNG, CSV…) and saves it with `filename`. Use for endpoints that
 * need the Authorization header; signed `/files/...` URLs can be linked directly instead.
 */
export async function downloadFile(
  path: string,
  filename: string,
  options: Omit<RequestOptions, 'responseType'> = {},
): Promise<void> {
  const blob = await api.get<Blob>(path, { ...options, responseType: 'blob' });
  saveBlob(blob, filename);
}

/** Triggers a browser download for a Blob. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  a.rel = 'noopener';
  a.style.display = 'none';
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30_000);
}

// Share-page client (§6 "publicApi variant") and error helpers, re-exported for convenience.
export {
  clearShareSession,
  clearShareState,
  clearVoterToken,
  getShareState,
  publicApi,
  setShareSession,
  setVoterToken,
  subscribeShareState,
  useShareState,
  type ShareState,
  type ShareVoterInfo,
} from './publicApi';
export { ApiError, getErrorMessage, isAbortError, isApiError } from './errors';
