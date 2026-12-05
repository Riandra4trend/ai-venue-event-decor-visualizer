/**
 * Session token store (framework-free; used by the API client and AuthProvider).
 *
 * - Tokens live in localStorage (`dv.auth`) so all tabs share one session; changes from other tabs are
 *   picked up via the `storage` event. When storage is unavailable or rejects writes (private mode, quota),
 *   the store keeps working in memory for this tab (`isPersistent()` is then false).
 * - `refreshTokens()` is single-flight: concurrent 401s share one refresh request. Refresh tokens rotate on
 *   every use and the backend revokes every session of the user when a rotated token is presented again
 *   (ARCHITECTURE §2.6, `auth.refresh_reused`), so before refreshing we (1) re-read the shared store
 *   (another tab may already have rotated) and (2) serialize refreshes across tabs with the Web Locks API
 *   when available.
 * - When a session ends, the reason (`user` = explicit logout, `expired` = refresh failed / revoked) is
 *   shared with other tabs so they show the right message.
 * - The current organization (`X-Org-Id`) is kept per tab (sessionStorage) and the last choice is
 *   persisted (localStorage) as the default for new tabs, so switching org in one tab never changes the
 *   data another open tab is showing. `reportOrgAccessLost()` lets the API client tell AuthProvider that
 *   the server no longer accepts this tab's organization (membership removed).
 */
import { API_BASE } from '@/api/config';
import { badResponseError, errorFromResponse, networkError } from '@/api/errors';
import { getLocale } from '@/i18n';
import { LOG_EVENT, logger } from '@/lib/logger';
import { readJSON, readString, STORAGE_KEYS, writeJSON, writeString } from '@/lib/storage';

export interface TokenPair {
  accessToken: string;
  refreshToken: string;
  /** Access-token expiry (epoch ms) when the server reports it. */
  expiresAt: number | null;
}

export type TokenChangeSource = 'local' | 'external';
/** Why a session ended: explicit logout, or the session expired / was revoked. */
export type SessionEndReason = 'user' | 'expired';
type Listener = (tokens: TokenPair | null, source: TokenChangeSource) => void;

function isTokenPair(value: unknown): value is TokenPair {
  const v = value as TokenPair;
  return !!v && typeof v.accessToken === 'string' && v.accessToken.length > 0 && typeof v.refreshToken === 'string' && v.refreshToken.length > 0;
}

function loadTokens(): TokenPair | null {
  const raw = readJSON<unknown>(STORAGE_KEYS.auth, null);
  if (!isTokenPair(raw)) return null;
  return { accessToken: raw.accessToken, refreshToken: raw.refreshToken, expiresAt: typeof raw.expiresAt === 'number' ? raw.expiresAt : null };
}

function samePair(a: TokenPair | null, b: TokenPair | null): boolean {
  return a?.accessToken === b?.accessToken && a?.refreshToken === b?.refreshToken;
}

function readEndReason(): SessionEndReason | null {
  const v = readString(STORAGE_KEYS.sessionEnd);
  return v === 'user' || v === 'expired' ? v : null;
}

let current: TokenPair | null = loadTokens();
/** Whether localStorage holds exactly the tokens this tab last wrote (false → memory-only session). */
let persistent = true;
let endReason: SessionEndReason | null = current ? null : readEndReason();
const listeners = new Set<Listener>();

function emit(source: TokenChangeSource): void {
  for (const fn of Array.from(listeners)) {
    try {
      fn(current, source);
    } catch (err) {
      logger.error(LOG_EVENT.AUTH_TOKEN_LISTENER_FAILED, { err, source });
    }
  }
}

/** The shared view of the session: storage when it is reliable, else this tab's memory. */
function readShared(): TokenPair | null {
  return persistent ? loadTokens() : current;
}

/** Adopts tokens written by another tab (or their removal) and notifies listeners. */
function adoptExternal(next: TokenPair | null): void {
  if (samePair(next, current)) return;
  current = next;
  if (!next) endReason = readEndReason() ?? 'expired';
  emit('external');
}

export function getTokens(): TokenPair | null {
  return current;
}

export function getAccessToken(): string | null {
  return current?.accessToken ?? null;
}

/** Whether the session survives reloads / is shared with other tabs (false when storage is unavailable). */
export function isPersistent(): boolean {
  return persistent;
}

/** Why the last session ended (null while signed in or before any session ended). */
export function getSessionEndReason(): SessionEndReason | null {
  return current ? null : endReason;
}

/** Stores a new session (login, refresh) or removes it (`null`, reason `expired` unless given). */
export function setTokens(tokens: TokenPair | null, reason: SessionEndReason = 'expired'): void {
  if (tokens) {
    endReason = null;
    writeString(STORAGE_KEYS.sessionEnd, null);
  } else {
    endReason = reason;
    // Written before the tokens are removed so other tabs read it when their `storage` event fires.
    writeString(STORAGE_KEYS.sessionEnd, reason);
  }
  current = tokens;
  writeJSON(STORAGE_KEYS.auth, tokens);
  persistent = samePair(loadTokens(), tokens);
  emit('local');
}

/** Ends the session in this tab and all other tabs. */
export function clearTokens(reason: SessionEndReason = 'expired'): void {
  setTokens(null, reason);
}

/** Subscribe to token changes (login, refresh, logout, in this tab or another). Returns unsubscribe. */
export function subscribeTokens(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

if (typeof window !== 'undefined') {
  window.addEventListener('storage', (event) => {
    if (event.key !== null && event.key !== STORAGE_KEYS.auth) return;
    if (!persistent) return; // this tab runs a memory-only session; storage is not authoritative
    adoptExternal(loadTokens());
  });
}

/**
 * Extracts tokens from an auth response. Accepts `{access_token, refresh_token, expires_in?}` at the top
 * level (`AuthOut`) or nested under `tokens`/`token_pair`.
 */
export function tokensFromResponse(body: unknown, now: number = Date.now()): TokenPair | null {
  if (!body || typeof body !== 'object') return null;
  const b = body as Record<string, unknown>;
  const src = [b, b.tokens, b.token_pair, b.tokenPair].find(
    (c): c is Record<string, unknown> => !!c && typeof c === 'object' && typeof (c as Record<string, unknown>).access_token === 'string',
  );
  if (!src) return null;
  const access = src.access_token as string;
  const refresh = typeof src.refresh_token === 'string' ? src.refresh_token : current?.refreshToken;
  if (!access || !refresh) return null;
  let expiresAt: number | null = null;
  if (typeof src.expires_in === 'number' && Number.isFinite(src.expires_in)) expiresAt = now + src.expires_in * 1000;
  else if (typeof src.access_expires_at === 'string') {
    const t = Date.parse(src.access_expires_at);
    expiresAt = Number.isNaN(t) ? null : t;
  }
  return { accessToken: access, refreshToken: refresh, expiresAt };
}

/* ------------------------------------------------------------------------------------------------ */
/* Refresh                                                                                           */
/* ------------------------------------------------------------------------------------------------ */

let refreshInFlight: Promise<TokenPair | null> | null = null;

/** Runs `fn` while holding a cross-tab lock; without a usable Web Locks API it simply runs `fn`. */
async function withCrossTabLock<T>(fn: () => Promise<T>): Promise<T> {
  const locks = typeof navigator !== 'undefined' ? (navigator as Navigator & { locks?: LockManager }).locks : undefined;
  if (!locks?.request) return fn();
  let started = false;
  try {
    return (await locks.request('dv-auth-refresh', { mode: 'exclusive' }, () => {
      started = true;
      return fn();
    })) as T;
  } catch (err) {
    if (started) throw err; // fn's own failure
    return fn(); // the lock manager itself failed (e.g. opaque origin) → proceed without it
  }
}

async function performRefresh(staleAccessToken: string | null): Promise<TokenPair | null> {
  // Re-read the shared store inside the lock: another tab may have refreshed or logged out meanwhile.
  const latest = readShared();
  if (!latest) {
    adoptExternal(null);
    return null;
  }
  if (latest.accessToken !== staleAccessToken) {
    adoptExternal(latest);
    return latest;
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json', 'Accept-Language': getLocale() },
      body: JSON.stringify({ refresh_token: latest.refreshToken }),
      credentials: 'same-origin',
    });
  } catch (err) {
    throw networkError(err); // transient: keep the session, let the caller report the failure
  }

  if (response.ok) {
    let body: unknown = null;
    try {
      body = await response.json();
    } catch {
      throw badResponseError(response.status);
    }
    const tokens = tokensFromResponse(body);
    if (!tokens) throw badResponseError(response.status);
    setTokens(tokens);
    return tokens;
  }

  if (response.status === 400 || response.status === 401 || response.status === 403 || response.status === 422) {
    // Refresh token expired/revoked/reused → the session is over (unless another tab rotated just now).
    const again = readShared();
    if (again && again.refreshToken !== latest.refreshToken) {
      adoptExternal(again);
      return again;
    }
    setTokens(null, 'expired');
    return null;
  }
  throw await errorFromResponse(response); // 5xx / 429: transient, keep the session
}

/**
 * Obtains fresh tokens after `staleAccessToken` was rejected. Resolves to the new pair, or null when the
 * session has ended (tokens are then cleared and listeners notified). Rejects with an ApiError on
 * transient failures (network, 5xx, 429) without ending the session.
 */
export function refreshTokens(staleAccessToken: string | null): Promise<TokenPair | null> {
  // A running refresh yields the newest pair for every caller, whichever token they were rejected with.
  if (refreshInFlight) return refreshInFlight;
  const latest = readShared();
  if (latest && latest.accessToken !== staleAccessToken) {
    adoptExternal(latest); // already rotated (by another tab, or by this tab after the request was sent)
    return Promise.resolve(latest);
  }
  const run = withCrossTabLock(() => performRefresh(staleAccessToken)).finally(() => {
    if (refreshInFlight === run) refreshInFlight = null;
  });
  refreshInFlight = run;
  return run;
}

/* ------------------------------------------------------------------------------------------------ */
/* Organization context                                                                              */
/* ------------------------------------------------------------------------------------------------ */

let currentOrgId: string | null = readString(STORAGE_KEYS.orgId, 'session') ?? readString(STORAGE_KEYS.orgId);
const orgLostListeners = new Set<(orgId: string | null) => void>();

/** Organization sent as `X-Org-Id` by this tab. */
export function getOrgId(): string | null {
  return currentOrgId;
}

export function setOrgId(orgId: string | null): void {
  currentOrgId = orgId;
  writeString(STORAGE_KEYS.orgId, orgId, 'session');
  writeString(STORAGE_KEYS.orgId, orgId);
}

/**
 * Called by the API client when the server rejects this tab's organization (`org.not_member` /
 * `org.no_membership`, e.g. the user was removed from it). AuthProvider then reloads the session and
 * switches to an organization the user still belongs to.
 */
export function reportOrgAccessLost(orgId: string | null = currentOrgId): void {
  for (const fn of Array.from(orgLostListeners)) {
    try {
      fn(orgId);
    } catch (err) {
      logger.error(LOG_EVENT.AUTH_ORG_LISTENER_FAILED, { err });
    }
  }
}

export function subscribeOrgAccessLost(listener: (orgId: string | null) => void): () => void {
  orgLostListeners.add(listener);
  return () => orgLostListeners.delete(listener);
}

/** Test helper: re-reads storage (simulates a fresh page load). */
export function __resetTokenStoreForTests(): void {
  current = loadTokens();
  persistent = true;
  endReason = current ? null : readEndReason();
  currentOrgId = readString(STORAGE_KEYS.orgId, 'session') ?? readString(STORAGE_KEYS.orgId);
  refreshInFlight = null;
  listeners.clear();
  orgLostListeners.clear();
}
