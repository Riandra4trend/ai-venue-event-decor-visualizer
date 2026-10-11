import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/cn';

const sizes = { xs: 'size-3.5', sm: 'size-4', md: 'size-5', lg: 'size-8', xl: 'size-10' } as const;

export interface SpinnerProps {
  size?: keyof typeof sizes;
  /** Accessible label; defaults to "Loading". Pass `decorative` inside labelled controls. */
  label?: string;
  /** Hide from assistive tech (e.g. inside a button that already says "Saving…"). */
  decorative?: boolean;
  className?: string;
}

export function Spinner({ size = 'md', label, decorative = false, className }: SpinnerProps) {
  const { t } = useTranslation('common');
  const svg = (
    <svg
      className={cn('animate-spin text-current', sizes[size], className)}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="9.5" stroke="currentColor" strokeOpacity="0.2" strokeWidth="3" />
      <path d="M21.5 12a9.5 9.5 0 0 0-9.5-9.5" stroke="currentColor" strokeWidth="3" strokeLinecap="round" />
    </svg>
  );
  if (decorative) return svg;
  return (
    <span role="status" className="inline-flex items-center">
      {svg}
      <span className="sr-only">{label ?? t('spinner.label')}</span>
    </span>
  );
}

/** Centered spinner for a page/section that is loading. */
export function LoadingBlock({ label, className }: { label?: string; className?: string }) {
  const { t } = useTranslation('common');
  return (
    <div className={cn('flex min-h-40 flex-col items-center justify-center gap-3 text-fg-muted', className)}>
      <Spinner size="lg" decorative className="text-accent-700" />
      <p role="status" className="text-sm">
        {label ?? t('states.loading')}
      </p>
    </div>
  );
}
