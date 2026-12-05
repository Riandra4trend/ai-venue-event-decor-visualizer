/**
 * MaskCanvas: paintable selection mask over a photo (DV-FR-11 brush / lasso, DV-FR-24 region edit).
 *
 * Place it inside a `relative` box that has exactly the photo's displayed size (e.g. as a child of
 * `ZoomableImage`, or next to an `<img class="w-full h-auto">`); it stretches to that box. The mask itself
 * is kept at photo resolution (`width × height`), independent of the on-screen size.
 *
 *   const ref = useRef<MaskCanvasHandle>(null);
 *   <MaskCanvas ref={ref} width={photo.width} height={photo.height} tool="brush" brushSize={40} />
 *   const png = await ref.current!.toBlob();          // binary grayscale PNG (white = selected)
 *   ref.current!.applyMask(selectSimilarPng, 'add');  // combine with a server mask
 *
 * Tools: `brush` / `erase` (round strokes), `lasso` / `lasso-erase` (freehand polygon), `none` (pointer
 * events pass through, e.g. to pan/zoom). Undo/redo keep up to 30 steps as 1-bit snapshots.
 * Drawing is pointer-based; keyboard users can rely on zone selection / "select similar" instead.
 */
import { useCallback, useEffect, useImperativeHandle, useRef, useState, type PointerEvent as ReactPointerEvent, type Ref } from 'react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/cn';
import { loadImage, maskCanvasToPngBlob } from '@/lib/image';
import { LOG_EVENT, logger } from '@/lib/logger';
import { toAlphaMask } from '@/lib/recolor/cpu';
import type { MaskBuffer } from '@/lib/recolor/types';

export type MaskTool = 'brush' | 'erase' | 'lasso' | 'lasso-erase' | 'none';
export type MaskSource = string | Blob | HTMLImageElement | HTMLCanvasElement | ImageBitmap | MaskBuffer;
export type MaskCombineMode = 'replace' | 'add' | 'subtract';

export interface MaskCanvasState {
  empty: boolean;
  canUndo: boolean;
  canRedo: boolean;
}

export interface MaskCanvasHandle {
  undo(): void;
  redo(): void;
  clear(): void;
  invert(): void;
  canUndo(): boolean;
  canRedo(): boolean;
  isEmpty(): boolean;
  /** Binary grayscale PNG at mask resolution (white = selected), as the backend expects. */
  toBlob(): Promise<Blob>;
  /** Mask bytes (0 or 255 per pixel), width × height. */
  getMask(): Uint8Array;
  /** Replace or combine the mask with another mask (URL, Blob, image, canvas or bytes). */
  applyMask(source: MaskSource, mode?: MaskCombineMode): Promise<void>;
  /** The internal mask canvas (white strokes on transparent). */
  getCanvas(): HTMLCanvasElement | null;
}

export interface MaskCanvasProps {
  /** Mask resolution in pixels (normally the photo's width/height). */
  width: number;
  height: number;
  tool: MaskTool;
  /** Brush diameter in mask pixels. */
  brushSize?: number;
  /** Overlay tint (default rose accent). */
  color?: string;
  /** Overlay opacity 0..1 (default 0.45). */
  opacity?: number;
  /**
   * Mask loaded on mount / when it changes (not part of the undo history). Pass a stable reference (URL
   * string or memoized object): a new value re-initialises the mask and clears the history.
   */
  initialMask?: MaskSource | null;
  onChange?: (state: MaskCanvasState) => void;
  disabled?: boolean;
  className?: string;
  'aria-label'?: string;
  ref?: Ref<MaskCanvasHandle>;
}

const MAX_HISTORY = 30;

function packBits(rgba: Uint8ClampedArray, n: number): Uint8Array {
  const out = new Uint8Array(Math.ceil(n / 8));
  for (let p = 0; p < n; p++) if ((rgba[p * 4 + 3] as number) >= 128) out[p >> 3]! |= 1 << (p & 7);
  return out;
}

function bitsToImageData(bits: Uint8Array, width: number, height: number): ImageData {
  const img = new ImageData(width, height);
  const d = img.data;
  const n = width * height;
  for (let p = 0; p < n; p++) {
    const i = p * 4;
    d[i] = 255;
    d[i + 1] = 255;
    d[i + 2] = 255;
    d[i + 3] = ((bits[p >> 3] as number) >> (p & 7)) & 1 ? 255 : 0;
  }
  return img;
}

function isMaskBuffer(v: unknown): v is MaskBuffer {
  const b = v as MaskBuffer;
  return !!b && typeof b === 'object' && (b.data instanceof Uint8Array || b.data instanceof Uint8ClampedArray) && typeof b.width === 'number';
}

export function MaskCanvas({
  width,
  height,
  tool,
  brushSize = 32,
  color = '#9F1239',
  opacity = 0.45,
  initialMask,
  onChange,
  disabled = false,
  className,
  'aria-label': ariaLabel,
  ref,
}: MaskCanvasProps) {
  const { t } = useTranslation('common');
  const displayRef = useRef<HTMLCanvasElement>(null);
  const maskRef = useRef<HTMLCanvasElement | null>(null);
  const history = useRef<Uint8Array[]>([]);
  const future = useRef<Uint8Array[]>([]);
  const stroke = useRef<{ pointerId: number; last: { x: number; y: number }; lasso: Array<{ x: number; y: number }> } | null>(null);
  const frame = useRef<number | null>(null);
  const onChangeRef = useRef(onChange);
  const colorRef = useRef(color);
  const [cursor, setCursor] = useState<{ x: number; y: number; d: number } | null>(null);

  useEffect(() => {
    onChangeRef.current = onChange;
  });

  const w = Math.max(1, Math.round(width));
  const h = Math.max(1, Math.round(height));

  const maskCtx = useCallback(() => {
    let c = maskRef.current;
    if (!c) {
      c = document.createElement('canvas');
      maskRef.current = c;
    }
    if (c.width !== w || c.height !== h) {
      c.width = w;
      c.height = h;
    }
    return c.getContext('2d', { willReadFrequently: true });
  }, [w, h]);

  const isEmpty = useCallback(() => {
    const ctx = maskCtx();
    if (!ctx) return true;
    const d = ctx.getImageData(0, 0, w, h).data;
    for (let i = 3; i < d.length; i += 4) if ((d[i] as number) >= 128) return false;
    return true;
  }, [maskCtx, w, h]);

  const notify = useCallback(() => {
    onChangeRef.current?.({ empty: isEmpty(), canUndo: history.current.length > 0, canRedo: future.current.length > 0 });
  }, [isEmpty]);

  const paint = useCallback(() => {
    frame.current = null;
    const display = displayRef.current;
    const mask = maskRef.current;
    const ctx = display?.getContext('2d');
    if (!display || !mask || !ctx) return;
    ctx.clearRect(0, 0, display.width, display.height);
    ctx.globalCompositeOperation = 'source-over';
    ctx.drawImage(mask, 0, 0);
    ctx.globalCompositeOperation = 'source-in';
    ctx.fillStyle = colorRef.current;
    ctx.fillRect(0, 0, display.width, display.height);
    ctx.globalCompositeOperation = 'source-over';
    const lasso = stroke.current?.lasso;
    if (lasso && lasso.length > 1) {
      const scale = display.width / Math.max(1, display.getBoundingClientRect().width || display.width);
      ctx.save();
      ctx.lineWidth = 2 * scale;
      ctx.setLineDash([6 * scale, 4 * scale]);
      ctx.strokeStyle = colorRef.current;
      ctx.fillStyle = colorRef.current;
      ctx.globalAlpha = 0.9;
      ctx.beginPath();
      ctx.moveTo(lasso[0]!.x, lasso[0]!.y);
      for (const p of lasso) ctx.lineTo(p.x, p.y);
      ctx.stroke();
      ctx.globalAlpha = 0.25;
      ctx.fill();
      ctx.restore();
    }
  }, []); // stable: reads the tint from colorRef so re-tinting never re-initialises the mask

  const schedulePaint = useCallback(() => {
    if (frame.current !== null) return;
    frame.current = typeof requestAnimationFrame !== 'undefined' ? requestAnimationFrame(paint) : (paint(), null);
  }, [paint]);

  useEffect(() => () => {
    if (frame.current !== null) cancelAnimationFrame(frame.current);
  }, []);

  const snapshot = useCallback((): Uint8Array => {
    const ctx = maskCtx();
    if (!ctx) return new Uint8Array(Math.ceil((w * h) / 8));
    return packBits(ctx.getImageData(0, 0, w, h).data, w * h);
  }, [maskCtx, w, h]);

  const restore = useCallback(
    (bits: Uint8Array) => {
      const ctx = maskCtx();
      if (!ctx) return;
      ctx.putImageData(bitsToImageData(bits, w, h), 0, 0);
    },
    [maskCtx, w, h],
  );

  const pushHistory = useCallback(() => {
    history.current.push(snapshot());
    if (history.current.length > MAX_HISTORY) history.current.shift();
    future.current = [];
  }, [snapshot]);

  /** Reads any mask source into width×height bytes (R·A/255, as the backend's loader would). */
  const readSource = useCallback(
    async (source: MaskSource): Promise<Uint8Array | Uint8ClampedArray> => {
      if (isMaskBuffer(source)) return toAlphaMask(source, w, h);
      let drawable: CanvasImageSource;
      if (typeof source === 'string' || source instanceof Blob) drawable = await loadImage(source);
      else drawable = source;
      const tmp = document.createElement('canvas');
      tmp.width = w;
      tmp.height = h;
      const ctx = tmp.getContext('2d', { willReadFrequently: true });
      if (!ctx) throw new Error('Canvas 2D is not available');
      ctx.imageSmoothingEnabled = true;
      ctx.drawImage(drawable, 0, 0, w, h);
      const d = ctx.getImageData(0, 0, w, h).data;
      return toAlphaMask({ data: d, width: w, height: h }, w, h);
    },
    [w, h],
  );

  const combine = useCallback(
    (values: Uint8Array | Uint8ClampedArray, mode: MaskCombineMode) => {
      const ctx = maskCtx();
      if (!ctx) return;
      const img = ctx.getImageData(0, 0, w, h);
      const d = img.data;
      for (let p = 0; p < w * h; p++) {
        const i = p * 4;
        const cur = (d[i + 3] as number) >= 128;
        const src = (values[p] as number) >= 128;
        const on = mode === 'replace' ? src : mode === 'add' ? cur || src : cur && !src;
        d[i] = 255;
        d[i + 1] = 255;
        d[i + 2] = 255;
        d[i + 3] = on ? 255 : 0;
      }
      ctx.putImageData(img, 0, 0);
    },
    [maskCtx, w, h],
  );

  // (Re)initialise when the resolution or the initial mask changes.
  useEffect(() => {
    const ctx = maskCtx();
    history.current = [];
    future.current = [];
    ctx?.clearRect(0, 0, w, h);
    const display = displayRef.current;
    if (display && (display.width !== w || display.height !== h)) {
      display.width = w;
      display.height = h;
    }
    if (!initialMask) {
      schedulePaint();
      notify();
      return;
    }
    let cancelled = false;
    readSource(initialMask)
      .then((values) => {
        if (cancelled) return;
        combine(values, 'replace');
        schedulePaint();
        notify();
      })
      .catch((err: unknown) => {
        if (!cancelled) logger.warn(LOG_EVENT.MASK_CANVAS_INITIAL_MASK_FAILED, { err });
        notify();
      });
    return () => {
      cancelled = true;
    };
  }, [w, h, initialMask, maskCtx, readSource, combine, schedulePaint, notify]);

  useEffect(() => {
    colorRef.current = color;
    schedulePaint();
  }, [color, schedulePaint]);

  useImperativeHandle(
    ref,
    (): MaskCanvasHandle => ({
      undo() {
        const prev = history.current.pop();
        if (!prev) return;
        future.current.push(snapshot());
        restore(prev);
        schedulePaint();
        notify();
      },
      redo() {
        const next = future.current.pop();
        if (!next) return;
        history.current.push(snapshot());
        restore(next);
        schedulePaint();
        notify();
      },
      clear() {
        if (isEmpty()) return;
        pushHistory();
        maskCtx()?.clearRect(0, 0, w, h);
        schedulePaint();
        notify();
      },
      invert() {
        pushHistory();
        const ctx = maskCtx();
        if (!ctx) return;
        const img = ctx.getImageData(0, 0, w, h);
        const d = img.data;
        for (let i = 0; i < d.length; i += 4) {
          d[i] = 255;
          d[i + 1] = 255;
          d[i + 2] = 255;
          d[i + 3] = (d[i + 3] as number) >= 128 ? 0 : 255;
        }
        ctx.putImageData(img, 0, 0);
        schedulePaint();
        notify();
      },
      canUndo: () => history.current.length > 0,
      canRedo: () => future.current.length > 0,
      isEmpty,
      async toBlob() {
        maskCtx();
        return maskCanvasToPngBlob(maskRef.current!, { channel: 'alpha', threshold: 128 });
      },
      getMask() {
        const ctx = maskCtx();
        const out = new Uint8Array(w * h);
        if (!ctx) return out;
        const d = ctx.getImageData(0, 0, w, h).data;
        for (let p = 0; p < out.length; p++) out[p] = (d[p * 4 + 3] as number) >= 128 ? 255 : 0;
        return out;
      },
      async applyMask(source, mode = 'replace') {
        const values = await readSource(source);
        pushHistory();
        combine(values, mode);
        schedulePaint();
        notify();
      },
      getCanvas: () => maskRef.current,
    }),
    [snapshot, restore, schedulePaint, notify, isEmpty, pushHistory, maskCtx, readSource, combine, w, h],
  );

  const toMask = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    const rect = e.currentTarget.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) / Math.max(1, rect.width)) * w,
      y: ((e.clientY - rect.top) / Math.max(1, rect.height)) * h,
    };
  };

  const drawSegment = (from: { x: number; y: number }, to: { x: number; y: number }, erase: boolean) => {
    const ctx = maskCtx();
    if (!ctx) return;
    ctx.save();
    ctx.globalCompositeOperation = erase ? 'destination-out' : 'source-over';
    ctx.strokeStyle = '#ffffff';
    ctx.fillStyle = '#ffffff';
    ctx.lineWidth = Math.max(1, brushSize);
    ctx.lineCap = 'round';
    ctx.lineJoin = 'round';
    ctx.beginPath();
    ctx.moveTo(from.x, from.y);
    ctx.lineTo(to.x, to.y);
    ctx.stroke();
    ctx.beginPath();
    ctx.arc(to.x, to.y, Math.max(0.5, brushSize / 2), 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  };

  const updateCursor = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    if (tool !== 'brush' && tool !== 'erase') {
      setCursor(null);
      return;
    }
    const el = e.currentTarget;
    const rect = el.getBoundingClientRect();
    const k = el.offsetWidth / Math.max(1, rect.width); // undo CSS transforms (zoom)
    setCursor({ x: (e.clientX - rect.left) * k, y: (e.clientY - rect.top) * k, d: (brushSize * el.offsetWidth) / w });
  };

  const active = tool !== 'none' && !disabled;

  const onPointerDown = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    if (!active || stroke.current || (e.pointerType === 'mouse' && e.button !== 0)) return;
    e.preventDefault();
    e.stopPropagation();
    e.currentTarget.setPointerCapture?.(e.pointerId);
    const p = toMask(e);
    pushHistory();
    if (tool === 'brush' || tool === 'erase') {
      drawSegment(p, p, tool === 'erase');
      stroke.current = { pointerId: e.pointerId, last: p, lasso: [] };
    } else {
      stroke.current = { pointerId: e.pointerId, last: p, lasso: [p] };
    }
    schedulePaint();
  };

  const onPointerMove = (e: ReactPointerEvent<HTMLCanvasElement>) => {
    updateCursor(e);
    const s = stroke.current;
    if (!s || s.pointerId !== e.pointerId) return;
    e.stopPropagation();
    const p = toMask(e);
    if (tool === 'brush' || tool === 'erase') {
      drawSegment(s.last, p, tool === 'erase');
      s.last = p;
    } else {
      const last = s.lasso[s.lasso.length - 1]!;
      if (Math.hypot(p.x - last.x, p.y - last.y) >= Math.max(1, w / 800)) s.lasso.push(p);
    }
    schedulePaint();
  };

  const finish = (e: ReactPointerEvent<HTMLCanvasElement>, cancelled: boolean) => {
    const s = stroke.current;
    if (!s || s.pointerId !== e.pointerId) return;
    e.stopPropagation();
    if (e.currentTarget.hasPointerCapture?.(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
    stroke.current = null;
    if (tool === 'lasso' || tool === 'lasso-erase') {
      if (!cancelled && s.lasso.length >= 3) {
        const ctx = maskCtx();
        if (ctx) {
          ctx.save();
          ctx.globalCompositeOperation = tool === 'lasso-erase' ? 'destination-out' : 'source-over';
          ctx.fillStyle = '#ffffff';
          ctx.beginPath();
          ctx.moveTo(s.lasso[0]!.x, s.lasso[0]!.y);
          for (const p of s.lasso) ctx.lineTo(p.x, p.y);
          ctx.closePath();
          ctx.fill();
          ctx.restore();
        }
      } else {
        history.current.pop(); // nothing drawn
      }
    } else if (cancelled) {
      const prev = history.current.pop();
      if (prev) restore(prev);
    }
    schedulePaint();
    notify();
  };

  return (
    <div className={cn('pointer-events-none absolute inset-0', className)}>
      <canvas
        ref={displayRef}
        width={w}
        height={h}
        role="img"
        aria-label={ariaLabel ?? t('media.maskCanvas')}
        className={cn('absolute inset-0 size-full', active ? 'pointer-events-auto touch-none' : 'pointer-events-none', active && (tool === 'lasso' || tool === 'lasso-erase') && 'cursor-crosshair', active && (tool === 'brush' || tool === 'erase') && 'cursor-none')}
        style={{ opacity }}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={(e) => finish(e, false)}
        onPointerCancel={(e) => finish(e, true)}
        onPointerLeave={() => setCursor(null)}
      />
      {active && cursor && (
        <span
          aria-hidden="true"
          className={cn(
            'pointer-events-none absolute rounded-full border-2 shadow-[0_0_0_1px_rgb(0_0_0/0.35)]',
            tool === 'erase' ? 'border-dashed border-white' : 'border-white',
          )}
          style={{
            left: cursor.x - cursor.d / 2,
            top: cursor.y - cursor.d / 2,
            width: cursor.d,
            height: cursor.d,
          }}
        />
      )}
    </div>
  );
}
