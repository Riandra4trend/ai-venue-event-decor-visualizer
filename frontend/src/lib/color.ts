/**
 * Color utilities: hex parsing, sRGB ⇄ linear, OKLab/OKLCh (Björn Ottosson; constants exactly as in
 * ARCHITECTURE §2.12 so the frontend matches `backend/app/imaging/color.py`), WCAG contrast helpers.
 *
 * Conventions: `RGB` channels are 0..255 (sRGB, may be fractional); linear/OKLab values are floats.
 */

export interface RGB {
  r: number;
  g: number;
  b: number;
}

export interface OKLab {
  L: number;
  a: number;
  b: number;
}

export interface OKLCh {
  L: number;
  C: number;
  /** Hue in degrees, 0..360. */
  h: number;
}

/* Linear sRGB → LMS (row-major 3×3). */
export const OKLAB_M1 = [
  0.4122214708, 0.5363325363, 0.0514459929, 0.2119034982, 0.6806995451, 0.1073969566, 0.0883024619,
  0.2817188376, 0.6299787005,
] as const;
/* LMS' (cube roots) → Lab. */
export const OKLAB_M2 = [
  0.2104542553, 0.793617785, -0.0040720468, 1.9779984951, -2.428592205, 0.4505937099, 0.0259040371,
  0.7827717662, -0.808675766,
] as const;
/* Lab → LMS'. */
export const OKLAB_M2_INV = [
  1, 0.3963377774, 0.2158037573, 1, -0.1055613458, -0.0638541728, 1, -0.0894841775, -1.291485548,
] as const;
/* LMS → linear sRGB. */
export const OKLAB_M1_INV = [
  4.0767416621, -3.3077115913, 0.2309699292, -1.2684380046, 2.6097574011, -0.3413193965, -0.0041960863,
  -0.7034186147, 1.707614701,
] as const;

const HEX_RE = /^#?([0-9a-f]{3}|[0-9a-f]{6})$/i;

/** Accepts `#RGB`, `#RRGGBB`, with or without `#`, any case. */
export function isHex(value: unknown): value is string {
  return typeof value === 'string' && HEX_RE.test(value.trim());
}

/** Canonical form `#RRGGBB` (upper case), or null when invalid. */
export function normalizeHex(value: string | null | undefined): string | null {
  if (typeof value !== 'string') return null;
  const m = HEX_RE.exec(value.trim());
  if (!m || !m[1]) return null;
  let hex = m[1];
  if (hex.length === 3) hex = hex.replace(/./g, (c) => c + c);
  return `#${hex.toUpperCase()}`;
}

/** `#9F1239` → `{ r: 159, g: 18, b: 57 }`. Throws on invalid input, so validate first with `isHex`. */
export function hexToRgb(hex: string): RGB {
  const norm = normalizeHex(hex);
  if (!norm) throw new TypeError(`Invalid hex color: ${String(hex)}`);
  const n = Number.parseInt(norm.slice(1), 16);
  return { r: (n >> 16) & 0xff, g: (n >> 8) & 0xff, b: n & 0xff };
}

function clampByte(v: number): number {
  if (!Number.isFinite(v)) return 0;
  return Math.min(255, Math.max(0, Math.round(v)));
}

/** `{ r, g, b }` (0..255, clamped & rounded) → `#RRGGBB`. */
export function rgbToHex(rgb: RGB): string {
  const n = (clampByte(rgb.r) << 16) | (clampByte(rgb.g) << 8) | clampByte(rgb.b);
  return `#${n.toString(16).padStart(6, '0').toUpperCase()}`;
}

/** sRGB component 0..1 → linear 0..1. */
export function srgbToLinear(c: number): number {
  return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

/** Linear component → sRGB 0..1 (negative inputs map to 0). */
export function linearToSrgb(c: number): number {
  if (c <= 0) return 0;
  return c <= 0.0031308 ? 12.92 * c : 1.055 * c ** (1 / 2.4) - 0.055;
}

/** Linear sRGB (0..1) → OKLab. */
export function linearRgbToOklab(r: number, g: number, b: number): OKLab {
  const M = OKLAB_M1;
  const N = OKLAB_M2;
  const l = Math.cbrt(M[0] * r + M[1] * g + M[2] * b);
  const m = Math.cbrt(M[3] * r + M[4] * g + M[5] * b);
  const s = Math.cbrt(M[6] * r + M[7] * g + M[8] * b);
  return {
    L: N[0] * l + N[1] * m + N[2] * s,
    a: N[3] * l + N[4] * m + N[5] * s,
    b: N[6] * l + N[7] * m + N[8] * s,
  };
}

/** OKLab → linear sRGB tuple (unclamped; out-of-gamut values may be <0 or >1). */
export function oklabToLinearRgb(L: number, a: number, b: number): [number, number, number] {
  const P = OKLAB_M2_INV;
  const Q = OKLAB_M1_INV;
  const l_ = P[0] * L + P[1] * a + P[2] * b;
  const m_ = P[3] * L + P[4] * a + P[5] * b;
  const s_ = P[6] * L + P[7] * a + P[8] * b;
  const l = l_ * l_ * l_;
  const m = m_ * m_ * m_;
  const s = s_ * s_ * s_;
  return [Q[0] * l + Q[1] * m + Q[2] * s, Q[3] * l + Q[4] * m + Q[5] * s, Q[6] * l + Q[7] * m + Q[8] * s];
}

/** sRGB (0..255) → OKLab. */
export function rgbToOklab(rgb: RGB): OKLab {
  return linearRgbToOklab(srgbToLinear(rgb.r / 255), srgbToLinear(rgb.g / 255), srgbToLinear(rgb.b / 255));
}

/** OKLab → sRGB (0..255, gamut-clamped in linear space, not rounded). */
export function oklabToRgb(lab: OKLab): RGB {
  const [r, g, b] = oklabToLinearRgb(lab.L, lab.a, lab.b);
  const enc = (c: number) => linearToSrgb(Math.min(1, Math.max(0, c))) * 255;
  return { r: enc(r), g: enc(g), b: enc(b) };
}

export function hexToOklab(hex: string): OKLab {
  return rgbToOklab(hexToRgb(hex));
}

export function oklabToHex(lab: OKLab): string {
  return rgbToHex(oklabToRgb(lab));
}

export function oklabToOklch(lab: OKLab): OKLCh {
  const C = Math.hypot(lab.a, lab.b);
  let h = (Math.atan2(lab.b, lab.a) * 180) / Math.PI;
  if (h < 0) h += 360;
  return { L: lab.L, C, h: C < 1e-7 ? 0 : h };
}

export function oklchToOklab(lch: OKLCh): OKLab {
  const rad = (lch.h * Math.PI) / 180;
  return { L: lch.L, a: lch.C * Math.cos(rad), b: lch.C * Math.sin(rad) };
}

/** Perceptual mix of two hex colors in OKLab (`t` = 0 → a, 1 → b). */
export function mixHex(a: string, b: string, t: number): string {
  const A = hexToOklab(a);
  const B = hexToOklab(b);
  const k = Math.min(1, Math.max(0, t));
  return oklabToHex({ L: A.L + (B.L - A.L) * k, a: A.a + (B.a - A.a) * k, b: A.b + (B.b - A.b) * k });
}

/** Shifts OKLab lightness by `delta` (−1..1), keeping hue/chroma. */
export function adjustLightness(hex: string, delta: number): string {
  const lab = hexToOklab(hex);
  return oklabToHex({ ...lab, L: Math.min(1, Math.max(0, lab.L + delta)) });
}

/** Euclidean distance in OKLab (≈ just-noticeable difference ~0.02). */
export function deltaEOK(a: string | OKLab, b: string | OKLab): number {
  const A = typeof a === 'string' ? hexToOklab(a) : a;
  const B = typeof b === 'string' ? hexToOklab(b) : b;
  return Math.hypot(A.L - B.L, A.a - B.a, A.b - B.b);
}

/* ------------------------------------------------------------------------------------------------ */
/* WCAG contrast                                                                                     */
/* ------------------------------------------------------------------------------------------------ */

function toRgb(color: string | RGB): RGB {
  return typeof color === 'string' ? hexToRgb(color) : color;
}

/** WCAG 2.x relative luminance (0 = black, 1 = white). */
export function relativeLuminance(color: string | RGB): number {
  const { r, g, b } = toRgb(color);
  return (
    0.2126 * srgbToLinear(r / 255) + 0.7152 * srgbToLinear(g / 255) + 0.0722 * srgbToLinear(b / 255)
  );
}

/** WCAG contrast ratio, 1..21. */
export function contrastRatio(a: string | RGB, b: string | RGB): number {
  const la = relativeLuminance(a);
  const lb = relativeLuminance(b);
  const [hi, lo] = la >= lb ? [la, lb] : [lb, la];
  return (hi + 0.05) / (lo + 0.05);
}

export function meetsContrast(
  fg: string | RGB,
  bg: string | RGB,
  level: 'AA' | 'AAA' = 'AA',
  largeText = false,
): boolean {
  const ratio = contrastRatio(fg, bg);
  const min = level === 'AAA' ? (largeText ? 4.5 : 7) : largeText ? 3 : 4.5;
  return ratio >= min;
}

/**
 * Text color with the better contrast on `background` (defaults: white or near-black stone-900).
 * Invalid backgrounds fall back to the dark color.
 */
export function readableTextColor(
  background: string,
  options: { light?: string; dark?: string } = {},
): string {
  const light = options.light ?? '#FFFFFF';
  const dark = options.dark ?? '#1C1917';
  if (!isHex(background)) return dark;
  return contrastRatio(light, background) >= contrastRatio(dark, background) ? light : dark;
}

/** `#9F1239`, 0.4 → `rgba(159, 18, 57, 0.4)`. */
export function hexToRgba(hex: string, alpha: number): string {
  const { r, g, b } = hexToRgb(hex);
  const a = Math.min(1, Math.max(0, Number.isFinite(alpha) ? alpha : 1));
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}
