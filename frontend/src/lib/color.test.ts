import { describe, expect, it } from 'vitest';
import {
  adjustLightness,
  contrastRatio,
  deltaEOK,
  hexToOklab,
  hexToRgb,
  hexToRgba,
  isHex,
  linearToSrgb,
  meetsContrast,
  mixHex,
  normalizeHex,
  oklabToHex,
  oklabToOklch,
  oklabToRgb,
  oklchToOklab,
  readableTextColor,
  relativeLuminance,
  rgbToHex,
  rgbToOklab,
  srgbToLinear,
} from './color';

describe('hex parsing', () => {
  it('accepts #RGB / #RRGGBB in any case, with or without #', () => {
    expect(normalizeHex('#9f1239')).toBe('#9F1239');
    expect(normalizeHex('9F1239')).toBe('#9F1239');
    expect(normalizeHex('#abc')).toBe('#AABBCC');
    expect(normalizeHex('  #B08D57 ')).toBe('#B08D57');
    expect(isHex('#12345')).toBe(false);
    expect(normalizeHex('#GGGGGG')).toBeNull();
    expect(normalizeHex(null)).toBeNull();
  });

  it('converts hex ⇄ rgb', () => {
    expect(hexToRgb('#9F1239')).toEqual({ r: 159, g: 18, b: 57 });
    expect(rgbToHex({ r: 159, g: 18, b: 57 })).toBe('#9F1239');
    expect(rgbToHex({ r: 300, g: -5, b: 127.6 })).toBe('#FF0080');
    expect(() => hexToRgb('nope')).toThrow(TypeError);
    expect(hexToRgba('#B08D57', 0.5)).toBe('rgba(176, 141, 87, 0.5)');
  });
});

describe('sRGB transfer functions', () => {
  it('round-trips every byte value', () => {
    for (let i = 0; i <= 255; i++) {
      expect(Math.round(linearToSrgb(srgbToLinear(i / 255)) * 255)).toBe(i);
    }
  });

  it('matches known values', () => {
    expect(srgbToLinear(0.5)).toBeCloseTo(0.214041, 5);
    expect(linearToSrgb(0.0031308)).toBeCloseTo(0.040449936, 6);
    expect(linearToSrgb(-1)).toBe(0);
  });
});

describe('OKLab', () => {
  it('matches the reference values (Python reference implementation)', () => {
    const lab = hexToOklab('#9F1239');
    expect(lab.L).toBeCloseTo(0.454568266, 6);
    expect(lab.a).toBeCloseTo(0.16641269, 6);
    expect(lab.b).toBeCloseTo(0.040557170, 6);
    const red = hexToOklab('#B3001B');
    expect(red.L).toBeCloseTo(0.4830173, 6);
    expect(red.a).toBeCloseTo(0.17743974, 6);
    expect(red.b).toBeCloseTo(0.08285043, 6);
  });

  it('maps white to L=1 and black to L=0 with no chroma', () => {
    const white = hexToOklab('#FFFFFF');
    expect(white.L).toBeCloseTo(1, 6);
    expect(Math.abs(white.a)).toBeLessThan(1e-6);
    expect(Math.abs(white.b)).toBeLessThan(1e-6);
    expect(hexToOklab('#000000')).toEqual({ L: 0, a: 0, b: 0 });
  });

  it('round-trips sRGB → OKLab → sRGB within 1/255 on a color grid', () => {
    let worst = 0;
    for (let r = 0; r <= 255; r += 17) {
      for (let g = 0; g <= 255; g += 17) {
        for (let b = 0; b <= 255; b += 17) {
          const back = oklabToRgb(rgbToOklab({ r, g, b }));
          worst = Math.max(worst, Math.abs(back.r - r), Math.abs(back.g - g), Math.abs(back.b - b));
        }
      }
    }
    expect(worst).toBeLessThan(0.01);
    expect(oklabToHex(hexToOklab('#B08D57'))).toBe('#B08D57');
  });

  it('round-trips OKLab ⇄ OKLCh', () => {
    const lab = hexToOklab('#2E7D32');
    const lch = oklabToOklch(lab);
    expect(lch.h).toBeGreaterThanOrEqual(0);
    expect(lch.h).toBeLessThan(360);
    const back = oklchToOklab(lch);
    expect(back.L).toBeCloseTo(lab.L, 10);
    expect(back.a).toBeCloseTo(lab.a, 10);
    expect(back.b).toBeCloseTo(lab.b, 10);
    expect(oklabToOklch(hexToOklab('#808080')).h).toBe(0);
  });

  it('mixes and adjusts perceptually', () => {
    expect(mixHex('#000000', '#FFFFFF', 0)).toBe('#000000');
    expect(mixHex('#000000', '#FFFFFF', 1)).toBe('#FFFFFF');
    const mid = hexToOklab(mixHex('#000000', '#FFFFFF', 0.5));
    expect(mid.L).toBeCloseTo(0.5, 2);
    expect(hexToOklab(adjustLightness('#9F1239', 0.1)).L).toBeCloseTo(hexToOklab('#9F1239').L + 0.1, 2);
    expect(deltaEOK('#9F1239', '#9F1239')).toBe(0);
    expect(deltaEOK('#000000', '#FFFFFF')).toBeCloseTo(1, 5);
  });
});

describe('WCAG contrast', () => {
  it('computes luminance and contrast ratios', () => {
    expect(relativeLuminance('#FFFFFF')).toBeCloseTo(1, 6);
    expect(relativeLuminance('#000000')).toBe(0);
    expect(contrastRatio('#000000', '#FFFFFF')).toBeCloseTo(21, 6);
    expect(contrastRatio('#FFFFFF', '#FFFFFF')).toBe(1);
    expect(contrastRatio('#FFFFFF', '#9F1239')).toBeGreaterThan(7);
  });

  it('meets AA for the design tokens used as text', () => {
    expect(meetsContrast('#FFFFFF', '#9F1239')).toBe(true); // accent button text
    expect(meetsContrast('#78716C', '#FFFFFF')).toBe(true); // fg-subtle on surface
    expect(meetsContrast('#7A5D3A', '#FFFFFF')).toBe(true); // gold-700 text
    expect(meetsContrast('#B08D57', '#FFFFFF')).toBe(false); // gold-500 is decorative only
    expect(meetsContrast('#B08D57', '#FFFFFF', 'AA', true)).toBe(true);
  });

  it('picks readable text colors', () => {
    expect(readableTextColor('#9F1239')).toBe('#FFFFFF');
    expect(readableTextColor('#FAF6EF')).toBe('#1C1917');
    expect(readableTextColor('#FFD8A8', { light: '#FFF', dark: '#000' })).toBe('#000');
    expect(readableTextColor('not-a-color')).toBe('#1C1917');
  });
});
