import { useId, type ReactNode, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { cn } from '@/lib/cn';
import { DialogShell } from './internal/DialogShell';

export interface DrawerProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  /** Hide the title visually (still used as the accessible name). */
  titleHidden?: boolean;
  side?: 'left' | 'right' | 'bottom';
  children?: ReactNode;
  footer?: ReactNode;
  dismissible?: boolean;
  initialFocusRef?: RefObject<HTMLElement | null>;
  className?: string;
  bodyClassName?: string;
}

const sides = {
  left: { container: 'justify-start', panel: 'h-full w-[min(20rem,88vw)] animate-slide-in-left' },
  right: { container: 'justify-end', panel: 'h-full w-[min(28rem,92vw)] animate-slide-in-right' },
  bottom: { container: 'items-end', panel: 'max-h-[88dvh] w-full rounded-t-2xl animate-slide-in-bottom' },
} as const;

/** Side sheet (mobile navigation, filters, item details). Same accessibility mechanics as Modal. */
export function Drawer(props: DrawerProps) {
  if (!props.open) return null;
  return <DrawerContent {...props} />;
}

function DrawerContent({
  onClose,
  title,
  titleHidden,
  side = 'right',
  children,
  footer,
  dismissible = true,
  initialFocusRef,
  className,
  bodyClassName,
}: DrawerProps) {
  const { t } = useTranslation('common');
  const titleId = `${useId()}-title`;
  const cfg = sides[side];
  return (
    <DialogShell
      onClose={onClose}
      dismissible={dismissible}
      initialFocusRef={initialFocusRef}
      labelledBy={titleId}
      containerClassName={cfg.container}
      panelClassName={cn(cfg.panel, className)}
    >
      <div className={cn('flex items-center justify-between gap-3 border-b border-border px-4 py-3', titleHidden && 'border-b-0 pb-0')}>
        <h2 id={titleId} className={cn('text-base font-semibold text-fg', titleHidden && 'sr-only')}>
          {title}
        </h2>
        <button
          type="button"
          onClick={onClose}
          disabled={!dismissible}
          aria-label={t('actions.close')}
          className="ml-auto inline-flex size-9 items-center justify-center rounded-md text-fg-muted hover:bg-surface-muted hover:text-fg disabled:opacity-40"
        >
          <X className="size-5" aria-hidden="true" />
        </button>
      </div>
      <div className={cn('min-h-0 flex-1 overflow-y-auto px-4 py-3', bodyClassName)}>{children}</div>
      {footer && <div className="flex flex-wrap justify-end gap-2 border-t border-border px-4 py-3 pb-safe">{footer}</div>}
    </DialogShell>
  );
}
