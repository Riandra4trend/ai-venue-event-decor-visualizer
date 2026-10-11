import { type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { ArrowLeft, ChevronRight } from 'lucide-react';
import { cn } from '@/lib/cn';

export interface Breadcrumb {
  label: ReactNode;
  to?: string;
}

export interface PageHeaderProps {
  title: ReactNode;
  description?: ReactNode;
  /** Buttons on the right (wrap below the title on phones). */
  actions?: ReactNode;
  /** Back link shown above the title. */
  back?: { to: string; label: string };
  breadcrumbs?: Breadcrumb[];
  /** Status badges next to the title. */
  meta?: ReactNode;
  className?: string;
}

export function PageHeader({ title, description, actions, back, breadcrumbs, meta, className }: PageHeaderProps) {
  const { t } = useTranslation('common');
  return (
    <header className={cn('mb-6 flex flex-col gap-3', className)}>
      {breadcrumbs && breadcrumbs.length > 0 && (
        <nav aria-label={t('nav.breadcrumb')}>
          <ol className="flex flex-wrap items-center gap-1 text-sm text-fg-muted">
            {breadcrumbs.map((b, i) => {
              const last = i === breadcrumbs.length - 1;
              return (
                <li key={i} className="flex items-center gap-1">
                  {b.to && !last ? (
                    <Link to={b.to} className="hover:text-fg hover:underline">
                      {b.label}
                    </Link>
                  ) : (
                    <span aria-current={last ? 'page' : undefined} className={cn(last && 'text-fg')}>
                      {b.label}
                    </span>
                  )}
                  {!last && <ChevronRight className="size-3.5 text-fg-subtle" aria-hidden="true" />}
                </li>
              );
            })}
          </ol>
        </nav>
      )}
      {back && !breadcrumbs?.length && (
        <Link to={back.to} className="inline-flex w-fit items-center gap-1.5 text-sm font-medium text-fg-muted hover:text-fg">
          <ArrowLeft className="size-4" aria-hidden="true" />
          {back.label}
        </Link>
      )}
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="font-display text-2xl font-semibold tracking-tight text-fg sm:text-[1.75rem]">{title}</h1>
            {meta}
          </div>
          {description && <p className="mt-1 max-w-3xl text-sm text-fg-muted sm:text-base">{description}</p>}
        </div>
        {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
      </div>
    </header>
  );
}
