/**
 * Non-modal popover anchored to a trigger (filters, quick editors, info panels).
 *
 *   <Popover label={t('filters')} trigger={(p) => <Button {...p}>Filter</Button>}>
 *     {({ close }) => <FilterForm onApply={close} />}
 *   </Popover>
 *
 * Opening moves focus into the panel; Escape or an outside click closes it and focus returns to the trigger.
 */
import { useEffect, useId, useRef, useState, type ReactNode, type Ref } from 'react';
import { cn } from '@/lib/cn';
import { getFocusableElements, useOutsideClick } from './internal/overlay';

export interface PopoverTriggerProps {
  ref: Ref<HTMLButtonElement>;
  type: 'button';
  'aria-expanded': boolean;
  'aria-controls': string;
  'aria-haspopup': 'dialog';
  onClick: () => void;
}

export interface PopoverProps {
  /** Accessible name of the popover panel. */
  label: string;
  trigger: (props: PopoverTriggerProps, state: { open: boolean }) => ReactNode;
  children: ReactNode | ((api: { close: () => void }) => ReactNode);
  open?: boolean;
  onOpenChange?: (open: boolean) => void;
  side?: 'bottom' | 'top';
  align?: 'start' | 'end' | 'center';
  className?: string;
  panelClassName?: string;
}

export function Popover({
  label,
  trigger,
  children,
  open: openProp,
  onOpenChange,
  side = 'bottom',
  align = 'start',
  className,
  panelClassName,
}: PopoverProps) {
  const [inner, setInner] = useState(false);
  const open = openProp ?? inner;
  const setOpen = (v: boolean) => {
    if (openProp === undefined) setInner(v);
    onOpenChange?.(v);
  };
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const triggerRef = useRef<HTMLButtonElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const wrapperRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const panel = panelRef.current;
    if (panel) (getFocusableElements(panel)[0] ?? panel).focus({ preventScroll: true });
  }, [open]);

  useOutsideClick([wrapperRef], open, () => setOpen(false));

  const close = () => {
    setOpen(false);
    triggerRef.current?.focus();
  };

  return (
    <div ref={wrapperRef} className={cn('relative inline-block', className)}>
      {trigger(
        {
          ref: triggerRef,
          type: 'button',
          'aria-expanded': open,
          'aria-controls': `${id}-popover`,
          'aria-haspopup': 'dialog',
          onClick: () => setOpen(!open),
        },
        { open },
      )}
      {open && (
        <div
          ref={panelRef}
          id={`${id}-popover`}
          role="dialog"
          aria-label={label}
          tabIndex={-1}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.preventDefault();
              e.stopPropagation();
              close();
            }
          }}
          className={cn(
            'absolute z-40 w-max max-w-[min(22rem,calc(100vw-2rem))] animate-scale-in rounded-lg border border-border bg-surface p-3 shadow-lg outline-none',
            side === 'bottom' ? 'top-full mt-1.5' : 'bottom-full mb-1.5',
            align === 'start' && 'left-0',
            align === 'end' && 'right-0',
            align === 'center' && 'left-1/2 -translate-x-1/2',
            panelClassName,
          )}
        >
          {typeof children === 'function' ? children({ close }) : children}
        </div>
      )}
    </div>
  );
}
