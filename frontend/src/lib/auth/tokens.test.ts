import { beforeEach, describe, expect, it, vi } from 'vitest';
import { jsonResponse, mockFetch } from '@/test/utils';
import {
  __resetTokenStoreForTests,
  clearTokens,
  getAccessToken,
  getOrgId,
  getSessionEndReason,
  getTokens,
  isPersistent,
  refreshTokens,
  setOrgId,
  setTokens,
  subscribeTokens,
  tokensFromResponse,
  type TokenPair,
} from './tokens';

const T1: TokenPair = { accessToken: 'access-1', refreshToken: 'refresh-1', expiresAt: null };
const T2: TokenPair = { accessToken: 'access-2', refreshToken: 'refresh-2', expiresAt: null };

beforeEach(() => {
  __resetTokenStoreForTests();
});

describe('tokensFromResponse', () => {
  it('reads AuthOut (expires_in wins over access_expires_at)', () => {
    const now = Date.parse('2026-10-05T00:00:00Z');
    expect(tokensFromResponse({ access_token: 'a', refresh_token: 'r', expires_in: 60, access_expires_at: '2030-01-01T00:00:00Z' }, now)).toEqual({
      accessToken: 'a',
      refreshToken: 'r',
      expiresAt: now + 60_000,
    });
    expect(tokensFromResponse({ tokens: { access_token: 'a', refresh_token: 'r', access_expires_at: '2026-10-05T12:00:00Z' } })).toEqual({
      accessToken: 'a',
      refreshToken: 'r',
      expiresAt: Date.parse('2026-10-05T12:00:00Z'),
    });
  });

  it('rejects incomplete bodies', () => {
    expect(tokensFromResponse(null)).toBeNull();
    expect(tokensFromResponse({ refresh_token: 'r' })).toBeNull();
    expect(tokensFromResponse({ access_token: '', refresh_token: 'r' })).toBeNull();
    expect(tokensFromResponse({ access_token: 'a' })).toBeNull(); // no refresh token known
  });
});

describe('token store', () => {
  it('persists, notifies and survives a reload', () => {
    const listener = vi.fn();
    subscribeTokens(listener);
    setTokens(T1);
    expect(listener).toHaveBeenLastCalledWith(T1, 'local');
    expect(isPersistent()).toBe(true);
    __resetTokenStoreForTests();
    expect(getTokens()).toEqual(T1);
    expect(getSessionEndReason()).toBeNull();
  });

  it('records why the session ended', () => {
    setTokens(T1);
    clearTokens('user');
    expect(getTokens()).toBeNull();
    expect(getSessionEndReason()).toBe('user');
    setTokens(T2);
    expect(getSessionEndReason()).toBeNull();
    clearTokens();
    expect(getSessionEndReason()).toBe('expired');
  });

  it('follows logins and logouts of other tabs', () => {
    setTokens(T1);
    const listener = vi.fn();
    subscribeTokens(listener);

    localStorage.setItem('dv.auth', JSON.stringify(T2));
    window.dispatchEvent(new StorageEvent('storage', { key: 'dv.auth' }));
    expect(listener).toHaveBeenLastCalledWith(T2, 'external');
    expect(getAccessToken()).toBe('access-2');

    window.dispatchEvent(new StorageEvent('storage', { key: 'dv.orgId' })); // unrelated key
    expect(listener).toHaveBeenCalledTimes(1);

    localStorage.setItem('dv.sessionEnd', 'user');
    localStorage.removeItem('dv.auth');
    window.dispatchEvent(new StorageEvent('storage', { key: 'dv.auth' }));
    expect(listener).toHaveBeenLastCalledWith(null, 'external');
    expect(getSessionEndReason()).toBe('user');
  });

  it('keeps a memory-only session when storage rejects writes (no false logout on refresh)', async () => {
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new DOMException('quota exceeded', 'QuotaExceededError');
    });
    setTokens(T1);
    expect(isPersistent()).toBe(false);
    expect(getAccessToken()).toBe('access-1');

    const http = mockFetch([{ method: 'POST', path: '/api/v1/auth/refresh', handler: () => jsonResponse({ access_token: 'access-2', refresh_token: 'refresh-2' }) }]);
    await expect(refreshTokens('access-1')).resolves.toMatchObject({ accessToken: 'access-2' });
    expect(http.calls[0]!.json).toEqual({ refresh_token: 'refresh-1' });
    expect(getAccessToken()).toBe('access-2');
  });
});

describe('refreshTokens', () => {
  it('is single-flight and joins a running refresh whatever token was rejected', async () => {
    setTokens(T1);
    let calls = 0;
    mockFetch([
      {
        method: 'POST',
        path: '/api/v1/auth/refresh',
        handler: async () => {
          calls += 1;
          await new Promise((r) => setTimeout(r, 10));
          return jsonResponse({ access_token: 'access-2', refresh_token: 'refresh-2' });
        },
      },
    ]);
    const [a, b, c] = await Promise.all([refreshTokens('access-1'), refreshTokens('access-1'), refreshTokens('access-0')]);
    expect(calls).toBe(1);
    expect(a).toEqual(b);
    expect(c).toEqual(a);
    // A later 401 from a request sent with the old token adopts the stored pair without refreshing.
    await expect(refreshTokens('access-1')).resolves.toMatchObject({ accessToken: 'access-2' });
    expect(calls).toBe(1);
  });

  it('resolves null without a request when another tab already logged out', async () => {
    setTokens(T1);
    localStorage.removeItem('dv.auth');
    const http = mockFetch([]);
    await expect(refreshTokens('access-1')).resolves.toBeNull();
    expect(http.calls).toHaveLength(0);
    expect(getTokens()).toBeNull();
  });

  it('adopts a pair rotated by another tab when its own refresh is rejected', async () => {
    setTokens(T1);
    mockFetch([
      {
        method: 'POST',
        path: '/api/v1/auth/refresh',
        handler: () => {
          localStorage.setItem('dv.auth', JSON.stringify(T2)); // the other tab won the race
          return jsonResponse({ error: { code: 'auth.refresh_reused', message: 'x', details: null } }, { status: 401 });
        },
      },
    ]);
    await expect(refreshTokens('access-1')).resolves.toEqual(T2);
    expect(getTokens()).toEqual(T2);
  });

  it('falls back to running without Web Locks when the lock manager fails', async () => {
    setTokens(T1);
    const request = vi.fn(async () => {
      throw new DOMException('denied', 'SecurityError');
    });
    vi.stubGlobal('navigator', { ...navigator, locks: { request } });
    mockFetch([{ method: 'POST', path: '/api/v1/auth/refresh', body: { access_token: 'access-2', refresh_token: 'refresh-2' } }]);
    await expect(refreshTokens('access-1')).resolves.toMatchObject({ accessToken: 'access-2' });
    expect(request).toHaveBeenCalledTimes(1);
  });

  it('serializes through Web Locks when available', async () => {
    setTokens(T1);
    const request = vi.fn(async (_name: string, _opts: unknown, fn: () => Promise<unknown>) => fn());
    vi.stubGlobal('navigator', { ...navigator, locks: { request } });
    mockFetch([{ method: 'POST', path: '/api/v1/auth/refresh', body: { access_token: 'access-2', refresh_token: 'refresh-2' } }]);
    await refreshTokens('access-1');
    expect(request).toHaveBeenCalledWith('dv-auth-refresh', { mode: 'exclusive' }, expect.any(Function));
  });
});

describe('organization per tab', () => {
  it('stores the choice per tab and as the default for new tabs', () => {
    setOrgId('org-2');
    expect(sessionStorage.getItem('dv.orgId')).toBe('org-2');
    expect(localStorage.getItem('dv.orgId')).toBe('org-2');
    sessionStorage.setItem('dv.orgId', 'org-tab');
    __resetTokenStoreForTests();
    expect(getOrgId()).toBe('org-tab');
    setOrgId(null);
    __resetTokenStoreForTests();
    expect(getOrgId()).toBeNull();
  });
});
