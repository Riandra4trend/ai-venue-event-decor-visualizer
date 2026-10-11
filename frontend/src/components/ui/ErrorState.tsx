import { type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { CircleAlert, FileQuestion, RefreshCw, ShieldAlert, WifiOff } from 'lucide-react';
import { getErrorMessage, isApiError } from '@/api/errors';
import { cn } from '@/lib/cn';
import { Button } from './Button';

export interface ErrorStateProps {
  error?: unknown;
  title?: ReactNode;
  message?: ReactNode;
  /** Shows a "Try again" button. */
  onRetry?: () => void;
  retrying?: boolean;
  action?: ReactNode;
  compact?: boolean;
  className?: string;
}

/** Error panel with a retry action; picks wording/icon from the error (offline, 403, 404, other). */
export function ErrorState({ error, title, message, onRetry, retrying, action, compact, className }: ErrorStateProps) {
  const { t } = useTranslation('common');
  const api = isApiError(error) ? error : null;
  let icon = <CircleAlert />;
  let heading: ReactNode = title;
  if (api?.isNetworkError || api?.isTimeout) {
    icon = <WifiOff />;
  } else if (api?.isForbidden) {
    icon = <ShieldAlert />;
    heading ??= t('pages.forbidden.title');
  } else if (api?.isNotFound) {
    icon = <FileQuestion />;
    heading ??= t('pages.notFound.title');
  }
  heading ??= t('pages.error.title');
  const text = message ?? (error !== undefined ? getErrorMessage(error) : t('errors.generic'));

  return (
    <div
      role="alert"
      className={cn(
        'flex flex-col items-center justify-center text-center',
        compact ? 'gap-2 px-4 py-6' : 'gap-3 rounded-xl border border-border bg-surface px-6 py-12',
        className,
      )}
    >
      <div
        className={cn('flex items-center justify-center rounded-full bg-danger-50 text-danger-700 [&_svg]:size-6', compact ? 'size-10' : 'size-14')}
        aria-hidden="true"
      >
        {icon}
      </div>
      <h3 className={cn('font-semibold text-fg', compact ? 'text-sm' : 'text-base')}>{heading}</h3>
      <p className="max-w-md text-sm text-fg-muted">{text}</p>
      {api?.requestId && <p className="font-mono text-xs text-fg-subtle">
          {t('errors.requestId')}: {api.requestId}
        </p>}
      {(onRetry || action) && (
        <div className="mt-2 flex flex-wrap items-center justify-center gap-2">
          {onRetry && (
            <Button variant="secondary" onClick={onRetry} loading={retrying} leftIcon={<RefreshCw className="size-4" aria-hidden="true" />}>
              {t('actions.retry')}
            </Button>
          )}
          {action}
        </div>
      )}
    </div>
  );
}
