import { useTranslation } from 'react-i18next';
import { cn } from '@/lib/cn';

export interface ProgressBarProps {
  /** 0..1, or null/undefined for an indeterminate bar. */
  value?: number | null;
  label?: string;
  /** Show the label and percentage above the bar. */
  showLabel?: boolean;
  tone?: 'accent' | 'gold' | 'success' | 'danger';
  size?: 'sm' | 'md';
  className?: string;
}

const tones = { accent: 'bg-accent-700', gold: 'bg-gold-500', success: 'bg-success-600', danger: 'bg-danger-600' } as const;

export function ProgressBar({ value, label, showLabel = false, tone = 'accent', size = 'md', className }: ProgressBarProps) {
  const { t } = useTranslation('common');
  const determinate = typeof value === 'number' && Number.isFinite(value);
  const pct = determinate ? Math.round(Math.min(1, Math.max(0, value)) * 100) : 0;
  const name = label ?? t('progress.label');
  return (
    <div className={cn('flex flex-col gap-1.5', className)}>
      {showLabel && (
        <div className="flex items-center justify-between gap-2 text-sm">
          <span className="truncate text-fg-muted">{name}</span>
          {determinate && <span className="tabular-nums text-fg">{t('progress.percent', { value: pct })}</span>}
        </div>
      )}
      <div
        role="progressbar"
        aria-label={name}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={determinate ? pct : undefined}
        aria-valuetext={determinate ? t('progress.percent', { value: pct }) : undefined}
        className={cn('relative w-full overflow-hidden rounded-full bg-surface-sunken', size === 'sm' ? 'h-1.5' : 'h-2.5')}
      >
        {determinate ? (
          <div className={cn('h-full rounded-full transition-[width] duration-300 ease-out', tones[tone])} style={{ width: `${pct}%` }} />
        ) : (
          <div className={cn('absolute inset-y-0 w-2/5 animate-indeterminate rounded-full', tones[tone])} />
        )}
      </div>
    </div>
  );
}
