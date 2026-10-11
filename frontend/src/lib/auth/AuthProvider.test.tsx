import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { act, renderHook, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it } from 'vitest';
import { api } from '@/api/client';
import { useToastStore } from '@/components/ui/Toast';
import { getDefaultTimeZone } from '@/lib/format';
import { createTestQueryClient, jsonResponse, mockFetch, type MockRequest } from '@/test/utils';
import { AuthProvider } from './AuthProvider';
import { useAuth, useCan } from './hooks';
import { __resetTokenStoreForTests, getOrgId, getSessionEndReason, getTokens, setOrgId, setTokens } from './tokens';

const user = { id: 'u1', email: 'rina@melati.test', full_name: 'Rina Kartika', locale: 'id', is_active: true, is_superadmin: false, must_change_password: false, created_at: '2026-10-01T00:00:00Z' };
const brief = (id: string, name: string) => ({ id, name, slug: id, kind: 'decorator' });
const membership = (orgId: string, role: string, name: string) => ({ id: `m-${orgId}`, org_id: orgId, user_id: 'u1', role, created_at: '2026-10-01T00:00:00Z', org: brief(orgId, name) });
const fullOrg = (id: string, name: string, timezone: string) => ({ ...brief(id, name), default_locale: 'id', timezone, currency: 'IDR', tax_rate_bp: 1100, is_pkp: true, brand_colors: [], settings: {} });

function me(memberships: ReturnType<typeof membership>[], currentId?: string, timezone = 'Asia/Jakarta') {
  const current = memberships.find((m) => m.org_id === currentId) ?? memberships[0];
  return {
    user,
    memberships,
    current_org: current ? fullOrg(current.org_id, current.org.name, timezone) : null,
    role: current?.role ?? null,
    permissions: [],
  };
}

function setup(client: QueryClient = createTestQueryClient()) {
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>
      <AuthProvider>{children}</AuthProvider>
    </QueryClientProvider>
  );
  return renderHook(() => ({ auth: useAuth(), canWrite: useCan('venue.write') }), { wrapper });
}

beforeEach(() => {
  __resetTokenStoreForTests();
  useToastStore.getState().clear();
});

describe('AuthProvider', () => {
  it('is signed out without tokens', () => {
    mockFetch([]);
    const { result } = setup();
    expect(result.current.auth.status).toBe('unauthenticated');
    expect(result.current.auth.can('venue.read')).toBe(false);
  });

  it('boots from /auth/me with the stored organization and its timezone', async () => {
    setTokens({ accessToken: 'a1', refreshToken: 'r1', expiresAt: null });
    setOrgId('o2');
    const http = mockFetch([
      {
        method: 'GET',
        path: '/api/v1/auth/me',
        handler: (req: MockRequest) => jsonResponse(me([membership('o1', 'owner', 'Melati'), membership('o2', 'crew', 'Mawar')], req.headers.get('X-Org-Id') ?? undefined, 'Asia/Makassar')),
      },
    ]);
    const { result } = setup();
    expect(result.current.auth.status).toBe('loading');
    await waitFor(() => expect(result.current.auth.status).toBe('authenticated'));
    expect(http.calls[0]!.headers.get('X-Org-Id')).toBe('o2');
    expect(result.current.auth).toMatchObject({ orgId: 'o2', role: 'crew', org: { name: 'Mawar', timezone: 'Asia/Makassar' } });
    expect(result.current.canWrite).toBe(false);
    expect(getDefaultTimeZone()).toBe('Asia/Makassar');
  });

  it('logs out with reason "expired" when /auth/me is unauthorized', async () => {
    setTokens({ accessToken: 'a1', refreshToken: 'r1', expiresAt: null });
    mockFetch([
      { method: 'GET', path: '/api/v1/auth/me', status: 401, body: { error: { code: 'auth.session_revoked', message: 'x', details: null } } },
      { method: 'POST', path: '/api/v1/auth/refresh', status: 401, body: { error: { code: 'auth.refresh_reused', message: 'x', details: null } } },
    ]);
    const { result } = setup();
    await waitFor(() => expect(result.current.auth.status).toBe('unauthenticated'));
    expect(result.current.auth.logoutReason).toBe('expired');
    expect(getTokens()).toBeNull();
  });

  it('opens offline from the cached profile, or reports a retryable error without one', async () => {
    setTokens({ accessToken: 'a1', refreshToken: 'r1', expiresAt: null });
    let online = false;
    mockFetch([
      {
        method: 'GET',
        path: '/api/v1/auth/me',
        handler: () => (online ? jsonResponse(me([membership('o1', 'owner', 'Melati')])) : Promise.reject(new TypeError('Failed to fetch'))),
      },
    ]);
    const first = setup();
    await waitFor(() => expect(first.result.current.auth.status).toBe('error'));
    expect(first.result.current.auth.bootError?.code).toBe('network_error');
    online = true;
    act(() => first.result.current.auth.retry());
    await waitFor(() => expect(first.result.current.auth.status).toBe('authenticated'));
    first.unmount();

    online = false; // cached profile now exists
    const second = setup();
    await waitFor(() => expect(second.result.current.auth.status).toBe('authenticated'));
    expect(second.result.current.auth.user?.email).toBe('rina@melati.test');
  });

  it('logs in, stores tokens and loads the full current organization in the background', async () => {
    mockFetch([
      {
        method: 'POST',
        path: '/api/v1/auth/login',
        body: { access_token: 'a1', refresh_token: 'r1', token_type: 'bearer', expires_in: 3600, user, memberships: [membership('o1', 'designer', 'Melati')] },
      },
      { method: 'GET', path: '/api/v1/auth/me', body: me([membership('o1', 'designer', 'Melati')], 'o1', 'Asia/Jayapura') },
    ]);
    const { result } = setup();
    await act(async () => {
      await result.current.auth.login(' rina@melati.test ', 'secret123');
    });
    expect(result.current.auth).toMatchObject({ status: 'authenticated', orgId: 'o1', role: 'designer' });
    expect(getTokens()).toMatchObject({ accessToken: 'a1', refreshToken: 'r1' });
    expect(getOrgId()).toBe('o1');
    expect(result.current.canWrite).toBe(true);
    await waitFor(() => expect(result.current.auth.org?.timezone).toBe('Asia/Jayapura'));
  });

  it('falls back to another organization when the current one rejects the user', async () => {
    setTokens({ accessToken: 'a1', refreshToken: 'r1', expiresAt: null });
    setOrgId('o2');
    let removed = false;
    mockFetch([
      {
        method: 'GET',
        path: '/api/v1/auth/me',
        handler: (req: MockRequest) =>
          jsonResponse(
            me(removed ? [membership('o1', 'owner', 'Melati')] : [membership('o1', 'owner', 'Melati'), membership('o2', 'sales', 'Mawar')], req.headers.get('X-Org-Id') ?? undefined),
          ),
      },
      { method: 'GET', path: '/api/v1/venues', status: 403, body: { error: { code: 'org.not_member', message: 'x', details: null } } },
    ]);
    const client = createTestQueryClient();
    client.setQueryData(['venues'], { stale: 'org-2 data' });
    const { result } = setup(client);
    await waitFor(() => expect(result.current.auth.orgId).toBe('o2'));
    removed = true;
    await expect(api.get('/venues')).rejects.toMatchObject({ code: 'org.not_member' });
    await waitFor(() => expect(result.current.auth.orgId).toBe('o1'));
    expect(getOrgId()).toBe('o1');
    expect(client.getQueryData(['venues'])).toBeUndefined();
    expect(useToastStore.getState().toasts.map((t) => t.tone)).toContain('warning');
  });

  it('logs out explicitly (reason "user") and revokes the refresh token', async () => {
    setTokens({ accessToken: 'a1', refreshToken: 'r1', expiresAt: null });
    const http = mockFetch([
      { method: 'GET', path: '/api/v1/auth/me', body: me([membership('o1', 'owner', 'Melati')]) },
      { method: 'POST', path: '/api/v1/auth/logout', body: { ok: true } },
    ]);
    const { result } = setup();
    await waitFor(() => expect(result.current.auth.status).toBe('authenticated'));
    await act(async () => {
      await result.current.auth.logout();
    });
    expect(result.current.auth).toMatchObject({ status: 'unauthenticated', logoutReason: 'user' });
    expect(getSessionEndReason()).toBe('user');
    expect(localStorage.getItem('dv.me')).toBeNull();
    const logoutCall = http.calls.find((c) => c.url.pathname === '/api/v1/auth/logout');
    expect(logoutCall?.json).toEqual({ refresh_token: 'r1' });
  });

  it('follows a logout in another tab with that tab\'s reason', async () => {
    setTokens({ accessToken: 'a1', refreshToken: 'r1', expiresAt: null });
    mockFetch([{ method: 'GET', path: '/api/v1/auth/me', body: me([membership('o1', 'owner', 'Melati')]) }]);
    const { result } = setup();
    await waitFor(() => expect(result.current.auth.status).toBe('authenticated'));
    act(() => {
      localStorage.setItem('dv.sessionEnd', 'user');
      localStorage.removeItem('dv.auth');
      window.dispatchEvent(new StorageEvent('storage', { key: 'dv.auth' }));
    });
    expect(result.current.auth).toMatchObject({ status: 'unauthenticated', logoutReason: 'user' });
  });

  it('switches organization and clears cached data of the previous one', async () => {
    setTokens({ accessToken: 'a1', refreshToken: 'r1', expiresAt: null });
    mockFetch([
      {
        method: 'GET',
        path: '/api/v1/auth/me',
        handler: (req: MockRequest) => jsonResponse(me([membership('o1', 'owner', 'Melati'), membership('o2', 'crew', 'Mawar')], req.headers.get('X-Org-Id') ?? undefined)),
      },
    ]);
    const client = createTestQueryClient();
    const { result } = setup(client);
    await waitFor(() => expect(result.current.auth.orgId).toBe('o1'));
    client.setQueryData(['venues'], ['o1 venue']);
    await act(async () => {
      await result.current.auth.switchOrg('o2');
    });
    expect(result.current.auth).toMatchObject({ orgId: 'o2', role: 'crew' });
    expect(getOrgId()).toBe('o2');
    expect(client.getQueryData(['venues'])).toBeUndefined();
    await act(async () => {
      await result.current.auth.switchOrg('not-a-member');
    });
    expect(result.current.auth.orgId).toBe('o2');
  });
});
