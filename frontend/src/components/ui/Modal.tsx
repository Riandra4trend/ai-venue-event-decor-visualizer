import { useId, type ReactNode, type RefObject } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { cn } from '@/lib/cn';
import { DialogShell } from './internal/DialogShell';

const sizes = {
  sm: 'sm:max-w-sm',
  md: 'sm:max-w-lg',
  lg: 'sm:max-w-2xl',
  xl: 'sm:max-w-4xl',
  full: 'sm:max-w-[min(96vw,1400px)] sm:h-[92dvh]',
} as const;

export interface ModalProps {
  open: boolean;
  onClose: () => void;
  title: ReactNode;
  description?: ReactNode;
  children?: ReactNode;
  /** Action buttons (rendered right-aligned in a footer bar). */
  footer?: ReactNode;
  size?: keyof typeof sizes;
  /** Allow Escape / backdrop / close button to dismiss (default true). Set false while saving. */
  dismissible?: boolean;
  hideCloseButton?: boolean;
  initialFocusRef?: RefObject<HTMLElement | null>;
  role?: 'dialog' | 'alertdialog';
  className?: string;
  bodyClassName?: string;
}

/**
 * Accessible modal dialog (focus trap, Escape, scroll lock, focus restore). Bottom sheet on phones,
 * centered dialog from `sm` up.
 */
export function Modal(props: ModalProps) {
  if (!props.open) return null;
  return <ModalContent {...props} />;
}

function ModalContent({
  onClose,
  title,
  description,
  children,
  footer,
  size = 'md',
  dismissible = true,
  hideCloseButton,
  initialFocusRef,
  role = 'dialog',
  className,
  bodyClassName,
}: ModalProps) {
  const { t } = useTranslation('common');
  const id = useId();
  const titleId = `${id}-title`;
  const descId = description ? `${id}-desc` : undefined;

  return (
    <DialogShell
      onClose={onClose}
      dismissible={dismissible}
      initialFocusRef={initialFocusRef}
      role={role}
      labelledBy={titleId}
      describedBy={descId}
      containerClassName="items-end justify-center sm:items-center sm:p-4"
      panelClassName={cn(
        'max-h-[92dvh] w-full animate-slide-in-bottom rounded-t-2xl sm:animate-scale-in sm:rounded-xl',
        sizes[size],
        className,
      )}
    >
      <div className="flex items-start justify-between gap-4 border-b border-border px-5 py-4">
        <div className="min-w-0">
          <h2 id={titleId} className="text-lg font-semibold text-fg">
            {title}
          </h2>
          {description && (
            <p id={descId} className="mt-1 text-sm text-fg-muted">
              {description}
            </p>
          )}
        </div>
        {!hideCloseButton && (
          <button
            type="button"
            onClick={onClose}
            disabled={!dismissible}
            aria-label={t('actions.close')}
            className="-mr-2 -mt-1 inline-flex size-9 shrink-0 items-center justify-center rounded-md text-fg-muted hover:bg-surface-muted hover:text-fg disabled:opacity-40"
          >
            <X className="size-5" aria-hidden="true" />
          </button>
        )}
      </div>
      <div className={cn('min-h-0 flex-1 overflow-y-auto px-5 py-4', bodyClassName)}>{children}</div>
      {footer && (
        <div className="flex flex-col-reverse gap-2 border-t border-border px-5 py-3 pb-safe sm:flex-row sm:justify-end [&>*]:w-full sm:[&>*]:w-auto">
          {footer}
        </div>
      )}
    </DialogShell>
  );
}
