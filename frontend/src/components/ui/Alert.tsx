import { type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { CircleAlert, CircleCheck, Info, TriangleAlert, X } from 'lucide-react';
import { cn } from '@/lib/cn';

export type AlertTone = 'info' | 'success' | 'warning' | 'danger' | 'neutral';

const tones: Record<AlertTone, { box: string; icon: ReactNode }> = {
  info: { box: 'border-info-200 bg-info-50 text-info-800', icon: <Info aria-hidden="true" /> },
  success: { box: 'border-success-200 bg-success-50 text-success-800', icon: <CircleCheck aria-hidden="true" /> },
  warning: { box: 'border-warning-200 bg-warning-50 text-warning-800', icon: <TriangleAlert aria-hidden="true" /> },
  danger: { box: 'border-danger-200 bg-danger-50 text-danger-800', icon: <CircleAlert aria-hidden="true" /> },
  neutral: { box: 'border-border bg-surface-muted text-fg', icon: <Info aria-hidden="true" /> },
};

export interface AlertProps {
  tone?: AlertTone;
  title?: ReactNode;
  children?: ReactNode;
  icon?: ReactNode | false;
  action?: ReactNode;
  onDismiss?: () => void;
  className?: string;
  /** `alert` interrupts screen readers (errors); default `status` is polite. */
  role?: 'alert' | 'status';
}

/** Inline message box for page-level notices, warnings and form errors. */
export function Alert({ tone = 'info', title, children, icon, action, onDismiss, className, role }: AlertProps) {
  const { t } = useTranslation('common');
  const cfg = tones[tone];
  return (
    <div
      role={role ?? (tone === 'danger' ? 'alert' : 'status')}
      className={cn('flex gap-3 rounded-lg border px-4 py-3 text-sm [&>svg]:size-5', cfg.box, className)}
    >
      {icon !== false && <span className="mt-0.5 shrink-0 [&_svg]:size-5">{icon ?? cfg.icon}</span>}
      <div className="min-w-0 flex-1">
        {title && <p className="font-semibold">{title}</p>}
        {children && <div className={cn(title && 'mt-0.5', 'opacity-95')}>{children}</div>}
        {action && <div className="mt-2">{action}</div>}
      </div>
      {onDismiss && (
        <button
          type="button"
          onClick={onDismiss}
          aria-label={t('actions.dismiss')}
          className="-m-1 inline-flex size-7 shrink-0 items-center justify-center rounded-md opacity-70 hover:bg-black/5 hover:opacity-100"
        >
          <X className="size-4" aria-hidden="true" />
        </button>
      )}
    </div>
  );
}
