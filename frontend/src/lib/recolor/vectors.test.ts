/**
 * Cross-language recolor check (ARCHITECTURE §2.12: the frontend must match the canonical backend formula
 * within ±2/255). `__fixtures__/vectors.json` holds images, masks, targets, strengths and detail factors
 * with the exact uint8 output of `backend/app/imaging/recolor.py` (`recolor` / `recolor_many`), generated
 * by `backend/app/scripts/export_recolor_vectors.py` (the backend test-suite fails when it is stale).
 */
import { describe, expect, it } from 'vitest';
import { hexToOklab } from '@/lib/color';
import vectorsFile from './__fixtures__/vectors.json';
import { computeZoneStats, recolorImageData } from './cpu';
import type { ImageDataLike, RecolorLayer } from './types';

interface Vector {
  name: string;
  width: number;
  height: number;
  rgb: number[];
  alpha: number[] | null;
  detail: number;
  layers: { mask: number[]; hex: string; strength: number }[];
  lmeans: (number | null)[];
  expected: number[];
}

const fixture = vectorsFile as unknown as {
  tolerance: number;
  targets: Record<string, [number, number, number]>;
  vectors: Vector[];
};

function toImage(v: Vector): ImageDataLike {
  const n = v.width * v.height;
  const data = new Uint8ClampedArray(n * 4);
  for (let p = 0; p < n; p++) {
    data[p * 4] = v.rgb[p * 3]!;
    data[p * 4 + 1] = v.rgb[p * 3 + 1]!;
    data[p * 4 + 2] = v.rgb[p * 3 + 2]!;
    data[p * 4 + 3] = v.alpha ? v.alpha[p]! : 255;
  }
  return { data, width: v.width, height: v.height };
}

describe('recolor vectors from backend app.imaging.recolor', () => {
  it('fixture is complete', () => {
    expect(fixture.tolerance).toBe(2);
    expect(fixture.vectors.length).toBeGreaterThanOrEqual(12);
    for (const v of fixture.vectors) {
      expect(v.rgb, v.name).toHaveLength(v.width * v.height * 3);
      expect(v.expected, v.name).toHaveLength(v.width * v.height * 3);
      for (const layer of v.layers) expect(layer.mask, v.name).toHaveLength(v.width * v.height);
    }
    const targets = Object.keys(fixture.targets);
    for (const required of ['#000000', '#FFFFFF', '#FF0000', '#00FF00', '#0000FF']) expect(targets).toContain(required);
  });

  it('converts every target color to the same OKLab as the backend', () => {
    for (const [hex, [L, a, b]] of Object.entries(fixture.targets)) {
      const lab = hexToOklab(hex);
      expect(Math.abs(lab.L - L), `${hex} L`).toBeLessThan(1e-6);
      expect(Math.abs(lab.a - a), `${hex} a`).toBeLessThan(1e-6);
      expect(Math.abs(lab.b - b), `${hex} b`).toBeLessThan(1e-6);
    }
  });

  it.each(fixture.vectors.map((v) => [v.name, v] as const))('%s', (_name, v) => {
    const image = toImage(v);
    const layers: RecolorLayer[] = v.layers.map((l) => ({
      mask: Uint8Array.from(l.mask),
      hex: l.hex,
      strength: l.strength,
      detail: v.detail,
    }));

    // Lmean (mask ≥ 0.5 selection) agrees with the backend statistics.
    v.layers.forEach((l, i) => {
      const lmean = computeZoneStats(image, Uint8Array.from(l.mask));
      const expected = v.lmeans[i];
      if (expected === null || expected === undefined) expect(lmean, `layer ${i} selects nothing`).toBeNull();
      else expect(Math.abs((lmean as number) - expected), `layer ${i} Lmean`).toBeLessThan(1e-4);
    });

    const out = recolorImageData(image, layers);
    let maxDiff = 0;
    let worst = '';
    const n = v.width * v.height;
    for (let p = 0; p < n; p++) {
      for (let c = 0; c < 3; c++) {
        const diff = Math.abs(out.data[p * 4 + c]! - v.expected[p * 3 + c]!);
        if (diff > maxDiff) {
          maxDiff = diff;
          worst = `pixel ${p} channel ${c}: frontend ${out.data[p * 4 + c]} vs backend ${v.expected[p * 3 + c]}`;
        }
      }
      expect(out.data[p * 4 + 3], 'alpha passes through').toBe(image.data[p * 4 + 3]);
    }
    expect(maxDiff, worst).toBeLessThanOrEqual(fixture.tolerance);
    // The input is never modified.
    expect(Array.from(image.data.filter((_, i) => i % 4 !== 3))).toEqual(v.rgb);
  });
});
