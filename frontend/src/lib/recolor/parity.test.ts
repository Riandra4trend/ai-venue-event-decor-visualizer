/**
 * Frontend recolor vs the canonical backend implementation (ARCHITECTURE §2.12: "frontend src/lib/recolor
 * must match within ±2/255"). The fixture holds a random image with extreme pixels, feathered / binary /
 * soft masks and the exact uint8 outputs of `recolor` and `recolor_many` from backend/app/imaging/recolor.py
 * (regenerate: `backend/.venv/Scripts/python frontend/scripts/gen_recolor_fixture.py`).
 */
import { describe, expect, it } from 'vitest';
import fixture from './fixtures/backend-parity.json';
import { recolorImageData } from './cpu';
import type { ImageDataLike, RecolorLayer } from './types';

const CONTRACT_TOLERANCE = 2;

function rgba(rgb: number[], alpha = 255): Uint8ClampedArray {
  const n = rgb.length / 3;
  const out = new Uint8ClampedArray(n * 4);
  for (let p = 0; p < n; p++) out.set([rgb[p * 3]!, rgb[p * 3 + 1]!, rgb[p * 3 + 2]!, alpha], p * 4);
  return out;
}

const image: ImageDataLike = { data: rgba(fixture.rgb), width: fixture.width, height: fixture.height };

describe('recolor parity with backend/app/imaging/recolor.py', () => {
  it('fixture is well-formed', () => {
    expect(fixture.rgb).toHaveLength(fixture.width * fixture.height * 3);
    expect(fixture.cases.length).toBeGreaterThanOrEqual(8);
  });

  it.each(fixture.cases.map((c) => [c.name, c] as const))('%s', (_name, testCase) => {
    const layers: RecolorLayer[] = testCase.layers.map((i) => {
      const l = fixture.layers[i]!;
      return { mask: Uint8Array.from(l.mask), hex: l.hex, strength: l.strength, detail: testCase.detail };
    });
    const out = recolorImageData(image, layers);
    let maxDiff = 0;
    let worst = '';
    for (let p = 0; p < fixture.width * fixture.height; p++) {
      for (let c = 0; c < 3; c++) {
        const diff = Math.abs(out.data[p * 4 + c]! - testCase.expected[p * 3 + c]!);
        if (diff > maxDiff) {
          maxDiff = diff;
          worst = `pixel ${p} channel ${c}: frontend ${out.data[p * 4 + c]} vs backend ${testCase.expected[p * 3 + c]}`;
        }
      }
      expect(out.data[p * 4 + 3]).toBe(255); // alpha untouched
    }
    expect(maxDiff, worst).toBeLessThanOrEqual(CONTRACT_TOLERANCE);
    // float64 (frontend) vs float32 (backend): in practice off by at most one rounding step.
    expect(maxDiff, worst).toBeLessThanOrEqual(1);
  });
});
