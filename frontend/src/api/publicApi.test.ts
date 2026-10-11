import { act, renderHook } from '@testing-library/react';
import { beforeEach, describe, expect, it } from 'vitest';
import { __resetTokenStoreForTests, setOrgId, setTokens } from '@/lib/auth/tokens';
import { mockFetch } from '@/test/utils';
import {
  __resetShareStateForTests,
  clearShareState,
  getShareState,
  publicApi,
  setShareSession,
  setVoterToken,
  useShareState,
} from './publicApi';

beforeEach(() => {
  __resetShareStateForTests();
  __resetTokenStoreForTests();
});

describe('publicApi', () => {
  it('scopes paths to the share token and sends the voter token / PIN session of that link only', async () => {
    const http = mockFetch([{ method: 'GET', path: /^\/api\/v1\/public\/share\//, body: { ok: true } }]);
    setVoterToken('tok-a', 'voter-a', { id: 'v1', name: 'Ibu Sri', role: 'parent' });
    setShareSession('tok-a', 'session-a');
    await publicApi('tok-a').get('/');
    await publicApi('tok-a').get('/votes/summary');
    await publicApi('tok-b').get('/');
    expect(http.calls.map((c) => c.url.pathname)).toEqual([
      '/api/v1/public/share/tok-a',
      '/api/v1/public/share/tok-a/votes/summary',
      '/api/v1/public/share/tok-b',
    ]);
    expect(http.calls[0]!.headers.get('X-Voter-Token')).toBe('voter-a');
    expect(http.calls[0]!.headers.get('X-Share-Session')).toBe('session-a');
    expect(http.calls[2]!.headers.get('X-Voter-Token')).toBeNull();
    expect(http.calls[2]!.headers.get('X-Share-Session')).toBeNull();
  });

  it('never sends the vendor session', async () => {
    setTokens({ accessToken: 'vendor-access', refreshToken: 'vendor-refresh', expiresAt: null });
    setOrgId('org-1');
    const http = mockFetch([{ path: '/api/v1/public/share/tok', body: {} }]);
    await publicApi('tok').get('/');
    expect(http.calls[0]!.headers.get('Authorization')).toBeNull();
    expect(http.calls[0]!.headers.get('X-Org-Id')).toBeNull();
    expect(http.calls[0]!.headers.get('Accept-Language')).toBe('id');
  });

  it('persists per share token across page loads', () => {
    setVoterToken('tok-a', 'voter-a', { name: 'Dimas' });
    expect(JSON.parse(localStorage.getItem('dv.share.tok-a')!)).toEqual({ voterToken: 'voter-a', shareSession: null, voter: { name: 'Dimas' } });
    __resetShareStateForTests(); // fresh page
    expect(getShareState('tok-a')).toEqual({ voterToken: 'voter-a', shareSession: null, voter: { name: 'Dimas' } });
    expect(getShareState('tok-b').voterToken).toBeNull();
    clearShareState('tok-a');
    expect(localStorage.getItem('dv.share.tok-a')).toBeNull();
    expect(getShareState('tok-a')).toEqual({ voterToken: null, shareSession: null, voter: null });
  });

  it('clears a rejected voter token or PIN session (only what was sent)', async () => {
    setVoterToken('tok', 'voter-old');
    setShareSession('tok', 'session-old');
    mockFetch([
      { method: 'PUT', path: '/api/v1/public/share/tok/votes', status: 401, body: { error: { code: 'share.voter_invalid', message: 'x', details: null } } },
      { method: 'GET', path: '/api/v1/public/share/tok', status: 403, body: { error: { code: 'share.pin_required', message: 'PIN', details: null } } },
    ]);
    await expect(publicApi('tok').put('/votes', { scene_id: 's1', preferred: true })).rejects.toMatchObject({ status: 401 });
    expect(getShareState('tok')).toMatchObject({ voterToken: null, shareSession: 'session-old' });
    await expect(publicApi('tok').get('/')).rejects.toMatchObject({ status: 403 });
    expect(getShareState('tok').shareSession).toBeNull();
  });

  it('keeps tokens on unrelated errors', async () => {
    setVoterToken('tok', 'voter-1');
    mockFetch([{ path: '/api/v1/public/share/tok', status: 403, body: { error: { code: 'share.expired', message: 'x', details: null } } }]);
    await expect(publicApi('tok').get('/')).rejects.toMatchObject({ code: 'share.expired' });
    expect(getShareState('tok').voterToken).toBe('voter-1');
  });

  it('rejects malformed share tokens', () => {
    expect(() => publicApi('')).toThrow();
    expect(() => publicApi('a/b')).toThrow();
    expect(() => publicApi('a b')).toThrow();
  });
});

describe('useShareState', () => {
  it('re-renders on changes in this tab and in other tabs', () => {
    const { result } = renderHook(() => useShareState('tok'));
    expect(result.current.voterToken).toBeNull();
    const first = result.current;
    expect(renderHook(() => useShareState('tok')).result.current).toBe(first); // stable snapshot

    act(() => {
      setVoterToken('tok', 'voter-1', { name: 'Ayu' });
    });
    expect(result.current).toMatchObject({ voterToken: 'voter-1', voter: { name: 'Ayu' } });

    act(() => {
      localStorage.setItem('dv.share.tok', JSON.stringify({ voterToken: 'voter-2', shareSession: 'pin-ok', voter: null }));
      window.dispatchEvent(new StorageEvent('storage', { key: 'dv.share.tok' }));
    });
    expect(result.current).toMatchObject({ voterToken: 'voter-2', shareSession: 'pin-ok' });

    act(() => {
      setVoterToken('other', 'x');
    });
    expect(result.current.voterToken).toBe('voter-2');
  });
});
