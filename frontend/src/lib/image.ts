/**
 * Browser image helpers: loading, downscaling, encoding, mask export and base64 conversion.
 */

export interface LoadImageOptions {
  /**
   * CORS mode. Default: `anonymous` for cross-origin http(s) URLs (so pixels stay readable for canvas/WebGL),
   * unset for same-origin, data: and blob: URLs.
   */
  crossOrigin?: '' | 'anonymous' | 'use-credentials' | null;
  signal?: AbortSignal;
}

function isCrossOrigin(src: string): boolean {
  if (typeof window === 'undefined') return false;
  if (!/^https?:\/\//i.test(src)) return false;
  try {
    return new URL(src).origin !== window.location.origin;
  } catch {
    return false;
  }
}

/**
 * Loads and decodes an image from a URL or Blob/File. Object URLs created for blobs are revoked after
 * decoding (the element stays drawable). Rejects with an Error when the image cannot be decoded (e.g.
 * HEIC outside Safari) or with an AbortError when `signal` aborts.
 */
export function loadImage(src: string | Blob, options: LoadImageOptions = {}): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    if (options.signal?.aborted) {
      reject(new DOMException('Aborted', 'AbortError'));
      return;
    }
    const img = new Image();
    const objectUrl = typeof src === 'string' ? null : URL.createObjectURL(src);
    const url = objectUrl ?? (src as string);
    const crossOrigin = options.crossOrigin !== undefined ? options.crossOrigin : isCrossOrigin(url) ? 'anonymous' : null;
    if (crossOrigin !== null) img.crossOrigin = crossOrigin;
    img.decoding = 'async';

    const cleanup = () => {
      options.signal?.removeEventListener('abort', onAbort);
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
    const onAbort = () => {
      img.onload = null;
      img.onerror = null;
      img.src = '';
      cleanup();
      reject(new DOMException('Aborted', 'AbortError'));
    };
    options.signal?.addEventListener('abort', onAbort, { once: true });

    img.onload = () => {
      const finish = () => {
        cleanup();
        if (!img.naturalWidth || !img.naturalHeight) reject(new Error('Image has no pixels'));
        else resolve(img);
      };
      if (typeof img.decode === 'function') img.decode().then(finish, finish);
      else finish();
    };
    img.onerror = () => {
      cleanup();
      reject(new Error('Image could not be loaded'));
    };
    img.src = url;
  });
}

/** Intrinsic size without keeping the image around. */
export async function getImageSize(src: string | Blob): Promise<{ width: number; height: number }> {
  const img = await loadImage(src);
  return { width: img.naturalWidth, height: img.naturalHeight };
}

type DrawableSource = HTMLImageElement | HTMLCanvasElement | HTMLVideoElement | ImageBitmap | OffscreenCanvas;

function naturalSize(source: DrawableSource): { width: number; height: number } {
  if (typeof HTMLImageElement !== 'undefined' && source instanceof HTMLImageElement) {
    return { width: source.naturalWidth, height: source.naturalHeight };
  }
  if (typeof HTMLVideoElement !== 'undefined' && source instanceof HTMLVideoElement) {
    return { width: source.videoWidth, height: source.videoHeight };
  }
  return { width: (source as { width: number }).width, height: (source as { height: number }).height };
}

function create2d(width: number, height: number): { canvas: HTMLCanvasElement; ctx: CanvasRenderingContext2D } {
  const canvas = document.createElement('canvas');
  canvas.width = Math.max(1, Math.round(width));
  canvas.height = Math.max(1, Math.round(height));
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx) throw new Error('Canvas 2D is not available');
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  return { canvas, ctx };
}

/**
 * Draws `source` into a new canvas whose longest side is at most `maxSide` (never upscales). Large
 * reductions are done in halving steps for better quality.
 */
export function downscaleToCanvas(source: DrawableSource, maxSide: number): HTMLCanvasElement {
  const { width, height } = naturalSize(source);
  if (!width || !height) throw new Error('Source has no pixels');
  const scale = Math.min(1, maxSide / Math.max(width, height));
  const targetW = Math.max(1, Math.round(width * scale));
  const targetH = Math.max(1, Math.round(height * scale));

  let current: CanvasImageSource = source as CanvasImageSource;
  let curW = width;
  let curH = height;
  while (curW / 2 >= targetW && curH / 2 >= targetH) {
    const step = create2d(Math.round(curW / 2), Math.round(curH / 2));
    step.ctx.drawImage(current, 0, 0, step.canvas.width, step.canvas.height);
    current = step.canvas;
    curW = step.canvas.width;
    curH = step.canvas.height;
  }
  const out = create2d(targetW, targetH);
  out.ctx.drawImage(current, 0, 0, targetW, targetH);
  return out.canvas;
}

/** Promise wrapper for canvas encoding (rejects instead of resolving null). */
export function canvasToBlob(
  canvas: HTMLCanvasElement | OffscreenCanvas,
  type = 'image/jpeg',
  quality = 0.9,
): Promise<Blob> {
  if (typeof OffscreenCanvas !== 'undefined' && canvas instanceof OffscreenCanvas) {
    return canvas.convertToBlob({ type, quality });
  }
  return new Promise((resolve, reject) => {
    (canvas as HTMLCanvasElement).toBlob(
      (blob) => (blob ? resolve(blob) : reject(new Error('Canvas could not be encoded'))),
      type,
      quality,
    );
  });
}

export interface MaskExportOptions {
  /** Output size (defaults to the canvas size, e.g. pass the photo's width/height). */
  width?: number;
  height?: number;
  /** Values ≥ threshold (0..255) become white (default 128, like the backend's `load_mask`). */
  threshold?: number;
  /**
   * Which channel holds the mask: `alpha` (painted strokes on a transparent canvas), `luminance`
   * (opaque white-on-black) or `auto` (alpha if any pixel is not fully opaque). Default `auto`.
   */
  channel?: 'alpha' | 'luminance' | 'auto';
  invert?: boolean;
}

/**
 * Converts a mask canvas into the binary grayscale PNG the backend expects (white = selected,
 * black = not selected, fully opaque), optionally resized to the photo resolution.
 */
export async function maskCanvasToPngBlob(canvas: HTMLCanvasElement, options: MaskExportOptions = {}): Promise<Blob> {
  const width = Math.round(options.width ?? canvas.width);
  const height = Math.round(options.height ?? canvas.height);
  if (!width || !height) throw new Error('Mask has no pixels');
  const { canvas: out, ctx } = create2d(width, height);
  ctx.clearRect(0, 0, width, height);
  ctx.drawImage(canvas, 0, 0, width, height);
  const img = ctx.getImageData(0, 0, width, height);
  const d = img.data;
  let channel = options.channel ?? 'auto';
  if (channel === 'auto') {
    channel = 'luminance';
    for (let i = 3; i < d.length; i += 4) {
      if ((d[i] as number) < 255) {
        channel = 'alpha';
        break;
      }
    }
  }
  const threshold = options.threshold ?? 128;
  for (let i = 0; i < d.length; i += 4) {
    const v =
      channel === 'alpha'
        ? (d[i + 3] as number)
        : 0.2126 * (d[i] as number) + 0.7152 * (d[i + 1] as number) + 0.0722 * (d[i + 2] as number);
    let on = v >= threshold;
    if (options.invert) on = !on;
    const c = on ? 255 : 0;
    d[i] = c;
    d[i + 1] = c;
    d[i + 2] = c;
    d[i + 3] = 255;
  }
  ctx.putImageData(img, 0, 0);
  return canvasToBlob(out, 'image/png');
}

/** Reads pixels of any drawable source at its natural size (or fitted into `maxSide`). */
export function imageDataFromSource(source: DrawableSource, maxSide?: number): ImageData {
  const canvas = maxSide ? downscaleToCanvas(source, maxSide) : null;
  const { width, height } = canvas ?? naturalSize(source);
  const { ctx } = create2d(width, height);
  ctx.drawImage((canvas ?? source) as CanvasImageSource, 0, 0, width, height);
  return ctx.getImageData(0, 0, width, height);
}

export function readFileAsDataURL(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result ?? ''));
    reader.onerror = () => reject(reader.error ?? new Error('File could not be read'));
    reader.onabort = () => reject(new DOMException('Aborted', 'AbortError'));
    reader.readAsDataURL(file);
  });
}

/** Base64 payload of a Blob without the `data:…;base64,` prefix (e.g. for `mask_png_b64`). */
export async function blobToBase64(blob: Blob): Promise<string> {
  const dataUrl = await readFileAsDataURL(blob);
  const comma = dataUrl.indexOf(',');
  return comma >= 0 ? dataUrl.slice(comma + 1) : dataUrl;
}

/** Decodes base64 (with or without a data-URL prefix) into a Blob. */
export function base64ToBlob(base64: string, type = 'application/octet-stream'): Blob {
  let payload = base64.trim();
  let mime = type;
  const m = /^data:([^;,]+)?(;base64)?,/.exec(payload);
  if (m) {
    mime = m[1] || type;
    payload = payload.slice(m[0].length);
  }
  const binary = atob(payload.replace(/\s/g, ''));
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
  return new Blob([bytes], { type: mime });
}

/** HEIC/HEIF photos (iPhone) — accepted by the backend but not previewable outside Safari. */
export function isHeic(file: Pick<File, 'name' | 'type'>): boolean {
  return /image\/hei[cf]/i.test(file.type) || /\.hei[cf]$/i.test(file.name);
}
