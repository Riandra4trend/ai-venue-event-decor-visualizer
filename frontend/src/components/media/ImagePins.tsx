/**
 * Image with numbered pins at normalized coordinates (comments on a spot, DV-FR-51: "bunganya lebih banyak
 * di sini"). Clicking the image in add mode reports a new point; clicking a pin opens its popover.
 *
 * Keyboard: in add mode the image is focusable — arrow keys move a crosshair (Shift = larger steps) and
 * Enter/Space places the pin. Pins are buttons; Escape closes an open popover.
 *
 * Coordinates are fractions (0..1) of the displayed image box, so they stay valid at any size and inside
 * `ZoomableImage`.
 */
import { useEffect, useId, useRef, useState, type KeyboardEvent, type MouseEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/cn';
import { AIBadge, type AIBadgeVariant } from './AIImage';

export interface ImagePin {
  id: string;
  /** 0..1 from the left edge. */
  x: number;
  /** 0..1 from the top edge. */
  y: number;
  /** Text inside the pin (defaults to its 1-based position). */
  label?: string;
  tone?: 'accent' | 'gold' | 'neutral' | 'success';
  /** Accessible description, e.g. the comment author + excerpt. */
  title?: string;
}

export interface ImagePinsProps {
  src: string;
  alt: string;
  pins: readonly ImagePin[];
  /** Enables placing pins; receives normalized coordinates. */
  onAdd?: (point: { x: number; y: number }) => void;
  /** Defaults to true when `onAdd` is provided. */
  addMode?: boolean;
  activePinId?: string | null;
  onActivePinChange?: (id: string | null) => void;
  /** Popover content for the active pin. */
  renderPopover?: (pin: ImagePin, close: () => void) => ReactNode;
  badge?: AIBadgeVariant | 'none';
  className?: string;
  imgClassName?: string;
}

const toneClass = {
  accent: 'bg-accent-800 text-white',
  gold: 'bg-gold-700 text-white',
  neutral: 'bg-surface-inverse text-white',
  success: 'bg-success-700 text-white',
} as const;

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

export function ImagePins({
  src,
  alt,
  pins,
  onAdd,
  addMode,
  activePinId,
  onActivePinChange,
  renderPopover,
  badge = 'none',
  className,
  imgClassName,
}: ImagePinsProps) {
  const { t } = useTranslation('common');
  const hintId = `${useId().replace(/[^a-zA-Z0-9_-]/g, '')}-hint`;
  const canAdd = !!onAdd && (addMode ?? true);
  const [innerActive, setInnerActive] = useState<string | null>(null);
  const active = activePinId !== undefined ? activePinId : innerActive;
  const setActive = (id: string | null) => {
    if (activePinId === undefined) setInnerActive(id);
    onActivePinChange?.(id);
  };
  const [cursor, setCursor] = useState<{ x: number; y: number } | null>(null);
  const boxRef = useRef<HTMLDivElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const pinRefs = useRef(new Map<string, HTMLButtonElement>());

  const activePin = pins.find((p) => p.id === active) ?? null;

  useEffect(() => {
    if (!activePin) return;
    const el = popoverRef.current;
    if (!el) return;
    const focusable = el.querySelector<HTMLElement>('textarea, input, select, button, [href], [tabindex]:not([tabindex="-1"])');
    (focusable ?? el).focus({ preventScroll: true });
  }, [activePin?.id]); // eslint-disable-line react-hooks/exhaustive-deps

  const pointFromEvent = (e: MouseEvent) => {
    const rect = boxRef.current?.getBoundingClientRect();
    if (!rect || rect.width <= 0 || rect.height <= 0) return null;
    return { x: clamp01((e.clientX - rect.left) / rect.width), y: clamp01((e.clientY - rect.top) / rect.height) };
  };

  const onBoxClick = (e: MouseEvent<HTMLDivElement>) => {
    if (e.defaultPrevented) return;
    if (active) {
      setActive(null);
      return;
    }
    if (!canAdd) return;
    const p = pointFromEvent(e);
    if (p) onAdd?.({ x: Math.round(p.x * 10000) / 10000, y: Math.round(p.y * 10000) / 10000 });
  };

  const onBoxKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (!canAdd || e.target !== e.currentTarget) return;
    const step = e.shiftKey ? 0.1 : 0.02;
    const c = cursor ?? { x: 0.5, y: 0.5 };
    let next: { x: number; y: number } | null = null;
    if (e.key === 'ArrowLeft') next = { x: c.x - step, y: c.y };
    else if (e.key === 'ArrowRight') next = { x: c.x + step, y: c.y };
    else if (e.key === 'ArrowUp') next = { x: c.x, y: c.y - step };
    else if (e.key === 'ArrowDown') next = { x: c.x, y: c.y + step };
    else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      onAdd?.({ x: Math.round(c.x * 10000) / 10000, y: Math.round(c.y * 10000) / 10000 });
      return;
    }
    if (next) {
      e.preventDefault();
      setCursor({ x: clamp01(next.x), y: clamp01(next.y) });
    }
  };

  const closePopover = () => {
    const id = active;
    setActive(null);
    if (id) pinRefs.current.get(id)?.focus();
  };

  return (
    <div className={cn('relative', className)}>
      <div
        ref={boxRef}
        className={cn('relative overflow-visible', canAdd && 'cursor-crosshair')}
        onClick={onBoxClick}
        onKeyDown={onBoxKeyDown}
        onFocus={(e) => {
          if (e.target === e.currentTarget && canAdd && !cursor) setCursor({ x: 0.5, y: 0.5 });
        }}
        onBlur={(e) => {
          if (e.target === e.currentTarget) setCursor(null);
        }}
        tabIndex={canAdd ? 0 : undefined}
        role={canAdd ? 'application' : undefined}
        aria-label={canAdd ? `${alt} — ${t('media.placePin')}` : undefined}
        aria-describedby={canAdd ? hintId : undefined}
      >
        <img src={src} alt={alt} draggable={false} className={cn('block h-auto w-full select-none rounded-lg', imgClassName)} />
        {badge !== 'none' && <AIBadge variant={badge} className="absolute left-2 top-2" />}

        {canAdd && cursor && (
          <span
            aria-hidden="true"
            className="pointer-events-none absolute size-7 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-white bg-accent-800/40 shadow-[0_0_0_2px_var(--color-accent-800)]"
            style={{ left: `${cursor.x * 100}%`, top: `${cursor.y * 100}%` }}
          />
        )}

        <ul aria-label={t('media.pins')} className="contents">
          {pins.map((pin, index) => {
            const label = pin.label ?? String(index + 1);
            const isActive = pin.id === active;
            return (
              <li key={pin.id} className="contents">
                <button
                  ref={(el) => {
                    if (el) pinRefs.current.set(pin.id, el);
                    else pinRefs.current.delete(pin.id);
                  }}
                  type="button"
                  aria-expanded={renderPopover ? isActive : undefined}
                  aria-label={pin.title ? `${t('media.pin', { number: label })}: ${pin.title}` : t('media.pin', { number: label })}
                  onClick={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    setActive(isActive ? null : pin.id);
                  }}
                  className={cn(
                    'absolute z-10 flex size-7 -translate-x-1/2 -translate-y-full items-center justify-center rounded-full rounded-bl-none border-2 border-white text-xs font-bold shadow-md transition-transform hover:scale-110 sm:size-8',
                    toneClass[pin.tone ?? 'accent'],
                    isActive && 'scale-110 ring-2 ring-white ring-offset-2 ring-offset-accent-800',
                  )}
                  style={{ left: `${clamp01(pin.x) * 100}%`, top: `${clamp01(pin.y) * 100}%` }}
                >
                  {label}
                </button>
              </li>
            );
          })}
        </ul>

        {activePin && renderPopover && (
          <div
            ref={popoverRef}
            role="dialog"
            aria-label={t('media.pin', { number: activePin.label ?? String(pins.indexOf(activePin) + 1) })}
            tabIndex={-1}
            onClick={(e) => e.stopPropagation()}
            onKeyDown={(e) => {
              if (e.key === 'Escape') {
                e.preventDefault();
                e.stopPropagation();
                closePopover();
              }
            }}
            className={cn(
              'absolute z-20 w-[min(20rem,85vw)] animate-scale-in rounded-lg border border-border bg-surface p-3 text-sm shadow-lg outline-none',
              activePin.y > 0.55 ? '-translate-y-[calc(100%+2.5rem)]' : 'translate-y-2',
              activePin.x > 0.7 ? '-translate-x-full' : activePin.x < 0.3 ? 'translate-x-0' : '-translate-x-1/2',
            )}
            style={{ left: `${clamp01(activePin.x) * 100}%`, top: `${clamp01(activePin.y) * 100}%` }}
          >
            {renderPopover(activePin, closePopover)}
          </div>
        )}
      </div>
      {canAdd && (
        <p id={hintId} className="mt-2 text-xs text-fg-muted">
          {t('media.addPinHint')}
        </p>
      )}
    </div>
  );
}
