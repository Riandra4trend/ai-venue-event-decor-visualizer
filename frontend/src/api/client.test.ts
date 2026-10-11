import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import {
  __resetTokenStoreForTests,
  getSessionEndReason,
  getTokens,
  setOrgId,
  setTokens,
  subscribeOrgAccessLost,
  type TokenPair,
} from '@/lib/auth/tokens';
import { jsonResponse, mockFetch, type MockRequest } from '@/test/utils';
import { api, buildQuery, buildUrl, buildWsUrl, createClient, resolvePath } from './client';
import { ApiError, isAbortError } from './errors';

const T1: TokenPair = { accessToken: 'access-1', refreshToken: 'refresh-1', expiresAt: null };
const T2: TokenPair = { accessToken: 'access-2', refreshToken: 'refresh-2', expiresAt: null };

const authOut = (n: number) => ({
  access_token: `access-${n}`,
  refresh_token: `refresh-${n}`,
  token_type: 'bearer',
  expires_in: 43200,
  access_expires_at: '2026-10-05T12:00:00Z',
  refresh_expires_at: '2026-11-04T00:00:00Z',
  user: { id: 'user-1', email: 'rina@melati.test', full_name: 'Rina' },
  memberships: [],
});

const unauthorized = () => jsonResponse({ error: { code: 'auth.token_expired', message: 'Sesi berakhir', details: null } }, { status: 401 });
const delay = (ms: number) => new Promise((r) => setTimeout(r, ms));

beforeEach(() => {
  __resetTokenStoreForTests();
});

describe('URL building', () => {
  it('serializes queries FastAPI style', () => {
    const d = new Date('2026-10-05T00:00:00Z');
    expect(buildQuery({ q: 'ballroom', ids: ['a', 'b'], none: [], skip: null, undef: undefined, n: 0, flag: false, d })).toBe(
      'q=ballroom&ids=a&ids=b&n=0&flag=false&d=2026-10-05T00%3A00%3A00.000Z',
    );
    expect(buildQuery({ ids: ['a', null, 'b'] }, 'comma')).toBe('ids=a%2Cb');
    expect(buildQuery({ bad: new Date('nope') })).toBe('');
    expect(buildQuery(undefined)).toBe('');
  });

  it('resolves paths against /api/v1 and keeps root paths', () => {
    expect(resolvePath('/venues')).toBe('/api/v1/venues');
    expect(resolvePath('venues')).toBe('/api/v1/venues');
    expect(resolvePath('/')).toBe('/api/v1');
    expect(resolvePath('/files/a/b.png?exp=1&sig=x')).toBe('/files/a/b.png?exp=1&sig=x');
    expect(resolvePath('/api/health')).toBe('/api/health');
    expect(resolvePath('https://cdn.example/x.glb')).toBe('https://cdn.example/x.glb');
    expect(buildUrl('/venues?scope=mine', { q: 'x y' })).toBe('/api/v1/venues?scope=mine&q=x+y');
  });

  it('builds websocket URLs on the page origin', () => {
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    expect(buildWsUrl('/ws/scenes/s1', { access_token: 't', org_id: 'o' })).toBe(
      `${proto}//${window.location.host}/api/v1/ws/scenes/s1?access_token=t&org_id=o`,
    );
  });
});

describe('requests', () => {
  it('sends Accept-Language, Authorization and X-Org-Id', async () => {
    setTokens(T1);
    setOrgId('org-1');
    const http = mockFetch([{ method: 'GET', path: '/api/v1/venues', body: { items: [], total: 0, limit: 50, offset: 0 } }]);
    await expect(api.get('/venues', { query: { q: 'melati', limit: 50 } })).resolves.toEqual({ items: [], total: 0, limit: 50, offset: 0 });
    const req = http.calls[0]!;
    expect(req.url.search).toBe('?q=melati&limit=50');
    expect(req.headers.get('Authorization')).toBe('Bearer access-1');
    expect(req.headers.get('X-Org-Id')).toBe('org-1');
    expect(req.headers.get('Accept-Language')).toBe('id');
    expect(req.headers.get('Accept')).toBe('application/json');

    await i18n.changeLanguage('en');
    try {
      await api.get('/venues');
      expect(http.calls[1]!.headers.get('Accept-Language')).toBe('en');
    } finally {
      await i18n.changeLanguage('id');
    }
  });

  it('serializes JSON bodies, passes FormData through and maps 204 to undefined', async () => {
    const http = mockFetch([
      { method: 'POST', path: '/api/v1/venues', status: 201, body: { id: 'v1' } },
      { method: 'DELETE', path: '/api/v1/venues/v1', status: 204 },
      { method: 'PATCH', path: '/api/v1/venues/v1', body: { id: 'v1', name: 'B' } },
    ]);
    await expect(api.post('/venues', { name: 'Ballroom', capacity: 500 })).resolves.toEqual({ id: 'v1' });
    expect(http.calls[0]!.headers.get('Content-Type')).toBe('application/json');
    expect(http.calls[0]!.json).toEqual({ name: 'Ballroom', capacity: 500 });
    await expect(api.delete('/venues/v1')).resolves.toBeUndefined();
    await api.patch('/venues/v1', { name: 'B' }, { headers: { 'If-Match': '3' } });
    expect(http.calls[2]!.headers.get('If-Match')).toBe('3');
  });

  it('turns error envelopes into ApiError', async () => {
    mockFetch([
      {
        path: '/api/v1/scenes/s1',
        status: 409,
        body: { error: { code: 'scene.revision_conflict', message: 'Opsi ini sudah diubah', details: { revision: 7 } } },
        headers: { 'x-request-id': 'req-9' },
      },
    ]);
    const err = await api.get('/scenes/s1').catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ status: 409, code: 'scene.revision_conflict', message: 'Opsi ini sudah diubah', details: { revision: 7 }, requestId: 'req-9' });
  });

  it('reports network failures, timeouts and invalid JSON', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => Promise.reject(new TypeError('Failed to fetch'))));
    await expect(api.get('/venues')).rejects.toMatchObject({ status: 0, code: 'network_error' });

    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_input: unknown, init: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init.signal?.addEventListener('abort', () => reject(init.signal?.reason ?? new DOMException('aborted', 'AbortError')));
          }),
      ),
    );
    await expect(api.get('/venues', { timeoutMs: 20 })).rejects.toMatchObject({ status: 0, code: 'timeout' });

    vi.stubGlobal('fetch', vi.fn(async () => new Response('<html>oops</html>', { status: 200 })));
    await expect(api.get('/venues')).rejects.toMatchObject({ code: 'bad_response' });
  });

  it('rethrows cancellations as AbortError (not ApiError)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        (_input: unknown, init: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init.signal?.addEventListener('abort', () => reject(new DOMException('aborted', 'AbortError')));
          }),
      ),
    );
    const controller = new AbortController();
    const pending = api.get('/venues', { signal: controller.signal });
    controller.abort();
    const err = await pending.catch((e: unknown) => e);
    expect(isAbortError(err)).toBe(true);
    expect(err).not.toBeInstanceOf(ApiError);
  });

  it('sends no credentials with auth: false and never refreshes', async () => {
    setTokens(T1);
    setOrgId('org-1');
    const http = mockFetch([{ method: 'POST', path: '/api/v1/auth/login', handler: () => unauthorized() }]);
    await expect(api.post('/auth/login', { email: 'a@b.c', password: 'x' }, { auth: false })).rejects.toMatchObject({ status: 401 });
    expect(http.calls).toHaveLength(1);
    expect(http.calls[0]!.headers.get('Authorization')).toBeNull();
    expect(http.calls[0]!.headers.get('X-Org-Id')).toBeNull();
    expect(getTokens()).toEqual(T1);
  });

  it('returns raw text/blob/response when asked', async () => {
    mockFetch([{ path: '/api/v1/x', handler: () => new Response('hello', { status: 200 }) }]);
    await expect(api.get<string>('/x', { responseType: 'text' })).resolves.toBe('hello');
  });
});

describe('401 → refresh', () => {
  function protectedRoute(validToken: string) {
    return {
      method: 'GET',
      path: /^\/api\/v1\/items\//,
      handler: (req: MockRequest) =>
        req.headers.get('Authorization') === `Bearer ${validToken}` ? jsonResponse({ path: req.url.pathname }) : unauthorized(),
    };
  }

  it('refreshes once for concurrent 401s and retries every request with the new token', async () => {
    setTokens(T1);
    let refreshCalls = 0;
    const http = mockFetch([
      {
        method: 'POST',
        path: '/api/v1/auth/refresh',
        handler: async (req) => {
          refreshCalls += 1;
          expect(req.json).toEqual({ refresh_token: 'refresh-1' });
          await delay(15);
          return jsonResponse(authOut(2));
        },
      },
      protectedRoute('access-2'),
    ]);
    const results = await Promise.all([api.get('/items/1'), api.get('/items/2'), api.get('/items/3')]);
    expect(results).toEqual([{ path: '/api/v1/items/1' }, { path: '/api/v1/items/2' }, { path: '/api/v1/items/3' }]);
    expect(refreshCalls).toBe(1);
    expect(getTokens()).toMatchObject({ accessToken: 'access-2', refreshToken: 'refresh-2' });
    expect(JSON.parse(localStorage.getItem('dv.auth')!)).toMatchObject({ accessToken: 'access-2' });
    expect(http.calls.filter((c) => c.url.pathname.startsWith('/api/v1/items/'))).toHaveLength(6);
  });

  it('ends the session (reason "expired") when the refresh token is rejected', async () => {
    setTokens(T1);
    mockFetch([
      {
        method: 'POST',
        path: '/api/v1/auth/refresh',
        status: 401,
        body: { error: { code: 'auth.refresh_reused', message: 'Sesi dicabut', details: null } },
      },
      protectedRoute('never'),
    ]);
    const err = await api.get('/items/1').catch((e: unknown) => e);
    expect(err).toMatchObject({ status: 401, code: 'auth.token_expired' });
    expect(getTokens()).toBeNull();
    expect(localStorage.getItem('dv.auth')).toBeNull();
    expect(getSessionEndReason()).toBe('expired');
  });

  it('keeps the session when the refresh fails transiently', async () => {
    setTokens(T1);
    mockFetch([
      { method: 'POST', path: '/api/v1/auth/refresh', status: 503, body: { error: { code: 'unavailable', message: 'x', details: null } } },
      protectedRoute('never'),
    ]);
    await expect(api.get('/items/1')).rejects.toMatchObject({ status: 503 });
    expect(getTokens()).toEqual(T1);
  });

  it('adopts tokens another tab already rotated instead of refreshing again', async () => {
    setTokens(T1);
    localStorage.setItem('dv.auth', JSON.stringify(T2)); // another tab rotated (its storage event not delivered yet)
    let refreshCalls = 0;
    mockFetch([
      { method: 'POST', path: '/api/v1/auth/refresh', handler: () => ((refreshCalls += 1), jsonResponse(authOut(3))) },
      protectedRoute('access-2'),
    ]);
    await expect(api.get('/items/1')).resolves.toEqual({ path: '/api/v1/items/1' });
    expect(refreshCalls).toBe(0);
    expect(getTokens()).toEqual(T2);
  });

  it('ends the session when the retried request is still unauthorized', async () => {
    setTokens(T1);
    mockFetch([{ method: 'POST', path: '/api/v1/auth/refresh', body: authOut(2) }, protectedRoute('never')]);
    await expect(api.get('/items/1')).rejects.toMatchObject({ status: 401 });
    expect(getTokens()).toBeNull();
  });

  it('does not refresh anonymous requests', async () => {
    const http = mockFetch([protectedRoute('never')]);
    await expect(api.get('/items/1')).rejects.toMatchObject({ status: 401 });
    expect(http.calls).toHaveLength(1);
  });
});

describe('organization access', () => {
  it('reports org.not_member so the session can fall back to another organization', async () => {
    setTokens(T1);
    setOrgId('org-gone');
    const lost = vi.fn();
    subscribeOrgAccessLost(lost);
    mockFetch([{ path: '/api/v1/venues', status: 403, body: { error: { code: 'org.not_member', message: 'Bukan anggota', details: null } } }]);
    await expect(api.get('/venues')).rejects.toMatchObject({ status: 403, code: 'org.not_member' });
    expect(lost).toHaveBeenCalledWith('org-gone');
  });

  it('ignores ordinary 403s', async () => {
    setTokens(T1);
    const lost = vi.fn();
    subscribeOrgAccessLost(lost);
    mockFetch([{ path: '/api/v1/venues', status: 403, body: { error: { code: 'auth.forbidden', message: 'x', details: null } } }]);
    await expect(api.get('/venues')).rejects.toMatchObject({ code: 'auth.forbidden' });
    expect(lost).not.toHaveBeenCalled();
  });
});

describe('createClient', () => {
  it('adds per-request headers and lets observers see errors', async () => {
    const onError = vi.fn();
    const client = createClient({ base: '/api/v1/public/share/tok', auth: false, extraHeaders: () => ({ 'X-Voter-Token': 'v1', Empty: '' }), onError });
    const http = mockFetch([{ path: '/api/v1/public/share/tok/votes', status: 422, body: { detail: [{ loc: ['body', 'rating'], msg: 'too big' }] } }]);
    await expect(client.put('/votes', { rating: 9 })).rejects.toMatchObject({ status: 422, code: 'validation_error' });
    expect(http.calls[0]!.headers.get('X-Voter-Token')).toBe('v1');
    expect(http.calls[0]!.headers.has('Empty')).toBe(false);
    expect(onError).toHaveBeenCalledTimes(1);
    expect(onError.mock.calls[0]![1]).toMatchObject({ method: 'PUT', path: '/votes' });
  });
});

/* ------------------------------------------------------------------------------------------------ */
/* Uploads (XMLHttpRequest)                                                                          */
/* ------------------------------------------------------------------------------------------------ */

class FakeXHR {
  static instances: FakeXHR[] = [];
  static onSend: ((xhr: FakeXHR) => void) | null = null;
  method = '';
  url = '';
  requestHeaders: Record<string, string> = {};
  responseHeaders: Record<string, string> = {};
  status = 0;
  responseText = '';
  responseType = '';
  timeout = 0;
  body: unknown = null;
  upload: { onprogress: ((e: { loaded: number; total: number; lengthComputable: boolean }) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  ontimeout: (() => void) | null = null;
  onabort: (() => void) | null = null;

  constructor() {
    FakeXHR.instances.push(this);
  }
  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }
  setRequestHeader(name: string, value: string) {
    this.requestHeaders[name.toLowerCase()] = value;
  }
  getResponseHeader(name: string) {
    return this.responseHeaders[name.toLowerCase()] ?? null;
  }
  send(body: unknown) {
    this.body = body;
    queueMicrotask(() => FakeXHR.onSend?.(this));
  }
  abort() {
    this.onabort?.();
  }
  respond(status: number, body?: unknown, headers: Record<string, string> = {}) {
    this.status = status;
    this.responseText = body === undefined ? '' : JSON.stringify(body);
    this.responseHeaders = headers;
    this.onload?.();
  }
  progress(loaded: number, total: number) {
    this.upload.onprogress?.({ loaded, total, lengthComputable: true });
  }
}

describe('api.upload', () => {
  beforeEach(() => {
    FakeXHR.instances = [];
    FakeXHR.onSend = null;
    vi.stubGlobal('XMLHttpRequest', FakeXHR);
  });
  afterEach(() => {
    FakeXHR.onSend = null;
  });

  it('streams progress and sends session headers without overriding the multipart boundary', async () => {
    setTokens(T1);
    setOrgId('org-1');
    FakeXHR.onSend = (xhr) => {
      xhr.progress(512, 1024);
      xhr.progress(1024, 1024);
      xhr.respond(201, { id: 'photo-1' });
    };
    const form = new FormData();
    form.append('file', new Blob(['x'], { type: 'image/jpeg' }), 'aisle.jpg');
    const onProgress = vi.fn();
    await expect(api.upload('/venues/v1/photos', form, { onProgress })).resolves.toEqual({ id: 'photo-1' });
    const xhr = FakeXHR.instances[0]!;
    expect(xhr.method).toBe('POST');
    expect(xhr.url).toBe('/api/v1/venues/v1/photos');
    expect(xhr.body).toBe(form);
    expect(xhr.requestHeaders).toMatchObject({ authorization: 'Bearer access-1', 'x-org-id': 'org-1', 'accept-language': 'id' });
    expect(xhr.requestHeaders['content-type']).toBeUndefined();
    expect(onProgress.mock.calls.map((c) => c[0].fraction)).toEqual([0.5, 1, 1]);
  });

  it('refreshes on 401 and repeats the upload', async () => {
    setTokens(T1);
    mockFetch([{ method: 'POST', path: '/api/v1/auth/refresh', body: authOut(2) }]);
    FakeXHR.onSend = (xhr) => {
      if (xhr.requestHeaders.authorization === 'Bearer access-2') xhr.respond(200, { ok: true });
      else xhr.respond(401, { error: { code: 'auth.token_expired', message: 'x', details: null } });
    };
    await expect(api.upload('/assets', new FormData(), { method: 'PUT' })).resolves.toEqual({ ok: true });
    expect(FakeXHR.instances.map((x) => [x.method, x.requestHeaders.authorization])).toEqual([
      ['PUT', 'Bearer access-1'],
      ['PUT', 'Bearer access-2'],
    ]);
  });

  it('maps HTTP errors, network errors and aborts', async () => {
    FakeXHR.onSend = (xhr) => xhr.respond(413, { error: { code: 'upload.too_large', message: 'Terlalu besar', details: null } });
    await expect(api.upload('/x', new FormData())).rejects.toMatchObject({ status: 413, code: 'upload.too_large' });

    FakeXHR.onSend = (xhr) => xhr.onerror?.();
    await expect(api.upload('/x', new FormData())).rejects.toMatchObject({ code: 'network_error' });

    FakeXHR.onSend = null;
    const controller = new AbortController();
    const pending = api.upload('/x', new FormData(), { signal: controller.signal });
    await Promise.resolve();
    controller.abort();
    expect(isAbortError(await pending.catch((e: unknown) => e))).toBe(true);

    const already = new AbortController();
    already.abort();
    expect(isAbortError(await api.upload('/x', new FormData(), { signal: already.signal }).catch((e: unknown) => e))).toBe(true);
  });
});
