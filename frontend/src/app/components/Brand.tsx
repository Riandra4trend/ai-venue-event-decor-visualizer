import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { cn } from '@/lib/cn';

/** App logo + wordmark (links home). The last word of the app name is set in gold. */
export function Brand({ compact = false, className, to = '/' }: { compact?: boolean; className?: string; to?: string }) {
  const { t } = useTranslation('common');
  const name = t('appName');
  const cut = name.lastIndexOf(' ');
  const head = cut > 0 ? name.slice(0, cut) : name;
  const tail = cut > 0 ? name.slice(cut + 1) : '';
  return (
    <Link to={to} className={cn('inline-flex items-center gap-2.5 rounded-md text-fg', className)} aria-label={name}>
      <img src="/favicon.svg" alt="" className="size-8 shrink-0" width={32} height={32} />
      {!compact && (
        <span className="font-display text-lg font-semibold leading-none tracking-tight" aria-hidden="true">
          {head} {tail && <span className="text-gold-700">{tail}</span>}
        </span>
      )}
    </Link>
  );
}
