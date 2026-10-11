/** Structural ImageData (works in jsdom/workers where the `ImageData` constructor may be missing). */
export interface ImageDataLike {
  readonly data: Uint8ClampedArray;
  readonly width: number;
  readonly height: number;
}

/** A single-channel mask buffer of `width × height` bytes (0 = outside, 255 = inside), or RGBA bytes. */
export interface MaskBuffer {
  readonly data: Uint8Array | Uint8ClampedArray;
  readonly width: number;
  readonly height: number;
}

/**
 * A zone mask: a single-channel `Uint8Array` of exactly width×height, a `MaskBuffer`, or RGBA image data
 * (per-pixel value = R·A/255, so both opaque grayscale PNGs and white-with-alpha overlays work).
 */
export type MaskData = Uint8Array | Uint8ClampedArray | ImageDataLike | MaskBuffer;

export interface RecolorTarget {
  /** Target color, `#RRGGBB` (or `#RGB`). */
  hex: string;
  /** Blend strength 0..1 (default 1). Multiplies the mask alpha. */
  strength?: number;
  /** Detail factor k (default 1): how much of the original lightness variation is kept. */
  detail?: number;
}

export interface RecolorLayer extends RecolorTarget {
  mask: MaskData;
  /**
   * Precomputed mean OKLab lightness of the zone (see `computeZoneStats`). When omitted it is computed on
   * the ORIGINAL image (pixels with mask ≥ 0.5), exactly like `recolor_many`: every layer takes its shading
   * from the original photo, never from the output of the preceding layers.
   */
  lmean?: number | null;
}

export type RecolorBackend = 'webgl2' | 'cpu';
