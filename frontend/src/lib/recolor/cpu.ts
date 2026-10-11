/**
 * Canonical instant recolor — CPU implementation of ARCHITECTURE §2.12, matching
 * `backend/app/imaging/recolor.py` (`recolor` / `recolor_many`) within ±2/255.
 *
 * For one layer:
 *   m     = mask/255 · strength                               (per-pixel blend alpha)
 *   lab   = oklab(linear(rgb / 255))                           (of the ORIGINAL image)
 *   Lmean = mean(lab.L) over pixels with mask/255 ≥ 0.5         (none → the layer is a no-op)
 *   (Lt, at, bt) = oklab(linear(target))
 *   L' = clamp(Lt + (lab.L − Lmean) · k, 0, 1);  a' = at;  b' = bt
 *   rec = srgb(clamp(linear_from_oklab(L', a', b'), 0, 1))
 *   out = rgb · (1 − m) + rec · m
 *
 * Several layers are composited in list order on top of each other, but every layer takes its shading
 * (lab.L and Lmean) from the original image, so overlaps do not depend on earlier recolors. Rounding
 * (half up) to uint8 happens once, at the end. Alpha is passed through.
 *
 * Performance (the CPU path must stay "instant", DV-FR-25):
 * - lab.L is computed at most once per pixel and shared between the statistics and every layer through a
 *   lightness cache (`createLightnessCache`; `RecolorRenderer` keeps one per photo, so changing a color
 *   never recomputes it);
 * - for a fixed target, `rec` depends only on L', so each layer samples it into an 8193-entry table and
 *   interpolates linearly (max error 0.07/255 over 300 random targets incl. out-of-gamut ones);
 * - sRGB→linear uses an exact 256-entry table.
 */
import { hexToOklab, linearToSrgb, normalizeHex, OKLAB_M1, OKLAB_M1_INV, OKLAB_M2, OKLAB_M2_INV, srgbToLinear } from '@/lib/color';
import type { ImageDataLike, MaskBuffer, MaskData, RecolorLayer } from './types';

/* ------------------------------------------------------------------------------------------------ */
/* Scalar kernels                                                                                    */
/* ------------------------------------------------------------------------------------------------ */

const SRGB8_TO_LINEAR = new Float64Array(256);
for (let i = 0; i < 256; i++) SRGB8_TO_LINEAR[i] = srgbToLinear(i / 255);

const [m00, m01, m02, m10, m11, m12, m20, m21, m22] = OKLAB_M1;
const [n00, n01, n02] = OKLAB_M2;
const [p00, p01, p02, p10, p11, p12, p20, p21, p22] = OKLAB_M2_INV;
const [q00, q01, q02, q10, q11, q12, q20, q21, q22] = OKLAB_M1_INV;

/** OKLab lightness of an sRGB byte triple. */
export function oklabLightness(r: number, g: number, b: number): number {
  const lr = SRGB8_TO_LINEAR[r & 255] as number;
  const lg = SRGB8_TO_LINEAR[g & 255] as number;
  const lb = SRGB8_TO_LINEAR[b & 255] as number;
  const l = Math.cbrt(m00 * lr + m01 * lg + m02 * lb);
  const m = Math.cbrt(m10 * lr + m11 * lg + m12 * lb);
  const s = Math.cbrt(m20 * lr + m21 * lg + m22 * lb);
  return n00 * l + n01 * m + n02 * s;
}

/** Linear 0..1 → sRGB 0..255 (exact; values are clamped first). */
function linearToSrgb255(c: number): number {
  if (!(c > 0)) return 0;
  if (c >= 1) return 255;
  return linearToSrgb(c) * 255;
}

/** Recolored sRGB (0..255 floats) for OKLab (L2, a, b) → `out[offset..offset+2]`. */
function recolorAt(L2: number, a: number, b: number, out: Float64Array, offset: number): void {
  const l_ = p00 * L2 + p01 * a + p02 * b;
  const m_ = p10 * L2 + p11 * a + p12 * b;
  const s_ = p20 * L2 + p21 * a + p22 * b;
  const l = l_ * l_ * l_;
  const m = m_ * m_ * m_;
  const s = s_ * s_ * s_;
  out[offset] = linearToSrgb255(q00 * l + q01 * m + q02 * s);
  out[offset + 1] = linearToSrgb255(q10 * l + q11 * m + q12 * s);
  out[offset + 2] = linearToSrgb255(q20 * l + q21 * m + q22 * s);
}

/** Samples of the recolored color over L' ∈ [0, 1] for one target chroma (a, b). */
export const RECOLOR_LUT_SIZE = 8192;

function buildRecolorLut(a: number, b: number): Float64Array {
  const lut = new Float64Array((RECOLOR_LUT_SIZE + 1) * 3);
  for (let i = 0; i <= RECOLOR_LUT_SIZE; i++) recolorAt(i / RECOLOR_LUT_SIZE, a, b, lut, i * 3);
  return lut;
}

/* ------------------------------------------------------------------------------------------------ */
/* Lightness cache                                                                                   */
/* ------------------------------------------------------------------------------------------------ */

/**
 * Per-pixel OKLab lightness of one image, filled lazily (`NaN` = not computed yet). Pass the same cache to
 * `computeZoneStats` and `recolorResolved` for the same (unchanged) image so each pixel's lightness is
 * computed at most once.
 */
export function createLightnessCache(pixelCount: number): Float32Array {
  return new Float32Array(pixelCount).fill(Number.NaN);
}

/**
 * Lightness of pixel `p` (RGBA index `i = 4p`), memoized in `cache`. (A color → lightness memo was measured
 * and rejected: 1.4× faster on clean photos but 3× slower on noisy ones, e.g. high-ISO evening venues.)
 */
function lightnessAt(data: Uint8ClampedArray, p: number, cache: Float32Array): number {
  let L = cache[p] as number;
  if (L !== L) {
    const i = p * 4;
    L = oklabLightness(data[i] as number, data[i + 1] as number, data[i + 2] as number);
    cache[p] = L;
  }
  return L;
}

function checkCache(cache: Float32Array | null | undefined, n: number): Float32Array {
  if (!cache) return createLightnessCache(n);
  if (cache.length !== n) throw new RangeError(`Lightness cache has ${cache.length} entries; expected ${n}`);
  return cache;
}

/* ------------------------------------------------------------------------------------------------ */
/* Masks                                                                                             */
/* ------------------------------------------------------------------------------------------------ */

function isTypedBytes(v: unknown): v is Uint8Array | Uint8ClampedArray {
  return v instanceof Uint8Array || v instanceof Uint8ClampedArray;
}

/** Bilinear resample of a single-channel byte buffer. */
export function resampleMask(
  src: Uint8Array | Uint8ClampedArray,
  srcW: number,
  srcH: number,
  dstW: number,
  dstH: number,
): Uint8Array {
  const dst = new Uint8Array(dstW * dstH);
  if (srcW === dstW && srcH === dstH) {
    dst.set(src.subarray(0, dstW * dstH));
    return dst;
  }
  const sx = srcW / dstW;
  const sy = srcH / dstH;
  for (let y = 0; y < dstH; y++) {
    const fy = Math.min(Math.max((y + 0.5) * sy - 0.5, 0), srcH - 1);
    const y0 = Math.floor(fy);
    const y1 = Math.min(y0 + 1, srcH - 1);
    const wy = fy - y0;
    for (let x = 0; x < dstW; x++) {
      const fx = Math.min(Math.max((x + 0.5) * sx - 0.5, 0), srcW - 1);
      const x0 = Math.floor(fx);
      const x1 = Math.min(x0 + 1, srcW - 1);
      const wx = fx - x0;
      const a = (src[y0 * srcW + x0] as number) * (1 - wx) + (src[y0 * srcW + x1] as number) * wx;
      const b = (src[y1 * srcW + x0] as number) * (1 - wx) + (src[y1 * srcW + x1] as number) * wx;
      dst[y * dstW + x] = Math.round(a * (1 - wy) + b * wy);
    }
  }
  return dst;
}

function rgbaToAlpha(data: Uint8Array | Uint8ClampedArray, n: number): Uint8Array {
  const out = new Uint8Array(n);
  for (let p = 0, i = 0; p < n; p++, i += 4) {
    const a = data[i + 3] as number;
    out[p] = a === 255 ? (data[i] as number) : Math.round(((data[i] as number) * a) / 255);
  }
  return out;
}

/**
 * Normalizes any `MaskData` to a single-channel byte mask of exactly `width × height`.
 * RGBA sources use R·A/255 (opaque grayscale PNGs and white-on-transparent overlays both work).
 * Buffers/ImageData of another size are resampled bilinearly; a raw typed array must match exactly.
 */
export function toAlphaMask(mask: MaskData, width: number, height: number): Uint8Array | Uint8ClampedArray {
  const n = width * height;
  if (isTypedBytes(mask)) {
    if (mask.length === n) return mask;
    if (mask.length === n * 4) return rgbaToAlpha(mask, n);
    throw new RangeError(`Mask has ${mask.length} bytes; expected ${n} (or ${n * 4} RGBA) for ${width}×${height}`);
  }
  const buf = mask as MaskBuffer;
  if (!buf || !isTypedBytes(buf.data) || !(buf.width > 0) || !(buf.height > 0)) {
    throw new TypeError('Unsupported mask: expected Uint8Array, ImageData or { data, width, height }');
  }
  const srcN = buf.width * buf.height;
  let single: Uint8Array | Uint8ClampedArray;
  if (buf.data.length === srcN * 4) single = rgbaToAlpha(buf.data, srcN);
  else if (buf.data.length === srcN) single = buf.data;
  else throw new RangeError(`Mask buffer has ${buf.data.length} bytes for ${buf.width}×${buf.height}`);
  if (buf.width === width && buf.height === height) return single;
  return resampleMask(single, buf.width, buf.height, width, height);
}

/** True when at least one mask pixel is ≥ 0.5 (i.e. ≥ 128). */
export function maskHasSelection(mask: Uint8Array | Uint8ClampedArray): boolean {
  for (let p = 0; p < mask.length; p++) if ((mask[p] as number) >= 128) return true;
  return false;
}

/* ------------------------------------------------------------------------------------------------ */
/* Stats                                                                                             */
/* ------------------------------------------------------------------------------------------------ */

function assertImage(image: ImageDataLike): void {
  if (!image || !(image.width > 0) || !(image.height > 0) || image.data.length !== image.width * image.height * 4) {
    throw new RangeError('Invalid image data: expected width × height × 4 RGBA bytes');
  }
}

/**
 * Mean OKLab lightness (Lmean) of the pixels whose mask value is ≥ 0.5 (≥ 128), or `null` when the mask
 * selects nothing (the recolor is then a no-op). Always measure on the original (un-recolored) image.
 * `cache` (see `createLightnessCache`) is read and filled when given.
 */
export function computeZoneStats(image: ImageDataLike, mask: MaskData, cache?: Float32Array | null): number | null {
  assertImage(image);
  const n = image.width * image.height;
  const m = toAlphaMask(mask, image.width, image.height);
  const lightness = checkCache(cache, n);
  const d = image.data;
  let sum = 0;
  let count = 0;
  for (let p = 0; p < n; p++) {
    if ((m[p] as number) >= 128) {
      sum += lightnessAt(d, p, lightness);
      count++;
    }
  }
  return count ? sum / count : null;
}

/** A layer with its target resolved to OKLab and its mask normalized to width × height bytes. */
export interface ResolvedLayer {
  mask: Uint8Array | Uint8ClampedArray;
  Lt: number;
  at: number;
  bt: number;
  strength: number;
  detail: number;
}

/** Resolves a target color + parameters (throws TypeError on an invalid hex / non-finite numbers). */
export function resolveTarget(
  hex: string,
  strength = 1,
  detail = 1,
): Pick<ResolvedLayer, 'Lt' | 'at' | 'bt' | 'strength' | 'detail'> {
  const norm = normalizeHex(hex);
  if (!norm) throw new TypeError(`Invalid recolor color: ${String(hex)}`);
  if (!Number.isFinite(strength)) throw new TypeError('strength must be a finite number');
  if (!Number.isFinite(detail) || detail < 0) throw new TypeError('detail must be a finite number ≥ 0');
  const lab = hexToOklab(norm);
  return { Lt: lab.L, at: lab.a, bt: lab.b, strength: Math.min(1, Math.max(0, strength)), detail };
}

/* ------------------------------------------------------------------------------------------------ */
/* Recolor                                                                                           */
/* ------------------------------------------------------------------------------------------------ */

/** Creates real `ImageData` when available (browsers), else a structural stand-in (tests/workers). */
export function createImageDataLike(data: Uint8ClampedArray, width: number, height: number): ImageDataLike {
  if (typeof ImageData !== 'undefined') {
    try {
      return new ImageData(data as Uint8ClampedArray<ArrayBuffer>, width, height);
    } catch {
      /* fall through (e.g. SharedArrayBuffer-backed data) */
    }
  }
  return { data, width, height };
}

/**
 * Composites resolved layers over `image` (the original). `lmeans[i]` is layer i's mean lightness on the
 * original image; `null` skips the layer. `cache` is the lightness cache of this image (optional). Returns
 * new RGBA bytes.
 */
export function recolorResolved(
  image: ImageDataLike,
  layers: readonly ResolvedLayer[],
  lmeans: ReadonlyArray<number | null>,
  cache?: Float32Array | null,
): Uint8ClampedArray {
  assertImage(image);
  const src = image.data;
  const n = image.width * image.height;
  const out = new Uint8ClampedArray(src);

  // Layers that apply, in compositing order.
  const masks: Uint8Array[] = [];
  const luts: Float64Array[] = [];
  const params: number[] = []; // per layer: Lt, k, lmean, strength/255
  layers.forEach((layer, index) => {
    const lmean = lmeans[index];
    if (lmean === null || lmean === undefined || !Number.isFinite(lmean) || layer.strength <= 0) return;
    if (layer.mask.length !== n) throw new RangeError(`Layer ${index}: mask size does not match the image`);
    const m = layer.mask;
    masks.push(m instanceof Uint8Array ? m : new Uint8Array(m.buffer, m.byteOffset, m.length));
    luts.push(buildRecolorLut(layer.at, layer.bt));
    params.push(layer.Lt, layer.detail, lmean, layer.strength / 255);
  });
  const count = masks.length;
  if (!count) return out;
  const lightness = checkCache(cache, n);
  const size = RECOLOR_LUT_SIZE;
  const last = size * 3;

  // Pixel-major: every layer is blended onto the running color of the pixel, rounded once at the end.
  for (let p = 0; p < n; p++) {
    let r = 0;
    let g = 0;
    let b = 0;
    let L = 0;
    let touched = false;
    for (let li = 0; li < count; li++) {
      const mv = (masks[li] as Uint8Array)[p] as number;
      if (mv === 0) continue;
      if (!touched) {
        const i = p * 4;
        r = src[i] as number;
        g = src[i + 1] as number;
        b = src[i + 2] as number;
        L = lightnessAt(src, p, lightness);
        touched = true;
      }
      const o = li * 4;
      let L2 = (params[o] as number) + (L - (params[o + 2] as number)) * (params[o + 1] as number);
      if (L2 < 0) L2 = 0;
      else if (L2 > 1) L2 = 1;
      const lut = luts[li] as Float64Array;
      const x = L2 * size;
      const i0 = x | 0;
      let rr: number;
      let rg: number;
      let rb: number;
      if (i0 >= size) {
        rr = lut[last] as number;
        rg = lut[last + 1] as number;
        rb = lut[last + 2] as number;
      } else {
        const f = x - i0;
        const j = i0 * 3;
        rr = (lut[j] as number) + ((lut[j + 3] as number) - (lut[j] as number)) * f;
        rg = (lut[j + 1] as number) + ((lut[j + 4] as number) - (lut[j + 1] as number)) * f;
        rb = (lut[j + 2] as number) + ((lut[j + 5] as number) - (lut[j + 2] as number)) * f;
      }
      const m = mv * (params[o + 3] as number);
      const inv = 1 - m;
      r = r * inv + rr * m;
      g = g * inv + rg * m;
      b = b * inv + rb * m;
    }
    if (touched) {
      const i = p * 4;
      out[i] = Math.floor(r + 0.5);
      out[i + 1] = Math.floor(g + 0.5);
      out[i + 2] = Math.floor(b + 0.5);
    }
  }
  return out;
}

/**
 * Recolors `image` with the given zone layers (composited in order) and returns a new image; the input is
 * never modified and alpha is preserved. Layers whose mask selects no pixel (≥ 0.5) or with strength 0
 * leave the image unchanged. All layers are validated first (invalid colors / mask sizes throw before any
 * work), like the backend.
 */
export function recolorImageData(image: ImageDataLike, layers: readonly RecolorLayer[]): ImageDataLike {
  assertImage(image);
  const { width, height } = image;
  const resolved: ResolvedLayer[] = layers.map((layer) => ({
    mask: toAlphaMask(layer.mask, width, height),
    ...resolveTarget(layer.hex, layer.strength ?? 1, layer.detail ?? 1),
  }));
  const cache = createLightnessCache(width * height);
  const lmeans = resolved.map((r, i) => {
    if (r.strength <= 0) return null;
    const given = layers[i]!.lmean;
    return given !== undefined && given !== null && Number.isFinite(given) ? given : computeZoneStats(image, r.mask, cache);
  });
  return createImageDataLike(recolorResolved(image, resolved, lmeans, cache), width, height);
}
