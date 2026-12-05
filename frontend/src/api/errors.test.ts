import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import i18n from '@/i18n';
import {
  ApiError,
  errorFromResponse,
  extractFieldErrors,
  fallbackMessageKey,
  getErrorMessage,
  isAbortError,
  isApiError,
  networkError,
  normalizeErrorBody,
  parseRetryAfter,
  serverErrorReference,
  timeoutError,
  toApiError,
} from './errors';

function fakeResponse(status: number, body: string, headers: Record<string, string> = {}): Response {
  const h = new Headers(headers);
  return { status, headers: h, text: async () => body } as unknown as Response;
}

describe('normalizeErrorBody', () => {
  beforeAll(() => i18n.changeLanguage('en'));
  afterAll(() => i18n.changeLanguage('id'));

  it('reads the backend envelope (server message is already localized)', () => {
    const err = normalizeErrorBody(404, { error: { code: 'venue.not_found', message: 'Venue tidak ditemukan', details: { id: 'x' } } }, { requestId: 'req-1' });
    expect(err).toBeInstanceOf(ApiError);
    expect(err.status).toBe(404);
    expect(err.code).toBe('venue.not_found');
    expect(err.message).toBe('Venue tidak ditemukan');
    expect(err.details).toEqual({ id: 'x' });
    expect(err.requestId).toBe('req-1');
    expect(err.isNotFound).toBe(true);
  });

  it('takes the request id from the envelope when the header is missing', () => {
    const body = { error: { code: 'internal_error', message: 'x', details: null, request_id: 'body-1' } };
    expect(normalizeErrorBody(500, body).requestId).toBe('body-1');
    expect(normalizeErrorBody(500, body, { requestId: 'hdr-1' }).requestId).toBe('hdr-1');
  });

  it('falls back to a localized message when the envelope message is empty', () => {
    const err = normalizeErrorBody(409, { error: { code: 'scene.revision_conflict', message: '  ' } });
    expect(err.code).toBe('scene.revision_conflict');
    expect(err.message).toBe(i18n.t('common:errors.conflict'));
    expect(err.isConflict).toBe(true);
  });

  it('handles FastAPI default bodies', () => {
    const notFound = normalizeErrorBody(404, { detail: 'Not Found' });
    expect(notFound.code).toBe('not_found');
    expect(notFound.message).toBe('We could not find what you were looking for.');
    expect(notFound.details).toBe('Not Found');

    const invalid = normalizeErrorBody(422, {
      detail: [
        { loc: ['body', 'email'], msg: 'value is not a valid email address', type: 'value_error' },
        { loc: ['body', 'address', 'city'], msg: 'Field required', type: 'missing' },
        { loc: ['query', 'limit'], msg: 'Value error, too big', type: 'value_error' },
      ],
    });
    expect(invalid.code).toBe('validation_error');
    expect(invalid.isValidation).toBe(true);
    expect(invalid.fieldErrors()).toEqual({
      email: 'value is not a valid email address',
      'address.city': 'Field required',
      limit: 'too big',
    });
  });

  it('maps non-JSON / unknown statuses to stable codes', () => {
    const gateway = normalizeErrorBody(502, '<html>Bad Gateway</html>');
    expect(gateway.code).toBe('bad_gateway');
    expect(gateway.message).toBe(i18n.t('common:errors.unavailable'));
    expect(gateway.isServerError).toBe(true);

    const teapot = normalizeErrorBody(418, null);
    expect(teapot.code).toBe('http_418');
    expect(teapot.message).toBe(i18n.t('common:errors.generic'));

    const weird = normalizeErrorBody(599, null);
    expect(weird.code).toBe('internal_error');

    const limited = normalizeErrorBody(429, { error: { code: 'rate_limited', message: '' } }, { retryAfter: 30 });
    expect(limited.isRateLimited).toBe(true);
    expect(limited.retryAfter).toBe(30);
    expect(limited.message).toBe(i18n.t('common:errors.rateLimited'));
  });

  it('localizes client-side messages in the active language', async () => {
    await i18n.changeLanguage('id');
    expect(networkError().message).toBe('Tidak dapat terhubung ke server. Periksa koneksi internet Anda lalu coba lagi.');
    await i18n.changeLanguage('en');
    expect(networkError().message).toBe('Cannot reach the server. Check your internet connection and try again.');
    expect(timeoutError().code).toBe('timeout');
    expect(timeoutError().isTimeout).toBe(true);
  });

  it('tells offline apart from an unreachable server', () => {
    vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(false);
    const offline = networkError();
    expect(offline.code).toBe('network_error');
    expect(offline.isNetworkError).toBe(true);
    expect(offline.message).toBe('You are offline. Check your internet connection and try again.');
  });
});

describe('errorFromResponse', () => {
  it('parses JSON bodies and headers', async () => {
    const err = await errorFromResponse(
      fakeResponse(403, JSON.stringify({ error: { code: 'auth.forbidden', message: 'Forbidden here' } }), {
        'content-type': 'application/json',
        'x-request-id': 'abc',
        'retry-after': '5',
      }),
    );
    expect(err.code).toBe('auth.forbidden');
    expect(err.isForbidden).toBe(true);
    expect(err.requestId).toBe('abc');
    expect(err.retryAfter).toBe(5);
  });

  it('survives invalid JSON and empty bodies', async () => {
    expect((await errorFromResponse(fakeResponse(500, '{oops', { 'content-type': 'application/json' }))).code).toBe('internal_error');
    expect((await errorFromResponse(fakeResponse(503, ''))).code).toBe('service_unavailable');
  });
});

describe('helpers', () => {
  it('parses Retry-After seconds and dates', () => {
    expect(parseRetryAfter('120')).toBe(120);
    expect(parseRetryAfter('Wed, 21 Oct 2026 07:28:30 GMT', Date.parse('2026-10-21T07:28:00Z'))).toBe(30);
    expect(parseRetryAfter('soon')).toBeNull();
    expect(parseRetryAfter(null)).toBeNull();
  });

  it('classifies thrown values', () => {
    const abort = new DOMException('Aborted', 'AbortError');
    expect(isAbortError(abort)).toBe(true);
    expect(isAbortError(new Error('x'))).toBe(false);
    expect(isAbortError(null)).toBe(false);
    expect(toApiError(new TypeError('Failed to fetch')).code).toBe('network_error');
    expect(toApiError(new DOMException('t', 'TimeoutError')).code).toBe('timeout');
    expect(toApiError('weird').code).toBe('client_error');
    const api = new ApiError({ status: 400, code: 'x' });
    expect(toApiError(api)).toBe(api);
    expect(isApiError(api)).toBe(true);
    expect(isApiError(new Error())).toBe(false);
  });

  it('builds user-facing messages without leaking internals', () => {
    expect(getErrorMessage(new ApiError({ status: 400, code: 'x', message: 'Server says no' }))).toBe('Server says no');
    expect(getErrorMessage(new TypeError("Cannot read properties of undefined (reading 'x')"))).toBe(i18n.t('common:errors.generic'));
    expect(getErrorMessage(new DOMException('a', 'AbortError'))).toBe(i18n.t('common:errors.aborted'));
  });

  it('maps statuses to fallback keys', () => {
    expect(fallbackMessageKey(0, 'network_error')).toBe('errors.network');
    expect(fallbackMessageKey(504)).toBe('errors.timeout');
    expect(fallbackMessageKey(413)).toBe('errors.payloadTooLarge');
    expect(fallbackMessageKey(415)).toBe('errors.unsupportedMedia');
    expect(fallbackMessageKey(500)).toBe('errors.server');
    expect(fallbackMessageKey(400)).toBe('errors.badRequest');
    expect(fallbackMessageKey(410)).toBe('errors.gone');
    expect(fallbackMessageKey(418)).toBe('errors.generic');
  });

  it('exposes the request id only for server errors', () => {
    expect(serverErrorReference(new ApiError({ status: 503, code: 'service_unavailable', requestId: 'req-9' }))).toBe('req-9');
    expect(serverErrorReference(new ApiError({ status: 500, code: 'internal_error' }))).toBeNull();
    expect(serverErrorReference(new ApiError({ status: 404, code: 'not_found', requestId: 'req-4' }))).toBeNull();
    expect(serverErrorReference(new Error('boom'))).toBeNull();
  });

  it('extracts field errors from object details too', () => {
    expect(extractFieldErrors({ fields: { name: 'Too short', tags: ['Bad tag'] } })).toEqual({ name: 'Too short', tags: 'Bad tag' });
    expect(extractFieldErrors([{ field: 'email', message: 'taken' }])).toEqual({ email: 'taken' });
    expect(extractFieldErrors(null)).toEqual({});
  });
});
