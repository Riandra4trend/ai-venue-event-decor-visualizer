/**
 * CPU recolor vs reference vectors.
 *
 * The expected pixels were produced by the canonical backend implementation
 * (`backend/app/imaging/recolor.py`, `recolor` / `recolor_many`) and the single-layer case was
 * re-derived by hand with a scalar, non-vectorised transcription of the §2.12 formula (identical
 * result). The contract tolerance is ±2/255; we assert ±1.
 */
import { describe, expect, it } from 'vitest';
import { hexToRgb } from '@/lib/color';
import {
  computeZoneStats,
  createLightnessCache,
  maskHasSelection,
  oklabLightness,
  recolorImageData,
  recolorResolved,
  resampleMask,
  resolveTarget,
  toAlphaMask,
} from './cpu';
import type { ImageDataLike } from './types';

function image(pixels: Array<[number, number, number]>, width: number, height: number, alpha = 255): ImageDataLike {
  const data = new Uint8ClampedArray(width * height * 4);
  pixels.forEach(([r, g, b], p) => data.set([r, g, b, alpha], p * 4));
  return { data, width, height };
}

function rgbOf(img: ImageDataLike): Array<[number, number, number]> {
  const out: Array<[number, number, number]> = [];
  for (let i = 0; i < img.data.length; i += 4) out.push([img.data[i]!, img.data[i + 1]!, img.data[i + 2]!]);
  return out;
}

function expectClose(actual: Array<[number, number, number]>, expected: Array<[number, number, number]>, tol = 1) {
  expect(actual).toHaveLength(expected.length);
  actual.forEach((px, i) => {
    px.forEach((v, c) => {
      const diff = Math.abs(v - expected[i]![c]!);
      if (diff > tol) throw new Error(`pixel ${i} channel ${c}: got ${v}, expected ${expected[i]![c]} (±${tol})`);
    });
  });
}

// 3×2 test image.
const PIXELS: Array<[number, number, number]> = [
  [200, 30, 60],
  [128, 128, 128],
  [10, 200, 90],
  [255, 255, 255],
  [0, 0, 0],
  [90, 60, 30],
];
const IMG = image(PIXELS, 3, 2);
const MASK_A = new Uint8Array([255, 255, 0, 0, 128, 64]); // selected (≥128): pixels 0, 1, 4; pixel 5 is a soft edge
const MASK_B = new Uint8Array([0, 255, 255, 0, 0, 255]);

describe('computeZoneStats', () => {
  it('averages OKLab L over pixels with mask ≥ 0.5', () => {
    expect(computeZoneStats(IMG, MASK_A)).toBeCloseTo(0.379470419, 6);
  });

  it('returns null when nothing is selected (soft edges below 0.5 do not count)', () => {
    expect(computeZoneStats(IMG, new Uint8Array([127, 100, 0, 0, 1, 64]))).toBeNull();
    expect(computeZoneStats(IMG, new Uint8Array(6))).toBeNull();
  });

  it('accepts RGBA masks (value = R·A/255) and validates sizes', () => {
    const rgba = new Uint8ClampedArray(6 * 4);
    MASK_A.forEach((v, p) => rgba.set([255, 255, 255, v], p * 4)); // white strokes with alpha
    expect(computeZoneStats(IMG, { data: rgba, width: 3, height: 2 })).toBeCloseTo(0.379470419, 6);
    expect(() => computeZoneStats(IMG, new Uint8Array(5))).toThrow(RangeError);
    expect(() => computeZoneStats({ data: new Uint8ClampedArray(3), width: 3, height: 2 }, MASK_A)).toThrow(RangeError);
  });

  it('computes lightness of extremes', () => {
    expect(oklabLightness(255, 255, 255)).toBeCloseTo(1, 6);
    expect(oklabLightness(0, 0, 0)).toBe(0);
  });
});

describe('recolorImageData', () => {
  it('matches the reference for a single layer (strength 1, detail 1)', () => {
    const out = recolorImageData(IMG, [{ mask: MASK_A, hex: '#B3001B' }]);
    expectClose(rgbOf(out), [
      [236, 77, 75],
      [255, 98, 94],
      [10, 200, 90],
      [255, 255, 255],
      [23, 0, 0],
      [113, 46, 30],
    ]);
  });

  it('matches the reference with strength 0.5 and detail 0.5', () => {
    const out = recolorImageData(IMG, [{ mask: MASK_A, hex: '#B3001B', strength: 0.5, detail: 0.5 }]);
    expectClose(rgbOf(out), [
      [204, 39, 56],
      [173, 94, 94],
      [10, 200, 90],
      [255, 255, 255],
      [28, 0, 0],
      [101, 53, 30],
    ]);
  });

  it('matches recolor_many: layers composited in order, shading from the original image', () => {
    const out = recolorImageData(IMG, [
      { mask: MASK_A, hex: '#B3001B', strength: 1 },
      { mask: MASK_B, hex: '#2E7D32', strength: 0.6 },
    ]);
    expectClose(rgbOf(out), [
      [236, 77, 75],
      [135, 120, 73],
      [61, 184, 94],
      [255, 255, 255],
      [23, 0, 0],
      [45, 61, 12],
    ]);
  });

  it('turns a uniform region into exactly the target color', () => {
    const gray = image([[128, 128, 128], [128, 128, 128], [128, 128, 128], [128, 128, 128]], 2, 2);
    const out = recolorImageData(gray, [{ mask: new Uint8Array([255, 255, 255, 255]), hex: '#B3001B' }]);
    const { r, g, b } = hexToRgb('#B3001B');
    expectClose(rgbOf(out), Array.from({ length: 4 }, () => [r, g, b] as [number, number, number]), 0);
  });

  it('with detail 0 produces a flat target color regardless of shading', () => {
    const out = recolorImageData(IMG, [{ mask: new Uint8Array([255, 255, 255, 255, 255, 255]), hex: '#2E7D32', detail: 0 }]);
    const { r, g, b } = hexToRgb('#2E7D32');
    expectClose(rgbOf(out), Array.from({ length: 6 }, () => [r, g, b] as [number, number, number]));
  });

  it('is a no-op without selection or with strength 0, and never mutates the input', () => {
    const before = new Uint8ClampedArray(IMG.data);
    expect(rgbOf(recolorImageData(IMG, [{ mask: new Uint8Array([127, 100, 0, 0, 1, 64]), hex: '#B3001B' }]))).toEqual(PIXELS);
    expect(rgbOf(recolorImageData(IMG, [{ mask: MASK_A, hex: '#B3001B', strength: 0 }]))).toEqual(PIXELS);
    expect(rgbOf(recolorImageData(IMG, []))).toEqual(PIXELS);
    expect(IMG.data).toEqual(before);
  });

  it('preserves alpha', () => {
    const translucent = image(PIXELS, 3, 2, 77);
    const out = recolorImageData(translucent, [{ mask: MASK_A, hex: '#B3001B' }]);
    for (let i = 3; i < out.data.length; i += 4) expect(out.data[i]).toBe(77);
  });

  it('uses a provided Lmean instead of measuring', () => {
    const measured = recolorImageData(IMG, [{ mask: MASK_A, hex: '#B3001B' }]);
    const provided = recolorImageData(IMG, [{ mask: MASK_A, hex: '#B3001B', lmean: 0.379470419 }]);
    expect(Array.from(provided.data)).toEqual(Array.from(measured.data));
  });

  it('validates every layer before doing any work', () => {
    expect(() => recolorImageData(IMG, [{ mask: MASK_A, hex: '#B3001B' }, { mask: MASK_B, hex: 'red' }])).toThrow(TypeError);
    expect(() => recolorImageData(IMG, [{ mask: new Uint8Array(4), hex: '#B3001B' }])).toThrow(RangeError);
    expect(() => recolorImageData(IMG, [{ mask: MASK_A, hex: '#B3001B', strength: Number.NaN }])).toThrow(TypeError);
    expect(() => recolorImageData(IMG, [{ mask: MASK_A, hex: '#B3001B', detail: -1 }])).toThrow(TypeError);
  });

  it('clamps strength to 0..1', () => {
    const over = recolorImageData(IMG, [{ mask: MASK_A, hex: '#B3001B', strength: 5 }]);
    const one = recolorImageData(IMG, [{ mask: MASK_A, hex: '#B3001B', strength: 1 }]);
    expect(Array.from(over.data)).toEqual(Array.from(one.data));
  });

  it('recolors a 2048×1536 photo with a full mask in under a second (DV-FR-25)', () => {
    const w = 2048;
    const h = 1536;
    const data = new Uint8ClampedArray(w * h * 4);
    for (let i = 0; i < data.length; i += 4) {
      data[i] = (i >> 2) % 256;
      data[i + 1] = (i >> 4) % 256;
      data[i + 2] = (i >> 6) % 256;
      data[i + 3] = 255;
    }
    const mask = new Uint8Array(w * h).fill(255);
    // Best of three: the budget is about the algorithm, not about a busy CI machine's worst moment.
    let best = Number.POSITIVE_INFINITY;
    for (let run = 0; run < 3 && best >= 1000; run++) {
      const t0 = performance.now();
      recolorImageData({ data, width: w, height: h }, [{ mask, hex: '#B3001B' }]);
      best = Math.min(best, performance.now() - t0);
    }
    expect(best).toBeLessThan(1000);
  });

  it('reuses a lightness cache across calls without changing the result', () => {
    const cache = createLightnessCache(6);
    const lmean = computeZoneStats(IMG, MASK_A, cache);
    expect(lmean).toBeCloseTo(0.379470419, 6);
    expect(Number.isNaN(cache[2]!)).toBe(true); // unselected pixel not computed by the statistics
    const layer = { mask: MASK_A, ...resolveTarget('#B3001B') };
    const a = recolorResolved(IMG, [layer], [lmean], cache);
    const b = recolorResolved(IMG, [layer], [lmean]);
    expect(Array.from(a)).toEqual(Array.from(b));
    expect(() => recolorResolved(IMG, [layer], [lmean], createLightnessCache(5))).toThrow(RangeError);
  });
});

describe('mask helpers', () => {
  it('resamples masks bilinearly and keeps identity sizes', () => {
    const src = new Uint8Array([0, 255, 0, 255]);
    expect(Array.from(resampleMask(src, 2, 2, 2, 2))).toEqual([0, 255, 0, 255]);
    const up = resampleMask(new Uint8Array([0, 255]), 2, 1, 4, 1);
    expect(Array.from(up)).toEqual([0, 64, 191, 255]);
    expect(toAlphaMask({ data: new Uint8Array([255, 0]), width: 2, height: 1 }, 4, 1)).toHaveLength(4);
  });

  it('detects selections', () => {
    expect(maskHasSelection(new Uint8Array([0, 127]))).toBe(false);
    expect(maskHasSelection(new Uint8Array([0, 128]))).toBe(true);
  });
});
