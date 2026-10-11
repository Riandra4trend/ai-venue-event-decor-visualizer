/**
 * Before/after comparison slider (DV-FR-41).
 *
 * The divider is an ARIA slider (keyboard: ←/→ ±1 %, Shift/PageUp/PageDown ±10 %, Home/End). Dragging
 * anywhere on the image moves it (pointer capture, works with mouse, pen and touch; vertical page scrolling
 * still works on phones). Both images must share the same framing (an AI preview and its source photo).
 */
import { useCallback, useRef, useState, type KeyboardEvent, type PointerEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { cn } from '@/lib/cn';
import { AIBadge, type AIBadgeVariant } from './AIImage';

export interface BeforeAfterProps {
  beforeSrc: string;
  afterSrc: string;
  beforeAlt: string;
  afterAlt: string;
  beforeLabel?: string;
  afterLabel?: string;
  /** Uncontrolled initial divider position, 0..100 (default 50). */
  initial?: number;
  /** Controlled divider position, 0..100. */
  value?: number;
  onValueChange?: (value: number) => void;
  /** Label overlay on the "after" side (default `ai`). */
  afterBadge?: AIBadgeVariant | 'none';
  /** CSS aspect ratio; defaults to the before image's natural ratio once loaded. */
  aspectRatio?: string | number;
  className?: string;
}

const clamp = (v: number) => Math.min(100, Math.max(0, v));

export function BeforeAfter({
  beforeSrc,
  afterSrc,
  beforeAlt,
  afterAlt,
  beforeLabel,
  afterLabel,
  initial = 50,
  value,
  onValueChange,
  afterBadge = 'ai',
  aspectRatio,
  className,
}: BeforeAfterProps) {
  const { t } = useTranslation('common');
  const [inner, setInner] = useState(clamp(initial));
  const [ratio, setRatio] = useState<number | null>(null);
  const pos = value !== undefined ? clamp(value) : inner;
  const containerRef = useRef<HTMLDivElement>(null);
  const dragging = useRef(false);

  const setPos = useCallback(
    (v: number) => {
      const next = Math.round(clamp(v) * 10) / 10;
      if (value === undefined) setInner(next);
      onValueChange?.(next);
    },
    [value, onValueChange],
  );

  const fromPointer = (clientX: number) => {
    const rect = containerRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0) return;
    setPos(((clientX - rect.left) / rect.width) * 100);
  };

  const onPointerDown = (e: PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 && e.pointerType === 'mouse') return;
    dragging.current = true;
    e.currentTarget.setPointerCapture?.(e.pointerId);
    fromPointer(e.clientX);
  };
  const onPointerMove = (e: PointerEvent<HTMLDivElement>) => {
    if (dragging.current) fromPointer(e.clientX);
  };
  const endDrag = (e: PointerEvent<HTMLDivElement>) => {
    dragging.current = false;
    if (e.currentTarget.hasPointerCapture?.(e.pointerId)) e.currentTarget.releasePointerCapture(e.pointerId);
  };

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const big = e.shiftKey ? 10 : 1;
    let next: number | null = null;
    if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') next = pos - big;
    else if (e.key === 'ArrowRight' || e.key === 'ArrowUp') next = pos + big;
    else if (e.key === 'PageDown') next = pos - 10;
    else if (e.key === 'PageUp') next = pos + 10;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = 100;
    if (next === null) return;
    e.preventDefault();
    setPos(next);
  };

  const frameRatio = aspectRatio ?? ratio ?? undefined;
  const shownAfter = Math.round(100 - pos);

  return (
    <div
      ref={containerRef}
      className={cn('relative w-full select-none overflow-hidden rounded-lg bg-surface-muted [touch-action:pan-y]', className)}
      style={frameRatio !== undefined ? { aspectRatio: String(frameRatio) } : { minHeight: '12rem' }}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={endDrag}
      onPointerCancel={endDrag}
    >
      <img
        src={beforeSrc}
        alt={beforeAlt}
        draggable={false}
        onLoad={(e) => {
          const img = e.currentTarget;
          if (img.naturalWidth && img.naturalHeight) setRatio(img.naturalWidth / img.naturalHeight);
        }}
        className="absolute inset-0 size-full object-cover"
      />
      <div className="absolute inset-0" style={{ clipPath: `inset(0 0 0 ${pos}%)` }}>
        <img src={afterSrc} alt={afterAlt} draggable={false} className="absolute inset-0 size-full object-cover" />
        {afterBadge !== 'none' && <AIBadge variant={afterBadge} className="absolute right-2 top-9" />}
      </div>

      <span className="pointer-events-none absolute left-2 top-2 rounded-full bg-surface-inverse/70 px-2 py-0.5 text-xs font-semibold text-white">
        {beforeLabel ?? t('media.before')}
      </span>
      <span className="pointer-events-none absolute right-2 top-2 rounded-full bg-surface-inverse/70 px-2 py-0.5 text-xs font-semibold text-white">
        {afterLabel ?? t('media.after')}
      </span>

      <div className="pointer-events-none absolute inset-y-0 w-0.5 -translate-x-1/2 bg-white shadow-[0_0_0_1px_rgb(0_0_0/0.15)]" style={{ left: `${pos}%` }} />
      <div
        role="slider"
        tabIndex={0}
        aria-label={t('media.slider')}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(pos)}
        aria-valuetext={t('media.sliderValue', { value: shownAfter })}
        aria-orientation="horizontal"
        onKeyDown={onKeyDown}
        className="absolute top-1/2 flex size-11 -translate-x-1/2 -translate-y-1/2 cursor-ew-resize items-center justify-center rounded-full border-2 border-white bg-accent-800 text-white shadow-lg"
        style={{ left: `${pos}%` }}
      >
        <ChevronLeft className="-mr-1 size-4" aria-hidden="true" />
        <ChevronRight className="-ml-1 size-4" aria-hidden="true" />
      </div>
    </div>
  );
}
