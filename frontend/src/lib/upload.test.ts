import { describe, expect, it, vi } from 'vitest';
import { base64ToBlob, blobToBase64, isHeic } from './image';
import { isAndroid, isIOS, isSafari, supportsCameraAccess, supportsWebXR } from './device';
import { buildFormData, IMAGE_ACCEPT, matchesAccept, MAX_UPLOAD_MB, parseAccept, validateFiles } from './upload';

const file = (name: string, type: string, size = 10) => new File([new Uint8Array(size)], name, { type });

describe('matchesAccept', () => {
  it('handles MIME types, wildcards and extensions (HEIC with empty MIME type)', () => {
    expect(parseAccept(' image/*, .PNG ,')).toEqual(['image/*', '.png']);
    expect(matchesAccept(file('a.jpg', 'image/jpeg'), IMAGE_ACCEPT)).toBe(true);
    expect(matchesAccept(file('IMG_0001.HEIC', ''), IMAGE_ACCEPT)).toBe(true);
    expect(matchesAccept(file('scan.tiff', 'image/tiff'), IMAGE_ACCEPT)).toBe(false);
    expect(matchesAccept(file('x.tiff', 'image/tiff'), 'image/*')).toBe(true);
    expect(matchesAccept(file('x', ''), 'image/*')).toBe(false);
    expect(matchesAccept(file('anything.bin', 'application/octet-stream'))).toBe(true);
  });
});

describe('validateFiles', () => {
  it('splits accepted and rejected files with reasons, honoring existing files', () => {
    const ok1 = file('1.jpg', 'image/jpeg');
    const ok2 = file('2.png', 'image/png');
    const extra = file('3.png', 'image/png');
    const big = file('big.jpg', 'image/jpeg', MAX_UPLOAD_MB * 1024 * 1024 + 1);
    const empty = file('empty.jpg', 'image/jpeg', 0);
    const pdf = file('doc.pdf', 'application/pdf');
    const { accepted, rejected } = validateFiles([ok1, big, ok2, empty, pdf, extra], {
      accept: IMAGE_ACCEPT,
      maxSizeMB: MAX_UPLOAD_MB,
      maxFiles: 8,
      existingCount: 6,
    });
    expect(accepted).toEqual([ok1, ok2]);
    expect(rejected.map((r) => [r.file.name, r.reason])).toEqual([
      ['big.jpg', 'size'],
      ['empty.jpg', 'empty'],
      ['doc.pdf', 'type'],
      ['3.png', 'count'],
    ]);
  });
});

describe('buildFormData', () => {
  it('appends files with names, repeats arrays, JSON-encodes objects and skips nullish values', () => {
    const photo = file('aisle.jpg', 'image/jpeg');
    const form = buildFormData({ file: photo, shot_type: 'aisle', sort: 2, flag: false, angles: ['front', 'left'], meta: { a: 1 }, skip: null, none: undefined });
    expect((form.get('file') as File).name).toBe('aisle.jpg');
    expect(form.get('shot_type')).toBe('aisle');
    expect(form.get('sort')).toBe('2');
    expect(form.get('flag')).toBe('false');
    expect(form.getAll('angles')).toEqual(['front', 'left']);
    expect(form.get('meta')).toBe('{"a":1}');
    expect(form.has('skip')).toBe(false);
    expect(form.has('none')).toBe(false);
  });
});

describe('image helpers', () => {
  it('round-trips base64 with and without a data-URL prefix', async () => {
    const blob = base64ToBlob('data:image/png;base64,iVBORw0KGgo=');
    expect(blob.type).toBe('image/png');
    expect(blob.size).toBe(8);
    expect(await blobToBase64(blob)).toBe('iVBORw0KGgo=');
    expect(base64ToBlob('AAEC', 'application/octet-stream').size).toBe(3);
  });

  it('detects HEIC photos', () => {
    expect(isHeic(file('IMG.HEIC', ''))).toBe(true);
    expect(isHeic(file('x', 'image/heif'))).toBe(true);
    expect(isHeic(file('x.jpg', 'image/jpeg'))).toBe(false);
  });
});

describe('device detection', () => {
  function withUA(ua: string, extra: Record<string, unknown> = {}) {
    vi.stubGlobal('navigator', { userAgent: ua, maxTouchPoints: 0, ...extra });
  }

  it('recognizes iPhone, iPadOS desktop UA, Android and Safari', () => {
    withUA('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1');
    expect(isIOS()).toBe(true);
    expect(isSafari()).toBe(true);
    withUA('Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15', { maxTouchPoints: 5 });
    expect(isIOS()).toBe(true);
    withUA('Mozilla/5.0 (Linux; Android 15; Pixel 9) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/154.0 Mobile Safari/537.36');
    expect(isAndroid()).toBe(true);
    expect(isIOS()).toBe(false);
    expect(isSafari()).toBe(false);
  });

  it('answers capability questions safely', async () => {
    withUA('jsdom', { mediaDevices: { getUserMedia: () => undefined } });
    expect(supportsCameraAccess()).toBe(window.isSecureContext === true);
    await expect(supportsWebXR('immersive-ar')).resolves.toBe(false);
    withUA('jsdom', { xr: { isSessionSupported: () => new Promise(() => undefined) } });
    vi.stubGlobal('isSecureContext', true);
    await expect(supportsWebXR('immersive-vr', 20)).resolves.toBe(false); // never answers → timeout
    withUA('jsdom', { xr: { isSessionSupported: async (mode: string) => mode === 'immersive-ar' } });
    await expect(supportsWebXR('immersive-ar')).resolves.toBe(true);
  });
});
