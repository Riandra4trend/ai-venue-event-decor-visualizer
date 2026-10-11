import { useTranslation } from 'react-i18next';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { cn } from '@/lib/cn';
import { formatNumber } from '@/lib/format';

export interface PaginationProps {
  total: number;
  limit: number;
  offset: number;
  onChange: (offset: number) => void;
  /** Page buttons shown on each side of the current page. */
  siblingCount?: number;
  className?: string;
  disabled?: boolean;
}

/** Page list with ellipses, e.g. [1, '…', 4, 5, 6, '…', 20]. */
export function pageItems(page: number, pages: number, siblings = 1): Array<number | 'gap'> {
  if (pages <= 0) return [];
  const max = siblings * 2 + 5;
  if (pages <= max) return Array.from({ length: pages }, (_, i) => i + 1);
  const start = Math.max(2, page - siblings);
  const end = Math.min(pages - 1, page + siblings);
  const items: Array<number | 'gap'> = [1];
  if (start > 2) items.push('gap');
  for (let p = start; p <= end; p++) items.push(p);
  if (end < pages - 1) items.push('gap');
  items.push(pages);
  return items;
}

/** Offset-based pagination for `{items, total, limit, offset}` list endpoints. */
export function Pagination({ total, limit, offset, onChange, siblingCount = 1, className, disabled }: PaginationProps) {
  const { t } = useTranslation('common');
  const safeLimit = Math.max(1, limit);
  const pages = Math.max(1, Math.ceil(Math.max(0, total) / safeLimit));
  const page = Math.min(pages, Math.floor(Math.max(0, offset) / safeLimit) + 1);
  const from = total === 0 ? 0 : (page - 1) * safeLimit + 1;
  const to = Math.min(total, page * safeLimit);
  const go = (p: number) => onChange(Math.max(0, (Math.min(pages, Math.max(1, p)) - 1) * safeLimit));

  const btn =
    'inline-flex h-9 min-w-9 items-center justify-center rounded-md px-2 text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-40';

  return (
    <nav aria-label={t('pagination.label')} className={cn('flex flex-wrap items-center justify-between gap-3', className)}>
      <p className="text-sm text-fg-muted" aria-live="polite">
        {t('pagination.summary', { from: formatNumber(from), to: formatNumber(to), total: formatNumber(total) })}
      </p>
      {pages > 1 && (
        <ul className="flex items-center gap-1">
          <li>
            <button
              type="button"
              className={cn(btn, 'text-fg-muted hover:bg-surface-muted')}
              onClick={() => go(page - 1)}
              disabled={disabled || page <= 1}
              aria-label={t('pagination.previous')}
            >
              <ChevronLeft className="size-4" aria-hidden="true" />
            </button>
          </li>
          {pageItems(page, pages, siblingCount).map((item, i) =>
            item === 'gap' ? (
              <li key={`gap-${i}`} className="px-1 text-fg-subtle" aria-hidden="true">
                …
              </li>
            ) : (
              <li key={item} className="hidden sm:block">
                <button
                  type="button"
                  className={cn(btn, item === page ? 'bg-accent-800 text-white' : 'text-fg-muted hover:bg-surface-muted')}
                  onClick={() => go(item)}
                  disabled={disabled}
                  aria-current={item === page ? 'page' : undefined}
                  aria-label={t('pagination.page', { page: item })}
                >
                  {item}
                </button>
              </li>
            ),
          )}
          <li className="px-2 text-sm text-fg-muted sm:hidden">{t('pagination.pageOf', { page, pages })}</li>
          <li>
            <button
              type="button"
              className={cn(btn, 'text-fg-muted hover:bg-surface-muted')}
              onClick={() => go(page + 1)}
              disabled={disabled || page >= pages}
              aria-label={t('pagination.next')}
            >
              <ChevronRight className="size-4" aria-hidden="true" />
            </button>
          </li>
        </ul>
      )}
    </nav>
  );
}
