import { type ReactNode } from 'react';
import { cn } from '@/lib/cn';

/** Centered full-content status view (404, 403, errors, loading the session). */
export function StatusPage({
  icon,
  code,
  title,
  message,
  actions,
  tone = 'neutral',
  className,
}: {
  icon: ReactNode;
  code?: string;
  title: ReactNode;
  message?: ReactNode;
  actions?: ReactNode;
  tone?: 'neutral' | 'danger';
  className?: string;
}) {
  return (
    <div className={cn('flex min-h-[60dvh] flex-col items-center justify-center px-4 py-16 text-center', className)}>
      <div
        className={cn(
          'mb-5 flex size-16 items-center justify-center rounded-full [&_svg]:size-8',
          tone === 'danger' ? 'bg-danger-50 text-danger-700' : 'bg-gold-50 text-gold-700',
        )}
        aria-hidden="true"
      >
        {icon}
      </div>
      {code && <p className="font-display text-sm font-semibold tracking-widest text-gold-700">{code}</p>}
      <h1 className="mt-1 font-display text-2xl font-semibold text-fg sm:text-3xl">{title}</h1>
      {message && <p className="mt-3 max-w-lg text-fg-muted">{message}</p>}
      {actions && <div className="mt-8 flex flex-wrap items-center justify-center gap-3">{actions}</div>}
    </div>
  );
}
