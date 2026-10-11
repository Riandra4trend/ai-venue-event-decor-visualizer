/**
 * Data table with sortable columns, loading skeleton rows, empty state and optional row click.
 *
 * Client-side sorting by default (`sortValue` per column). For server-side sorting pass `sort` +
 * `onSortChange` and `manualSorting` (rows are then rendered in the given order).
 */
import { useMemo, useState, type KeyboardEvent, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowDown, ArrowUp, ChevronsUpDown } from 'lucide-react';
import { intlLocale } from '@/i18n';
import { cn } from '@/lib/cn';
import { Skeleton } from './Skeleton';

export type SortValue = string | number | boolean | Date | null | undefined;

export interface DataTableColumn<T> {
  id: string;
  header: ReactNode;
  /** Plain-text header for the sort button label when `header` is not a string. */
  headerText?: string;
  cell: (row: T, index: number) => ReactNode;
  /** Enables sorting on this column. */
  sortValue?: (row: T) => SortValue;
  align?: 'left' | 'center' | 'right';
  /** Hide the column on small screens. */
  hideBelow?: 'sm' | 'md' | 'lg';
  className?: string;
  headerClassName?: string;
}

export interface SortState {
  columnId: string;
  direction: 'asc' | 'desc';
}

export interface DataTableProps<T> {
  columns: readonly DataTableColumn<T>[];
  rows: readonly T[] | undefined;
  getRowId: (row: T) => string;
  sort?: SortState | null;
  defaultSort?: SortState | null;
  onSortChange?: (sort: SortState) => void;
  manualSorting?: boolean;
  onRowClick?: (row: T) => void;
  /** Accessible label for clickable rows, e.g. `(row) => t('open', { name: row.name })`. */
  rowLabel?: (row: T) => string;
  loading?: boolean;
  loadingRows?: number;
  empty?: ReactNode;
  /** Screen-reader caption describing the table. */
  caption?: string;
  dense?: boolean;
  className?: string;
}

const hideClass = { sm: 'hidden sm:table-cell', md: 'hidden md:table-cell', lg: 'hidden lg:table-cell' } as const;
const alignClass = { left: 'text-left', center: 'text-center', right: 'text-right' } as const;

/** Null-last comparison for mixed values (numbers, dates, booleans, locale-aware strings). */
export function compareSortValues(a: SortValue, b: SortValue, locale: string = intlLocale()): number {
  const aNull = a === null || a === undefined || a === '';
  const bNull = b === null || b === undefined || b === '';
  if (aNull || bNull) return aNull && bNull ? 0 : aNull ? 1 : -1;
  if (a instanceof Date || b instanceof Date) return new Date(a as Date).getTime() - new Date(b as Date).getTime();
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  if (typeof a === 'boolean' && typeof b === 'boolean') return Number(a) - Number(b);
  return String(a).localeCompare(String(b), locale, { numeric: true, sensitivity: 'base' });
}

export function DataTable<T>({
  columns,
  rows,
  getRowId,
  sort: sortProp,
  defaultSort = null,
  onSortChange,
  manualSorting = false,
  onRowClick,
  rowLabel,
  loading = false,
  loadingRows = 5,
  empty,
  caption,
  dense = false,
  className,
}: DataTableProps<T>) {
  const { t, i18n } = useTranslation('common');
  const [innerSort, setInnerSort] = useState<SortState | null>(defaultSort);
  const sort = sortProp !== undefined ? sortProp : innerSort;

  const sorted = useMemo(() => {
    const list = rows ? [...rows] : [];
    if (manualSorting || !sort) return list;
    const col = columns.find((c) => c.id === sort.columnId);
    if (!col?.sortValue) return list;
    const locale = intlLocale(i18n.language);
    const dir = sort.direction === 'asc' ? 1 : -1;
    return list
      .map((row, index) => ({ row, index }))
      .sort((a, b) => {
        const av = col.sortValue!(a.row);
        const bv = col.sortValue!(b.row);
        const aNull = av === null || av === undefined || av === '';
        const bNull = bv === null || bv === undefined || bv === '';
        if (aNull || bNull) return aNull && bNull ? a.index - b.index : aNull ? 1 : -1; // nulls last both ways
        return compareSortValues(av, bv, locale) * dir || a.index - b.index;
      })
      .map((x) => x.row);
  }, [rows, columns, sort, manualSorting, i18n.language]);

  const toggleSort = (col: DataTableColumn<T>) => {
    const next: SortState =
      sort?.columnId === col.id
        ? { columnId: col.id, direction: sort.direction === 'asc' ? 'desc' : 'asc' }
        : { columnId: col.id, direction: 'asc' };
    if (sortProp === undefined) setInnerSort(next);
    onSortChange?.(next);
  };

  const pad = dense ? 'px-3 py-2' : 'px-4 py-3';
  const showEmpty = !loading && sorted.length === 0;

  return (
    <div className={cn('scrollbar-thin overflow-x-auto rounded-xl border border-border bg-surface', className)}>
      <table className="w-full border-collapse text-sm" aria-busy={loading || undefined}>
        {caption && <caption className="sr-only">{caption}</caption>}
        <thead className="bg-surface-muted">
          <tr>
            {columns.map((col) => {
              const active = sort?.columnId === col.id;
              const ariaSort = col.sortValue ? (active ? (sort!.direction === 'asc' ? 'ascending' : 'descending') : 'none') : undefined;
              const label = col.headerText ?? (typeof col.header === 'string' ? col.header : col.id);
              return (
                <th
                  key={col.id}
                  scope="col"
                  aria-sort={ariaSort}
                  className={cn(
                    'whitespace-nowrap border-b border-border font-semibold text-fg-muted',
                    pad,
                    alignClass[col.align ?? 'left'],
                    col.hideBelow && hideClass[col.hideBelow],
                    col.headerClassName,
                  )}
                >
                  {col.sortValue ? (
                    <button
                      type="button"
                      onClick={() => toggleSort(col)}
                      aria-label={t('table.sortBy', { column: label })}
                      className={cn(
                        'inline-flex items-center gap-1 rounded-sm hover:text-fg',
                        col.align === 'right' && 'flex-row-reverse',
                        active && 'text-fg',
                      )}
                    >
                      {col.header}
                      {active ? (
                        sort!.direction === 'asc' ? (
                          <ArrowUp className="size-3.5" aria-hidden="true" />
                        ) : (
                          <ArrowDown className="size-3.5" aria-hidden="true" />
                        )
                      ) : (
                        <ChevronsUpDown className="size-3.5 opacity-50" aria-hidden="true" />
                      )}
                    </button>
                  ) : (
                    col.header
                  )}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {loading &&
            Array.from({ length: loadingRows }, (_, i) => (
              <tr key={`sk-${i}`} className="border-b border-border last:border-b-0">
                {columns.map((col) => (
                  <td key={col.id} className={cn(pad, col.hideBelow && hideClass[col.hideBelow])}>
                    <Skeleton className="h-4 w-full max-w-40" />
                  </td>
                ))}
              </tr>
            ))}
          {!loading &&
            sorted.map((row, index) => {
              const clickable = !!onRowClick;
              const onKeyDown = (e: KeyboardEvent<HTMLTableRowElement>) => {
                if (clickable && (e.key === 'Enter' || e.key === ' ') && e.target === e.currentTarget) {
                  e.preventDefault();
                  onRowClick?.(row);
                }
              };
              return (
                <tr
                  key={getRowId(row)}
                  tabIndex={clickable ? 0 : undefined}
                  aria-label={clickable && rowLabel ? rowLabel(row) : undefined}
                  onClick={clickable ? () => onRowClick?.(row) : undefined}
                  onKeyDown={clickable ? onKeyDown : undefined}
                  className={cn(
                    'border-b border-border last:border-b-0',
                    clickable && 'cursor-pointer transition-colors hover:bg-surface-muted focus-visible:bg-surface-muted',
                  )}
                >
                  {columns.map((col) => (
                    <td
                      key={col.id}
                      className={cn(
                        'align-middle text-fg',
                        pad,
                        alignClass[col.align ?? 'left'],
                        col.align === 'right' && 'tabular-nums',
                        col.hideBelow && hideClass[col.hideBelow],
                        col.className,
                      )}
                    >
                      {col.cell(row, index)}
                    </td>
                  ))}
                </tr>
              );
            })}
          {showEmpty && (
            <tr>
              <td colSpan={columns.length} className="px-4 py-10 text-center text-fg-muted">
                {empty ?? t('table.empty')}
              </td>
            </tr>
          )}
        </tbody>
      </table>
      {loading && <span className="sr-only" role="status">{t('table.loading')}</span>}
    </div>
  );
}
