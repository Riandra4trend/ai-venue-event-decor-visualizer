/**
 * Client for the public share pages (`/s/:token`, no login), see ARCHITECTURE §3 B7.
 *
 *   const share = publicApi(token);
 *   const data = await share.get<ShareOut>('/');                     // GET /api/v1/public/share/{token}
 *   const { voter, voter_token } = await share.post('/voters', { name, role });
 *   setVoterToken(token, voter_token, voter);                         // persisted per share token
 *   await share.put('/votes', { scene_id, preferred: true });        // sends X-Voter-Token automatically
 *   const { voterToken, shareSession, voter } = useShareState(token); // React: re-renders on changes
 *
 * The voter token (identity of a guest voter) and the PIN unlock session are stored per share token in
 * localStorage (`dv.share.<token>`), so a couple reopening the link later keeps their votes and comments.
 * They are sent as `X-Voter-Token` / `X-Share-Session`. When the server rejects them (401/403 with a code
 * mentioning `voter` or `session`/`pin`), the stale value is cleared so the page can ask again. Changes made
 * in another tab (e.g. the voter registered there) are picked up through the `storage` event.
 */
import { useSyncExternalStore } from 'react';
import { LOG_EVENT, logger } from '@/lib/logger';
import { readJSON, STORAGE_KEYS, writeJSON } from '@/lib/storage';
import { createClient, type ApiClient } from './client';
import { API_BASE } from './config';

export interface ShareVoterInfo {
  id?: string;
  name?: string;
  role?: string;
}

export interface ShareState {
  voterToken: string | null;
  shareSession: string | null;
  voter: ShareVoterInfo | null;
}

const EMPTY: ShareState = Object.freeze({ voterToken: null, shareSession: null, voter: null }) as ShareState;

function key(shareToken: string): string {
  return `${STORAGE_KEYS.sharePrefix}${shareToken}`;
}

type Listener = (shareToken: string, state: ShareState) => void;
const listeners = new Set<Listener>();
/** Last state per share token (stable object identity for `useSyncExternalStore`). */
const snapshots = new Map<string, ShareState>();

function notify(shareToken: string, state: ShareState): void {
  snapshots.set(shareToken, state);
  for (const fn of Array.from(listeners)) {
    try {
      fn(shareToken, state);
    } catch (err) {
      logger.error(LOG_EVENT.SHARE_STATE_LISTENER_FAILED, { err });
    }
  }
}

export function subscribeShareState(listener: Listener): () => void {
  listeners.add(listener);
  return () => listeners.delete(listener);
}

function readState(shareToken: string): ShareState {
  if (!shareToken) return EMPTY;
  const raw = readJSON<Partial<ShareState> | null>(key(shareToken), null);
  if (!raw || typeof raw !== 'object') return EMPTY;
  const state: ShareState = {
    voterToken: typeof raw.voterToken === 'string' && raw.voterToken ? raw.voterToken : null,
    shareSession: typeof raw.shareSession === 'string' && raw.shareSession ? raw.shareSession : null,
    voter: raw.voter && typeof raw.voter === 'object' ? raw.voter : null,
  };
  return state.voterToken || state.shareSession || state.voter ? state : EMPTY;
}

/** Current voter token / PIN session / voter of a share link (from this tab's cache or storage). */
export function getShareState(shareToken: string): ShareState {
  if (!shareToken) return EMPTY;
  let state = snapshots.get(shareToken);
  if (!state) {
    state = readState(shareToken);
    snapshots.set(shareToken, state);
  }
  return state;
}

function update(shareToken: string, patch: Partial<ShareState>): ShareState {
  const merged = { ...getShareState(shareToken), ...patch };
  const next: ShareState = merged.voterToken || merged.shareSession || merged.voter ? merged : EMPTY;
  writeJSON(key(shareToken), next === EMPTY ? null : next);
  notify(shareToken, next);
  return next;
}

export function setVoterToken(shareToken: string, voterToken: string, voter?: ShareVoterInfo | null): ShareState {
  return update(shareToken, { voterToken, voter: voter ?? getShareState(shareToken).voter });
}

export function clearVoterToken(shareToken: string): ShareState {
  return update(shareToken, { voterToken: null, voter: null });
}

export function setShareSession(shareToken: string, shareSession: string): ShareState {
  return update(shareToken, { shareSession });
}

export function clearShareSession(shareToken: string): ShareState {
  return update(shareToken, { shareSession: null });
}

export function clearShareState(shareToken: string): void {
  update(shareToken, { voterToken: null, shareSession: null, voter: null });
}

if (typeof window !== 'undefined') {
  window.addEventListener('storage', (event) => {
    if (event.key === null) {
      // storage.clear() in another tab
      for (const token of Array.from(snapshots.keys())) notify(token, readState(token));
      return;
    }
    if (!event.key.startsWith(STORAGE_KEYS.sharePrefix)) return;
    const token = event.key.slice(STORAGE_KEYS.sharePrefix.length);
    if (token) notify(token, readState(token));
  });
}

/** React binding: the share state of `shareToken`, re-rendering when it changes (any tab). */
export function useShareState(shareToken: string): ShareState {
  return useSyncExternalStore(
    (onChange) => subscribeShareState((token) => {
      if (token === shareToken) onChange();
    }),
    () => getShareState(shareToken),
    () => EMPTY,
  );
}

/** Error codes treated as "voter token / PIN session no longer valid" when the code does not say so. */
const VOTER_CODE = /voter/i;
const SESSION_CODE = /session|pin/i;

const clients = new Map<string, ApiClient>();

/** API client bound to a share token: paths are relative to `/api/v1/public/share/{token}`. */
export function publicApi(shareToken: string): ApiClient {
  if (!shareToken || /[\s/?#]/.test(shareToken)) throw new Error('Invalid share token');
  let client = clients.get(shareToken);
  if (!client) {
    client = createClient({
      base: `${API_BASE}/public/share/${encodeURIComponent(shareToken)}`,
      auth: false,
      extraHeaders: () => {
        const state = getShareState(shareToken);
        const headers: Record<string, string> = {};
        if (state.voterToken) headers['X-Voter-Token'] = state.voterToken;
        if (state.shareSession) headers['X-Share-Session'] = state.shareSession;
        return headers;
      },
      onError: (error, request) => {
        if (error.status !== 401 && error.status !== 403) return;
        // Only clear what was actually sent (a newer token stored meanwhile must survive).
        const sentVoter = request.headers.get('X-Voter-Token');
        const sentSession = request.headers.get('X-Share-Session');
        const state = getShareState(shareToken);
        if (VOTER_CODE.test(error.code) && sentVoter && sentVoter === state.voterToken) clearVoterToken(shareToken);
        if (SESSION_CODE.test(error.code) && sentSession && sentSession === state.shareSession) clearShareSession(shareToken);
      },
    });
    if (clients.size >= 20) clients.clear();
    clients.set(shareToken, client);
  }
  return client;
}

/** Test helper: forgets cached clients and snapshots. */
export function __resetShareStateForTests(): void {
  clients.clear();
  snapshots.clear();
  listeners.clear();
}
