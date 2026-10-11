/**
 * Safe Web Storage helpers.
 *
 * localStorage can throw (Safari private mode, storage quota, disabled cookies, sandboxed iframes) or be
 * missing entirely (SSR/tests). Every helper here swallows those failures so callers never crash because
 * persistence is unavailable; the app keeps working with in-memory state.
 *
 * All keys used by the app are prefixed with `dv.` to avoid collisions with other apps on the same origin.
 */

type StorageKind = 'local' | 'session';

function getStore(kind: StorageKind): Storage | null {
  try {
    if (typeof window === 'undefined') return null;
    const store = kind === 'local' ? window.localStorage : window.sessionStorage;
    return store ?? null;
  } catch {
    return null;
  }
}

export function readString(key: string, kind: StorageKind = 'local'): string | null {
  try {
    return getStore(kind)?.getItem(key) ?? null;
  } catch {
    return null;
  }
}

export function writeString(key: string, value: string | null, kind: StorageKind = 'local'): void {
  try {
    const store = getStore(kind);
    if (!store) return;
    if (value === null) store.removeItem(key);
    else store.setItem(key, value);
  } catch {
    /* quota exceeded / private mode — persistence is best effort */
  }
}

/** Reads and parses JSON; returns `fallback` when missing or corrupt (corrupt values are removed). */
export function readJSON<T>(key: string, fallback: T, kind: StorageKind = 'local'): T {
  const raw = readString(key, kind);
  if (raw === null) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    writeString(key, null, kind);
    return fallback;
  }
}

export function writeJSON(key: string, value: unknown, kind: StorageKind = 'local'): void {
  if (value === undefined || value === null) {
    writeString(key, null, kind);
    return;
  }
  try {
    writeString(key, JSON.stringify(value), kind);
  } catch {
    /* unserializable value — ignore */
  }
}

export function removeKey(key: string, kind: StorageKind = 'local'): void {
  writeString(key, null, kind);
}

/** Storage keys used across the app shell (features should use their own `dv.<feature>.*` keys). */
export const STORAGE_KEYS = {
  auth: 'dv.auth',
  /** Why the last session ended (`user` | `expired`), shared with other tabs. */
  sessionEnd: 'dv.sessionEnd',
  orgId: 'dv.orgId',
  me: 'dv.me',
  locale: 'dv.locale',
  sharePrefix: 'dv.share.',
  chunkReload: 'dv.chunkReloadAt',
} as const;
