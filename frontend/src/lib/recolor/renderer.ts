/**
 * RecolorRenderer: real-time zone recolor (DV-FR-25 instant recolor, DV-FR-43 live camera recolor).
 *
 * WebGL2 path: the photo/video frame and one R8 mask texture per zone are uploaded once; changing a color
 * or strength only updates uniforms, so a 2048-px frame re-renders in ~1–2 ms on the GPU. Up to 8 zones
 * are applied per pass; more zones use extra ping-pong passes. Zone statistics (Lmean) are measured on the
 * CPU from the exact working pixels (photos) or from a small periodic frame snapshot (video).
 *
 * CPU path (no WebGL2, or `forceCpu`): the same formula (`recolorResolved`) drawn into a 2D canvas.
 *
 * Semantics match the backend's `recolor_many` (§2.12): zones are composited in order, each taking its
 * shading from the original image.
 *
 * Context loss: the renderer keeps CPU copies of the image and masks; while the context is lost `render()`
 * is a no-op and `toBlob()`/`getImageData()` fall back to the CPU; on restore GPU resources are rebuilt
 * and the frame is re-rendered.
 *
 *   const r = new RecolorRenderer({ canvas });
 *   r.setImage(img);                              // HTMLImageElement | HTMLCanvasElement | ImageBitmap | video | ImageData
 *   r.setZoneMask('zone-1', maskImg);             // any image-like source or a Uint8Array/MaskBuffer
 *   r.setRecolor('zone-1', { hex: '#B3001B', strength: 1 });
 *   r.render();
 *   const blob = await r.toBlob('image/jpeg', 0.92);
 */
import { LOG_EVENT, LOG_THROTTLE_MS, logger } from '@/lib/logger';
import {
  computeZoneStats,
  createImageDataLike,
  createLightnessCache,
  recolorResolved,
  resampleMask,
  resolveTarget,
  toAlphaMask,
  type ResolvedLayer,
} from './cpu';
import { FRAGMENT_SHADER, INPUT_TEXTURE_UNIT, MAX_ZONES_PER_PASS, VERTEX_SHADER } from './shaders';
import type { ImageDataLike, MaskBuffer, MaskData, RecolorBackend, RecolorTarget } from './types';

export type RecolorImageSource =
  | HTMLImageElement
  | HTMLVideoElement
  | HTMLCanvasElement
  | ImageBitmap
  | OffscreenCanvas
  | ImageDataLike;

export type RecolorMaskSource = Exclude<RecolorImageSource, HTMLVideoElement> | MaskData;

export type RecolorRendererState = RecolorBackend | 'lost';

export interface RecolorRendererOptions {
  /** Output canvas. A detached canvas is created when omitted (use `toBlob`/`getImageData`). */
  canvas?: HTMLCanvasElement;
  /** Longest side of the working resolution (default 2048). Larger sources are downscaled. */
  maxSide?: number;
  /** Skip WebGL2 and use the CPU path. */
  forceCpu?: boolean;
  /** Keep the WebGL drawing buffer after compositing (needed only to read pixels outside `render()`). */
  preserveDrawingBuffer?: boolean;
  /** For video sources: how often zone statistics are re-measured (default 250 ms). */
  videoStatsIntervalMs?: number;
  /** Long side of the frame snapshot used for video statistics (default 256). */
  videoStatsSide?: number;
  /** Called when the backend state changes (`webgl2` → `lost` → `webgl2`). */
  onStateChange?: (state: RecolorRendererState) => void;
}

export interface ZoneRecolor extends RecolorTarget {
  zoneId: string;
}

type ResolvedTarget = RecolorTarget & ReturnType<typeof resolveTarget>;

interface ZoneState {
  id: string;
  mask: Uint8Array | null;
  maskVersion: number;
  smallMask: Uint8Array | null;
  smallMaskVersion: number;
  texture: WebGLTexture | null;
  textureVersion: number;
  target: ResolvedTarget | null;
  /** undefined → measured automatically. */
  statsOverride: number | null | undefined;
  stats: number | null;
  statsKey: string;
}

interface GLResources {
  program: WebGLProgram;
  vao: WebGLVertexArrayObject;
  buffer: WebGLBuffer;
  imageTex: WebGLTexture;
  emptyMask: WebGLTexture;
  uniforms: {
    count: WebGLUniformLocation | null;
    target: WebGLUniformLocation | null;
    params: WebGLUniformLocation | null;
    flip: WebGLUniformLocation | null;
  };
  pingPong: Array<{ tex: WebGLTexture; fbo: WebGLFramebuffer; w: number; h: number }>;
  imageTexVersion: number;
  maxTextureSize: number;
}

function isVideo(source: unknown): source is HTMLVideoElement {
  return typeof HTMLVideoElement !== 'undefined' && source instanceof HTMLVideoElement;
}

/** ImageData or a structural `{ data: Uint8ClampedArray, width, height }` (canvases/images have no `data`). */
function isImageDataLike(source: unknown): source is ImageDataLike {
  const s = source as ImageDataLike;
  return !!s && typeof s === 'object' && s.data instanceof Uint8ClampedArray && typeof s.width === 'number' && typeof s.height === 'number';
}

function isMaskData(source: unknown): source is MaskData {
  if (source instanceof Uint8Array || source instanceof Uint8ClampedArray) return true;
  const s = source as MaskBuffer;
  return (
    !!s &&
    typeof s === 'object' &&
    (s.data instanceof Uint8Array || s.data instanceof Uint8ClampedArray) &&
    typeof s.width === 'number' &&
    typeof s.height === 'number'
  );
}

/** Intrinsic pixel size of an image-like source (0×0 when not decoded/ready yet). */
export function sourceSize(source: RecolorImageSource): { width: number; height: number } {
  if (typeof HTMLImageElement !== 'undefined' && source instanceof HTMLImageElement) {
    return { width: source.naturalWidth, height: source.naturalHeight };
  }
  if (isVideo(source)) return { width: source.videoWidth, height: source.videoHeight };
  const s = source as { width: number; height: number };
  return { width: Math.max(0, Math.floor(s.width || 0)), height: Math.max(0, Math.floor(s.height || 0)) };
}

/** Fits (w, h) inside a square of `maxSide`, keeping aspect ratio (never upscales). */
export function fitSize(width: number, height: number, maxSide: number): { width: number; height: number } {
  if (width <= 0 || height <= 0) return { width: 0, height: 0 };
  const scale = Math.min(1, maxSide / Math.max(width, height));
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

type Ctx2D = CanvasRenderingContext2D | OffscreenCanvasRenderingContext2D;

function createScratchCanvas(width: number, height: number): { canvas: HTMLCanvasElement | OffscreenCanvas; ctx: Ctx2D } {
  let canvas: HTMLCanvasElement | OffscreenCanvas;
  if (typeof OffscreenCanvas !== 'undefined') canvas = new OffscreenCanvas(width, height);
  else canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d', { willReadFrequently: true }) as Ctx2D | null;
  if (!ctx) throw new Error('Canvas 2D is not available in this browser');
  return { canvas, ctx };
}

/** Draws any image-like source into RGBA pixels of the given size. */
function rasterize(source: RecolorImageSource, width: number, height: number): ImageDataLike {
  if (isImageDataLike(source) && source.width === width && source.height === height) {
    return { data: new Uint8ClampedArray(source.data), width, height };
  }
  const { ctx } = createScratchCanvas(width, height);
  ctx.imageSmoothingEnabled = true;
  ctx.imageSmoothingQuality = 'high';
  if (isImageDataLike(source)) {
    const tmp = createScratchCanvas(source.width, source.height);
    tmp.ctx.putImageData(createImageDataLike(source.data, source.width, source.height) as ImageData, 0, 0);
    ctx.drawImage(tmp.canvas, 0, 0, width, height);
  } else {
    ctx.drawImage(source as CanvasImageSource, 0, 0, width, height);
  }
  const img = ctx.getImageData(0, 0, width, height); // SecurityError for tainted (non-CORS cross-origin) sources
  return { data: img.data, width, height };
}

function canvasToBlob(canvas: HTMLCanvasElement | OffscreenCanvas, type: string, quality?: number): Promise<Blob> {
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

let webgl2Support: boolean | null = null;

export class RecolorRenderer {
  readonly canvas: HTMLCanvasElement;
  /** True when the renderer created its canvas (then dispose() may force-release the GPU context). */
  private readonly ownsCanvas: boolean;
  private readonly options: Required<Omit<RecolorRendererOptions, 'canvas' | 'onStateChange'>> &
    Pick<RecolorRendererOptions, 'onStateChange'>;
  private gl: WebGL2RenderingContext | null = null;
  private ctx2d: CanvasRenderingContext2D | null = null;
  private res: GLResources | null = null;
  private lost = false;
  private disposed = false;

  private source: RecolorImageSource | null = null;
  private video = false;
  private width = 0;
  private height = 0;
  private base: ImageDataLike | null = null;
  /** OKLab lightness of `base` (filled lazily; shared by statistics and CPU renders of this photo). */
  private lightness: Float32Array | null = null;
  private imageVersion = 0;
  private lastVideoStatsAt = -Infinity;

  private zones = new Map<string, ZoneState>();
  private order: string[] = [];
  private cpuDirty = true;

  private readonly onLost = (event: Event) => {
    event.preventDefault(); // allow the browser to restore the context
    this.lost = true;
    this.res = null;
    this.options.onStateChange?.('lost');
  };

  private readonly onRestored = () => {
    if (this.disposed || !this.gl) return;
    try {
      this.res = this.createResources(this.gl);
      for (const zone of this.zones.values()) {
        zone.texture = null;
        zone.textureVersion = -1;
      }
      this.lost = false;
      this.options.onStateChange?.('webgl2');
      if (this.source) this.render();
    } catch (err) {
      logger.error(LOG_EVENT.RECOLOR_CONTEXT_RESTORE_FAILED, { err });
    }
  };

  /** Whether this browser can create a WebGL2 context (cached). */
  static isWebGL2Supported(): boolean {
    if (webgl2Support !== null) return webgl2Support;
    try {
      if (typeof document === 'undefined') return (webgl2Support = false);
      const c = document.createElement('canvas');
      const gl = c.getContext('webgl2');
      webgl2Support = !!gl;
      gl?.getExtension('WEBGL_lose_context')?.loseContext();
    } catch {
      webgl2Support = false;
    }
    return webgl2Support;
  }

  constructor(options: RecolorRendererOptions = {}) {
    this.options = {
      maxSide: Math.max(16, Math.floor(options.maxSide ?? 2048)),
      forceCpu: options.forceCpu ?? false,
      preserveDrawingBuffer: options.preserveDrawingBuffer ?? false,
      videoStatsIntervalMs: Math.max(0, options.videoStatsIntervalMs ?? 250),
      videoStatsSide: Math.max(32, Math.floor(options.videoStatsSide ?? 256)),
      onStateChange: options.onStateChange,
    };
    this.ownsCanvas = !options.canvas;
    this.canvas = options.canvas ?? document.createElement('canvas');

    if (!this.options.forceCpu) {
      try {
        this.gl = this.canvas.getContext('webgl2', {
          alpha: true,
          premultipliedAlpha: false,
          antialias: false,
          depth: false,
          stencil: false,
          preserveDrawingBuffer: this.options.preserveDrawingBuffer,
          powerPreference: 'high-performance',
        });
      } catch {
        this.gl = null;
      }
    }
    if (this.gl) {
      try {
        this.res = this.createResources(this.gl);
        this.canvas.addEventListener('webglcontextlost', this.onLost, false);
        this.canvas.addEventListener('webglcontextrestored', this.onRestored, false);
      } catch (err) {
        logger.warn(LOG_EVENT.RECOLOR_WEBGL_INIT_FAILED, { err }, { throttleMs: LOG_THROTTLE_MS });
        if (this.ownsCanvas) this.gl.getExtension('WEBGL_lose_context')?.loseContext();
        this.gl = null;
        this.res = null;
      }
    }
    if (!this.gl) {
      this.ctx2d = this.canvas.getContext('2d', { willReadFrequently: true });
      if (!this.ctx2d) {
        throw new Error('Neither WebGL2 nor Canvas 2D is available (does the canvas already have another context?)');
      }
    }
  }

  /** `webgl2` or `cpu`. */
  get backend(): RecolorBackend {
    return this.gl ? 'webgl2' : 'cpu';
  }

  get state(): RecolorRendererState {
    return this.lost ? 'lost' : this.backend;
  }

  get isContextLost(): boolean {
    return this.lost;
  }

  /** Working resolution (canvas backing size). 0×0 until an image is set. */
  get size(): { width: number; height: number } {
    return { width: this.width, height: this.height };
  }

  /* ---------------------------------------------------------------------------------------------- */
  /* Inputs                                                                                          */
  /* ---------------------------------------------------------------------------------------------- */

  /**
   * Sets the photo (or live video) to recolor. Images must be decoded (e.g. via `loadImage`); videos may
   * start at 0×0 and are sized on the first frame. Cross-origin sources must be CORS-enabled.
   * Zone masks are kept when the new image has the same working size.
   */
  setImage(source: RecolorImageSource): void {
    this.assertAlive();
    const video = isVideo(source);
    if (!video) {
      const natural = sourceSize(source);
      if (!natural.width || !natural.height) throw new Error('Image is not loaded yet (0×0)');
      const { width, height } = fitSize(natural.width, natural.height, this.maxWorkingSide());
      const pixels = rasterize(source, width, height); // may throw (tainted canvas) before any state change
      this.resize(width, height);
      this.base = pixels;
    } else {
      this.base = null;
    }
    this.lightness = null;
    this.source = source;
    this.video = video;
    this.imageVersion += 1;
    this.lastVideoStatsAt = -Infinity;
    this.cpuDirty = true;
    if (video) this.syncVideoSize();
  }

  /**
   * Sets (or with `null` removes) the mask of a zone. Masks of another resolution are resampled to the
   * working size; raw `Uint8Array` masks must already be width×height of `size`.
   */
  setZoneMask(zoneId: string, source: RecolorMaskSource | null): void {
    this.assertAlive();
    const zone = this.zone(zoneId);
    if (source === null) {
      zone.mask = null;
    } else {
      if (!this.width || !this.height) throw new Error('Call setImage() (and wait for a video frame) before setZoneMask()');
      zone.mask = this.maskFromSource(source);
    }
    zone.maskVersion += 1;
    zone.smallMask = null;
    zone.stats = null;
    zone.statsKey = '';
    this.cpuDirty = true;
  }

  /** Sets the recolor of a zone (appended to the application order) or clears it with `null`. */
  setRecolor(zoneId: string, target: RecolorTarget | null): void {
    this.assertAlive();
    if (!target) {
      const zone = this.zones.get(zoneId);
      if (zone) zone.target = null;
      this.order = this.order.filter((id) => id !== zoneId);
    } else {
      const resolved = resolveTarget(target.hex, target.strength ?? 1, target.detail ?? 1);
      const zone = this.zone(zoneId);
      zone.target = { ...target, ...resolved };
      if (!this.order.includes(zoneId)) this.order.push(zoneId);
    }
    this.cpuDirty = true;
  }

  /** Replaces all recolors at once; the list order is the compositing order (like Scene.data.recolors). */
  setRecolors(list: readonly ZoneRecolor[]): void {
    this.assertAlive();
    const resolved = list.map((r) => ({ r, t: resolveTarget(r.hex, r.strength ?? 1, r.detail ?? 1) })); // validate first
    for (const zone of this.zones.values()) zone.target = null;
    this.order = [];
    for (const { r, t } of resolved) {
      const zone = this.zone(r.zoneId);
      zone.target = { hex: r.hex, ...t };
      if (!this.order.includes(r.zoneId)) this.order.push(r.zoneId);
    }
    this.cpuDirty = true;
  }

  /** Overrides the measured Lmean of a zone (`undefined` restores automatic measurement). */
  setZoneStats(zoneId: string, lmean: number | null | undefined): void {
    const zone = this.zone(zoneId);
    zone.statsOverride = lmean === undefined ? undefined : lmean !== null && Number.isFinite(lmean) ? lmean : null;
    zone.statsKey = '';
    this.cpuDirty = true;
  }

  /** Current Lmean of a zone (measuring it if needed), or null when its mask selects nothing. */
  getZoneStats(zoneId: string): number | null {
    const zone = this.zones.get(zoneId);
    if (!zone?.mask) return null;
    if (zone.statsOverride !== undefined) return zone.statsOverride;
    if (this.video) return zone.stats;
    if (!this.base) return null;
    this.measure(zone);
    return zone.stats;
  }

  removeZone(zoneId: string): void {
    const zone = this.zones.get(zoneId);
    if (!zone) return;
    if (zone.texture && this.gl && !this.lost) this.gl.deleteTexture(zone.texture);
    this.zones.delete(zoneId);
    this.order = this.order.filter((id) => id !== zoneId);
    this.cpuDirty = true;
  }

  clearZones(): void {
    for (const id of Array.from(this.zones.keys())) this.removeZone(id);
  }

  /* ---------------------------------------------------------------------------------------------- */
  /* Output                                                                                          */
  /* ---------------------------------------------------------------------------------------------- */

  /** Renders the current state to the canvas. Cheap when only colors/strengths changed. */
  render(): void {
    if (this.disposed || !this.source || this.lost) return;
    if (this.video && !this.syncVideoSize()) return; // no video frame yet
    if (!this.width || !this.height) return;
    this.ensureStats();
    if (this.gl && this.res) this.renderGL(this.gl, this.res);
    else if (this.ctx2d) this.renderCPU(this.ctx2d);
  }

  /** Renders and encodes the result (PNG by default). Works while the GPU context is lost (CPU path). */
  async toBlob(type = 'image/png', quality?: number): Promise<Blob> {
    this.assertAlive();
    if (!this.source || !this.width || !this.height) throw new Error('No image to export');
    if (this.lost) {
      const pixels = this.renderPixelsCPU();
      const { canvas, ctx } = createScratchCanvas(this.width, this.height);
      ctx.putImageData(createImageDataLike(pixels.data, this.width, this.height) as ImageData, 0, 0);
      return canvasToBlob(canvas, type, quality);
    }
    this.render(); // the drawing buffer stays valid until this task yields
    return canvasToBlob(this.canvas, type, quality);
  }

  /** Renders and returns the recolored pixels (RGBA, top row first). */
  getImageData(): ImageDataLike {
    this.assertAlive();
    if (!this.source || !this.width || !this.height) throw new Error('No image to read');
    if (this.lost) return this.renderPixelsCPU();
    this.render();
    if (this.gl && this.res) {
      const gl = this.gl;
      const { width, height } = this;
      const raw = new Uint8Array(width * height * 4);
      gl.bindFramebuffer(gl.FRAMEBUFFER, null);
      gl.readPixels(0, 0, width, height, gl.RGBA, gl.UNSIGNED_BYTE, raw);
      const out = new Uint8ClampedArray(raw.length);
      const row = width * 4;
      for (let y = 0; y < height; y++) out.set(raw.subarray((height - 1 - y) * row, (height - y) * row), y * row);
      return createImageDataLike(out, width, height);
    }
    const img = this.ctx2d!.getImageData(0, 0, this.width, this.height);
    return { data: img.data, width: img.width, height: img.height };
  }

  /** Releases GPU memory and listeners. The renderer cannot be used afterwards. */
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.canvas.removeEventListener('webglcontextlost', this.onLost, false);
    this.canvas.removeEventListener('webglcontextrestored', this.onRestored, false);
    const gl = this.gl;
    if (gl && this.res && !this.lost) {
      for (const zone of this.zones.values()) if (zone.texture) gl.deleteTexture(zone.texture);
      for (const p of this.res.pingPong) {
        gl.deleteFramebuffer(p.fbo);
        gl.deleteTexture(p.tex);
      }
      gl.deleteTexture(this.res.imageTex);
      gl.deleteTexture(this.res.emptyMask);
      gl.deleteBuffer(this.res.buffer);
      gl.deleteVertexArray(this.res.vao);
      gl.deleteProgram(this.res.program);
    }
    // A caller-owned canvas may get a new renderer (React StrictMode re-mounts): getContext() would then
    // return this same context object, so only force-release contexts of canvases we created.
    if (this.ownsCanvas) gl?.getExtension('WEBGL_lose_context')?.loseContext();
    this.zones.clear();
    this.res = null;
    this.base = null;
    this.lightness = null;
    this.source = null;
  }

  /* ---------------------------------------------------------------------------------------------- */
  /* Internals                                                                                       */
  /* ---------------------------------------------------------------------------------------------- */

  private assertAlive(): void {
    if (this.disposed) throw new Error('RecolorRenderer has been disposed');
  }

  private maxWorkingSide(): number {
    return Math.min(this.options.maxSide, this.res?.maxTextureSize ?? this.options.maxSide);
  }

  private zone(id: string): ZoneState {
    let z = this.zones.get(id);
    if (!z) {
      z = {
        id,
        mask: null,
        maskVersion: 0,
        smallMask: null,
        smallMaskVersion: -1,
        texture: null,
        textureVersion: -1,
        target: null,
        statsOverride: undefined,
        stats: null,
        statsKey: '',
      };
      this.zones.set(id, z);
    }
    return z;
  }

  private resize(width: number, height: number): void {
    if (this.width === width && this.height === height) return;
    this.width = width;
    this.height = height;
    this.canvas.width = width;
    this.canvas.height = height;
    // Masks were sized for the previous resolution.
    for (const zone of this.zones.values()) {
      if (zone.mask && zone.mask.length !== width * height) {
        zone.mask = null;
        zone.maskVersion += 1;
        zone.smallMask = null;
        zone.statsKey = '';
      }
    }
  }

  /** Updates the working size from the video; returns false while the video has no frame yet. */
  private syncVideoSize(): boolean {
    const v = this.source as HTMLVideoElement;
    if (!v || v.readyState < 2 || !v.videoWidth || !v.videoHeight) return false;
    const { width, height } = fitSize(v.videoWidth, v.videoHeight, this.maxWorkingSide());
    this.resize(width, height);
    return true;
  }

  private maskFromSource(source: RecolorMaskSource): Uint8Array {
    const { width, height } = this;
    let mask: Uint8Array | Uint8ClampedArray;
    if (isMaskData(source) || isImageDataLike(source)) {
      mask = toAlphaMask(source as MaskData, width, height);
    } else {
      const natural = sourceSize(source as RecolorImageSource);
      if (!natural.width || !natural.height) throw new Error('Mask image is not loaded yet (0×0)');
      mask = toAlphaMask(rasterize(source as RecolorImageSource, width, height), width, height);
    }
    // Always keep a private copy: callers may reuse/mutate their buffer (e.g. per video frame).
    return new Uint8Array(mask);
  }

  /** Zones that will be applied, in order (mask + target + strength > 0). */
  private orderedZones(): ZoneState[] {
    const out: ZoneState[] = [];
    for (const id of this.order) {
      const z = this.zones.get(id);
      if (z && z.mask && z.target && z.target.strength > 0) out.push(z);
    }
    return out;
  }

  private toResolved(z: ZoneState, mask: Uint8Array): ResolvedLayer {
    const t = z.target!;
    return { mask, Lt: t.Lt, at: t.at, bt: t.bt, strength: t.strength, detail: t.detail };
  }

  /** Measures a zone on the original working pixels (photos), cached per image/mask version. */
  private measure(z: ZoneState): void {
    if (z.statsOverride !== undefined) {
      z.stats = z.statsOverride;
      return;
    }
    const key = `${this.imageVersion}:${z.maskVersion}`;
    if (key === z.statsKey || !this.base || !z.mask) return;
    z.stats = computeZoneStats(this.base, z.mask, this.baseLightness());
    z.statsKey = key;
    this.cpuDirty = true;
  }

  private ensureStats(): void {
    const zones = this.orderedZones();
    if (!zones.length) return;
    if (this.video) this.ensureVideoStats(zones);
    else for (const z of zones) this.measure(z);
  }

  /** Video: re-measure on a small snapshot at most every `videoStatsIntervalMs` (immediately for new masks). */
  private ensureVideoStats(zones: ZoneState[]): void {
    const now = typeof performance !== 'undefined' ? performance.now() : Date.now();
    const needsFirst = zones.some((z) => z.statsKey === '' && z.statsOverride === undefined);
    if (!needsFirst && now - this.lastVideoStatsAt < this.options.videoStatsIntervalMs) return;
    this.lastVideoStatsAt = now;
    const small = fitSize(this.width, this.height, this.options.videoStatsSide);
    let frame: ImageDataLike;
    try {
      frame = rasterize(this.source as RecolorImageSource, small.width, small.height);
    } catch (err) {
      logger.warn(LOG_EVENT.RECOLOR_VIDEO_SAMPLE_FAILED, { err }, { throttleMs: LOG_THROTTLE_MS });
      return;
    }
    for (const z of zones) {
      if (z.statsOverride !== undefined) {
        z.stats = z.statsOverride;
        continue;
      }
      if (!z.smallMask || z.smallMaskVersion !== z.maskVersion || z.smallMask.length !== small.width * small.height) {
        z.smallMask = resampleMask(z.mask!, this.width, this.height, small.width, small.height);
        z.smallMaskVersion = z.maskVersion;
      }
      z.stats = computeZoneStats(frame, z.smallMask);
      z.statsKey = `video:${this.imageVersion}:${z.maskVersion}`;
    }
    this.cpuDirty = true;
  }

  /** Lightness cache of the current photo (null for video: every frame has new pixels). */
  private baseLightness(): Float32Array | null {
    if (this.video || !this.base) return null;
    const n = this.base.width * this.base.height;
    if (!this.lightness || this.lightness.length !== n) this.lightness = createLightnessCache(n);
    return this.lightness;
  }

  /** CPU rendering of the current state (CPU backend, and while the GPU context is lost). */
  private renderPixelsCPU(): ImageDataLike {
    const pixels: ImageDataLike = this.video
      ? rasterize(this.source as RecolorImageSource, this.width, this.height)
      : this.base!;
    this.ensureStats();
    const zones = this.orderedZones();
    const data = recolorResolved(
      pixels,
      zones.map((z) => this.toResolved(z, z.mask!)),
      zones.map((z) => z.stats),
      this.baseLightness(), // photos: each pixel's lightness is computed once, not on every color change
    );
    return createImageDataLike(data, this.width, this.height);
  }

  private renderCPU(ctx: CanvasRenderingContext2D): void {
    if (!this.video && !this.cpuDirty) return;
    const pixels = this.renderPixelsCPU();
    ctx.putImageData(pixels as ImageData, 0, 0);
    this.cpuDirty = false;
  }

  private createResources(gl: WebGL2RenderingContext): GLResources {
    const compile = (type: number, src: string) => {
      const sh = gl.createShader(type);
      if (!sh) throw new Error('createShader failed');
      gl.shaderSource(sh, src);
      gl.compileShader(sh);
      if (!gl.getShaderParameter(sh, gl.COMPILE_STATUS) && !gl.isContextLost()) {
        const log = gl.getShaderInfoLog(sh);
        gl.deleteShader(sh);
        throw new Error(`Shader compile error: ${log ?? 'unknown'}`);
      }
      return sh;
    };
    const vs = compile(gl.VERTEX_SHADER, VERTEX_SHADER);
    const fs = compile(gl.FRAGMENT_SHADER, FRAGMENT_SHADER);
    const program = gl.createProgram();
    if (!program) throw new Error('createProgram failed');
    gl.attachShader(program, vs);
    gl.attachShader(program, fs);
    gl.bindAttribLocation(program, 0, 'a_pos');
    gl.linkProgram(program);
    gl.deleteShader(vs);
    gl.deleteShader(fs);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS) && !gl.isContextLost()) {
      const log = gl.getProgramInfoLog(program);
      gl.deleteProgram(program);
      throw new Error(`Program link error: ${log ?? 'unknown'}`);
    }

    const vao = gl.createVertexArray();
    const buffer = gl.createBuffer();
    if (!vao || !buffer) throw new Error('Vertex buffer allocation failed');
    gl.bindVertexArray(vao);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    // One oversized triangle covering the viewport.
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 3, -1, -1, 3]), gl.STATIC_DRAW);
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
    gl.bindVertexArray(null);

    const makeTex = () => {
      const tex = gl.createTexture();
      if (!tex) throw new Error('createTexture failed');
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      return tex;
    };
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);
    const imageTex = makeTex();
    const emptyMask = makeTex();
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, 1, 1, 0, gl.RED, gl.UNSIGNED_BYTE, new Uint8Array([0]));

    gl.useProgram(program);
    gl.uniform1i(gl.getUniformLocation(program, 'u_image'), 0);
    gl.uniform1i(gl.getUniformLocation(program, 'u_input'), INPUT_TEXTURE_UNIT);
    for (let i = 0; i < MAX_ZONES_PER_PASS; i++) gl.uniform1i(gl.getUniformLocation(program, `u_mask${i}`), i + 1);

    return {
      program,
      vao,
      buffer,
      imageTex,
      emptyMask,
      uniforms: {
        count: gl.getUniformLocation(program, 'u_count'),
        target: gl.getUniformLocation(program, 'u_target'),
        params: gl.getUniformLocation(program, 'u_params'),
        flip: gl.getUniformLocation(program, 'u_flip'),
      },
      pingPong: [],
      imageTexVersion: -1,
      maxTextureSize: Number(gl.getParameter(gl.MAX_TEXTURE_SIZE)) || 4096,
    };
  }

  private ensurePingPong(gl: WebGL2RenderingContext, res: GLResources): void {
    if (res.pingPong.length === 2 && res.pingPong[0]!.w === this.width && res.pingPong[0]!.h === this.height) return;
    for (const p of res.pingPong) {
      gl.deleteFramebuffer(p.fbo);
      gl.deleteTexture(p.tex);
    }
    res.pingPong = [0, 1].map(() => {
      const tex = gl.createTexture();
      const fbo = gl.createFramebuffer();
      if (!tex || !fbo) throw new Error('Framebuffer allocation failed');
      gl.bindTexture(gl.TEXTURE_2D, tex);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.NEAREST);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, this.width, this.height, 0, gl.RGBA, gl.UNSIGNED_BYTE, null);
      gl.bindFramebuffer(gl.FRAMEBUFFER, fbo);
      gl.framebufferTexture2D(gl.FRAMEBUFFER, gl.COLOR_ATTACHMENT0, gl.TEXTURE_2D, tex, 0);
      return { tex, fbo, w: this.width, h: this.height };
    });
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  }

  private renderGL(gl: WebGL2RenderingContext, res: GLResources): void {
    if (gl.isContextLost()) return;
    gl.pixelStorei(gl.UNPACK_ALIGNMENT, 1);
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false);
    gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false);

    // Image texture: exact working pixels for photos (GPU and statistics see identical data); the live
    // element for video (re-uploaded every frame).
    gl.activeTexture(gl.TEXTURE0);
    gl.bindTexture(gl.TEXTURE_2D, res.imageTex);
    if (this.video) {
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, gl.RGBA, gl.UNSIGNED_BYTE, this.source as HTMLVideoElement);
    } else if (res.imageTexVersion !== this.imageVersion && this.base) {
      const b = this.base;
      gl.texImage2D(
        gl.TEXTURE_2D,
        0,
        gl.RGBA8,
        b.width,
        b.height,
        0,
        gl.RGBA,
        gl.UNSIGNED_BYTE,
        new Uint8Array(b.data.buffer, b.data.byteOffset, b.data.length),
      );
      res.imageTexVersion = this.imageVersion;
    }

    const zones = this.orderedZones().filter((z) => z.stats !== null);
    for (const z of zones) {
      if (!z.texture) {
        z.texture = gl.createTexture();
        z.textureVersion = -1;
        gl.bindTexture(gl.TEXTURE_2D, z.texture);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      }
      if (z.textureVersion !== z.maskVersion) {
        gl.activeTexture(gl.TEXTURE1);
        gl.bindTexture(gl.TEXTURE_2D, z.texture);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.R8, this.width, this.height, 0, gl.RED, gl.UNSIGNED_BYTE, z.mask);
        z.textureVersion = z.maskVersion;
      }
    }

    const passes = Math.max(1, Math.ceil(zones.length / MAX_ZONES_PER_PASS));
    if (passes > 1) this.ensurePingPong(gl, res);

    gl.useProgram(res.program);
    gl.bindVertexArray(res.vao);
    gl.disable(gl.BLEND);
    gl.viewport(0, 0, this.width, this.height);

    const targets = new Float32Array(MAX_ZONES_PER_PASS * 4);
    const params = new Float32Array(MAX_ZONES_PER_PASS * 2);
    let input = res.imageTex;
    for (let pass = 0; pass < passes; pass++) {
      const chunk = zones.slice(pass * MAX_ZONES_PER_PASS, (pass + 1) * MAX_ZONES_PER_PASS);
      const last = pass === passes - 1;
      const output = last ? null : res.pingPong[pass % 2]!;
      gl.bindFramebuffer(gl.FRAMEBUFFER, output ? output.fbo : null);
      gl.uniform1f(res.uniforms.flip, output ? -1 : 1);

      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, res.imageTex);
      gl.activeTexture(gl.TEXTURE0 + INPUT_TEXTURE_UNIT);
      gl.bindTexture(gl.TEXTURE_2D, input);
      targets.fill(0);
      params.fill(0);
      for (let i = 0; i < MAX_ZONES_PER_PASS; i++) {
        const z = chunk[i];
        gl.activeTexture(gl.TEXTURE1 + i);
        gl.bindTexture(gl.TEXTURE_2D, z?.texture ?? res.emptyMask);
        if (z && z.target) {
          targets.set([z.target.Lt, z.target.at, z.target.bt, z.stats ?? 0], i * 4);
          params.set([z.target.strength, z.target.detail], i * 2);
        }
      }
      gl.uniform1i(res.uniforms.count, chunk.length);
      gl.uniform4fv(res.uniforms.target, targets);
      gl.uniform2fv(res.uniforms.params, params);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
      if (output) input = output.tex;
    }
    gl.bindVertexArray(null);
    gl.bindFramebuffer(gl.FRAMEBUFFER, null);
  }
}
