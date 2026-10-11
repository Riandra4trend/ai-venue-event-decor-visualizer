/**
 * Zoom & pan viewer for photos and previews (DV-FR-41 detail zoom, mask editing on phones).
 *
 * Mouse wheel / trackpad zooms toward the cursor, two-finger pinch zooms around the fingers, dragging pans
 * when zoomed, double-click/tap toggles 1× ↔ 2.5×. Keyboard (when focused): +/− zoom, arrows pan, 0 resets.
 * `children` are rendered inside the transformed layer, so overlays (pins, mask canvas) zoom with the image.
 * A click that ends a drag is swallowed so overlays do not receive accidental clicks.
 */
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent as ReactPointerEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { RotateCcw, ZoomIn, ZoomOut } from 'lucide-react';
import { cn } from '@/lib/cn';
import { IconButton } from '../ui/IconButton';
import { AIBadge, type AIBadgeVariant } from './AIImage';

interface View {
  scale: number;
  x: number;
  y: number;
}

export interface ZoomableImageProps {
  src: string;
  alt: string;
  minZoom?: number;
  maxZoom?: number;
  showControls?: boolean;
  badge?: AIBadgeVariant | 'none';
  onZoomChange?: (scale: number) => void;
  /** Overlay layers that should zoom/pan with the image (absolutely positioned, full size). */
  children?: ReactNode;
  /** Disable drag-to-pan (e.g. while a brush tool is active; wheel/pinch/keys still zoom). */
  panDisabled?: boolean;
  className?: string;
  imgClassName?: string;
}

const IDENTITY: View = { scale: 1, x: 0, y: 0 };

export function clampView(view: View, width: number, height: number, minZoom: number, maxZoom: number): View {
  const scale = Math.min(maxZoom, Math.max(minZoom, view.scale));
  // Content is width×height at scale 1 with origin top-left; keep it covering the viewport.
  const minX = Math.min(0, width - width * scale);
  const minY = Math.min(0, height - height * scale);
  return { scale, x: Math.min(0, Math.max(minX, view.x)), y: Math.min(0, Math.max(minY, view.y)) };
}

/** Zooms so that the content point under (px, py) stays under it. */
export function zoomAt(view: View, factor: number, px: number, py: number): View {
  const scale = view.scale * factor;
  const cx = (px - view.x) / view.scale;
  const cy = (py - view.y) / view.scale;
  return { scale, x: px - cx * scale, y: py - cy * scale };
}

export function ZoomableImage({
  src,
  alt,
  minZoom = 1,
  maxZoom = 8,
  showControls = true,
  badge = 'none',
  onZoomChange,
  children,
  panDisabled = false,
  className,
  imgClassName,
}: ZoomableImageProps) {
  const { t } = useTranslation('common');
  const containerRef = useRef<HTMLDivElement>(null);
  const [view, setViewState] = useState<View>(IDENTITY);
  const viewRef = useRef(view);
  const pointers = useRef(new Map<number, { x: number; y: number }>());
  const gesture = useRef<{ startView: View; startDist: number; startMid: { x: number; y: number } } | null>(null);
  const moved = useRef(0);
  const lastTap = useRef(0);

  const setView = useCallback(
    (next: View) => {
      const el = containerRef.current;
      const w = el?.clientWidth ?? 0;
      const h = el?.clientHeight ?? 0;
      const clamped = w && h ? clampView(next, w, h, minZoom, maxZoom) : { ...next, scale: Math.min(maxZoom, Math.max(minZoom, next.scale)) };
      if (clamped.scale !== viewRef.current.scale) onZoomChange?.(clamped.scale);
      viewRef.current = clamped;
      setViewState(clamped);
    },
    [minZoom, maxZoom, onZoomChange],
  );

  useEffect(() => {
    setView(IDENTITY);
  }, [src, setView]);

  // Wheel must be a non-passive native listener to prevent page scrolling while zooming.
  useEffect(() => {
    const el = containerRef.current;
    if (!el) return;
    const onWheel = (e: WheelEvent) => {
      e.preventDefault();
      const rect = el.getBoundingClientRect();
      const delta = e.deltaMode === 1 ? e.deltaY * 16 : e.deltaY;
      const factor = Math.exp(-delta * (e.ctrlKey ? 0.01 : 0.0015));
      setView(zoomAt(viewRef.current, factor, e.clientX - rect.left, e.clientY - rect.top));
    };
    el.addEventListener('wheel', onWheel, { passive: false });
    return () => el.removeEventListener('wheel', onWheel);
  }, [setView]);

  // Keep the view valid when the container resizes.
  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return;
    const ro = new ResizeObserver(() => setView(viewRef.current));
    ro.observe(el);
    return () => ro.disconnect();
  }, [setView]);

  const local = (e: { clientX: number; clientY: number }) => {
    const rect = containerRef.current!.getBoundingClientRect();
    return { x: e.clientX - rect.left, y: e.clientY - rect.top };
  };

  const onPointerDown = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    pointers.current.set(e.pointerId, local(e));
    moved.current = 0;
    if (pointers.current.size === 2) {
      const [a, b] = Array.from(pointers.current.values()) as [{ x: number; y: number }, { x: number; y: number }];
      gesture.current = {
        startView: viewRef.current,
        startDist: Math.hypot(a.x - b.x, a.y - b.y) || 1,
        startMid: { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 },
      };
      // A pinch takes over: capture both pointers on the container.
      e.currentTarget.setPointerCapture?.(e.pointerId);
    } else if (pointers.current.size === 1 && viewRef.current.scale > 1 && !panDisabled) {
      gesture.current = { startView: viewRef.current, startDist: 0, startMid: local(e) };
      e.currentTarget.setPointerCapture?.(e.pointerId);
    }
  };

  const onPointerMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (!pointers.current.has(e.pointerId)) return;
    const prev = pointers.current.get(e.pointerId)!;
    const p = local(e);
    pointers.current.set(e.pointerId, p);
    moved.current += Math.hypot(p.x - prev.x, p.y - prev.y);
    const g = gesture.current;
    if (!g) return;
    if (pointers.current.size >= 2 && g.startDist > 0) {
      const [a, b] = Array.from(pointers.current.values()) as [{ x: number; y: number }, { x: number; y: number }];
      const dist = Math.hypot(a.x - b.x, a.y - b.y);
      const mid = { x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
      const zoomed = zoomAt(g.startView, dist / g.startDist, g.startMid.x, g.startMid.y);
      setView({ ...zoomed, x: zoomed.x + (mid.x - g.startMid.x), y: zoomed.y + (mid.y - g.startMid.y) });
    } else if (pointers.current.size === 1 && g.startDist === 0) {
      setView({ ...g.startView, x: g.startView.x + (p.x - g.startMid.x), y: g.startView.y + (p.y - g.startMid.y) });
    }
  };

  const onPointerEnd = (e: ReactPointerEvent<HTMLDivElement>) => {
    pointers.current.delete(e.pointerId);
    if (e.currentTarget.hasPointerCapture?.(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
    if (pointers.current.size === 0) gesture.current = null;
    else if (pointers.current.size === 1 && viewRef.current.scale > 1 && !panDisabled) {
      const [only] = Array.from(pointers.current.values());
      gesture.current = { startView: viewRef.current, startDist: 0, startMid: only! };
    }
    // Double tap (touch) toggles zoom.
    if (e.pointerType === 'touch' && moved.current < 6) {
      const now = Date.now();
      if (now - lastTap.current < 300) {
        toggleZoom(local(e));
        lastTap.current = 0;
      } else lastTap.current = now;
    }
  };

  const toggleZoom = (at: { x: number; y: number }) => {
    if (viewRef.current.scale > 1.01) setView(IDENTITY);
    else setView(zoomAt(viewRef.current, Math.min(2.5, maxZoom), at.x, at.y));
  };

  const zoomCenter = (factor: number) => {
    const el = containerRef.current;
    if (!el) return;
    setView(zoomAt(viewRef.current, factor, el.clientWidth / 2, el.clientHeight / 2));
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.target !== e.currentTarget) return;
    const el = containerRef.current;
    const stepX = (el?.clientWidth ?? 300) * 0.1;
    const stepY = (el?.clientHeight ?? 300) * 0.1;
    const v = viewRef.current;
    let handled = true;
    if (e.key === '+' || e.key === '=') zoomCenter(1.25);
    else if (e.key === '-' || e.key === '_') zoomCenter(0.8);
    else if (e.key === '0') setView(IDENTITY);
    else if (e.key === 'ArrowLeft') setView({ ...v, x: v.x + stepX });
    else if (e.key === 'ArrowRight') setView({ ...v, x: v.x - stepX });
    else if (e.key === 'ArrowUp') setView({ ...v, y: v.y + stepY });
    else if (e.key === 'ArrowDown') setView({ ...v, y: v.y - stepY });
    else handled = false;
    if (handled) e.preventDefault();
  };

  const pct = Math.round(view.scale * 100);

  return (
    <div className={cn('relative overflow-hidden rounded-lg bg-surface-muted', className)}>
      <div
        ref={containerRef}
        tabIndex={0}
        role="group"
        aria-roledescription={t('media.zoomable')}
        aria-label={`${alt}. ${t('media.zoomHint')}`}
        className={cn('relative touch-none select-none outline-offset-[-2px]', view.scale > 1 && !panDisabled ? 'cursor-grab active:cursor-grabbing' : '')}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={onPointerEnd}
        onPointerCancel={onPointerEnd}
        onDoubleClick={(e) => {
          if (e.target === e.currentTarget || (e.target as HTMLElement).tagName === 'IMG') toggleZoom(local(e));
        }}
        onClickCapture={(e) => {
          if (moved.current > 6) {
            e.stopPropagation();
            e.preventDefault();
          }
        }}
        onKeyDown={onKeyDown}
      >
        <div
          className="relative origin-top-left will-change-transform"
          style={{ transform: `translate3d(${view.x}px, ${view.y}px, 0) scale(${view.scale})` }}
        >
          <img src={src} alt={alt} draggable={false} className={cn('block h-auto w-full select-none', imgClassName)} />
          {children}
        </div>
      </div>
      {badge !== 'none' && <AIBadge variant={badge} className="absolute left-2 top-2" />}
      {showControls && (
        <div
          role="toolbar"
          aria-label={t('media.zoomControls')}
          className="absolute bottom-2 right-2 flex items-center gap-1 rounded-lg bg-surface/90 p-1 shadow-md backdrop-blur-sm"
        >
          <IconButton size="sm" label={t('actions.zoomOut')} icon={<ZoomOut />} onClick={() => zoomCenter(0.8)} disabled={view.scale <= minZoom + 0.001} />
          <span className="min-w-11 text-center text-xs tabular-nums text-fg-muted" aria-live="polite">
            {t('media.zoomLevel', { value: pct })}
          </span>
          <IconButton size="sm" label={t('actions.zoomIn')} icon={<ZoomIn />} onClick={() => zoomCenter(1.25)} disabled={view.scale >= maxZoom - 0.001} />
          <IconButton size="sm" label={t('actions.resetZoom')} icon={<RotateCcw />} onClick={() => setView(IDENTITY)} disabled={view.scale === 1 && view.x === 0 && view.y === 0} />
        </div>
      )}
    </div>
  );
}
