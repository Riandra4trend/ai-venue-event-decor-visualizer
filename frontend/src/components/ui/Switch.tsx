import { useId, type ReactNode } from 'react';
import { cn } from '@/lib/cn';

export interface SwitchProps {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  label?: ReactNode;
  description?: ReactNode;
  disabled?: boolean;
  /** Required when there is no visible label. */
  'aria-label'?: string;
  id?: string;
  className?: string;
  size?: 'sm' | 'md';
}

/** On/off toggle (`role="switch"`), keyboard operable with Space/Enter. */
export function Switch({
  checked,
  onCheckedChange,
  label,
  description,
  disabled,
  id,
  className,
  size = 'md',
  ...aria
}: SwitchProps) {
  const autoId = useId();
  const switchId = id ?? `sw${autoId.replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const labelId = label ? `${switchId}-label` : undefined;
  const descId = description ? `${switchId}-desc` : undefined;
  const track = size === 'sm' ? 'h-5 w-9' : 'h-6 w-11';
  const thumb = size === 'sm' ? 'size-4 data-[on=true]:translate-x-4' : 'size-5 data-[on=true]:translate-x-5';

  return (
    <div className={cn('flex items-start justify-between gap-4', className)}>
      {(label || description) && (
        <div className="min-w-0 text-sm">
          {label && (
            <span id={labelId} className={cn('font-medium text-fg', disabled && 'text-fg-subtle')}>
              {label}
            </span>
          )}
          {description && (
            <p id={descId} className="text-fg-muted">
              {description}
            </p>
          )}
        </div>
      )}
      <button
        id={switchId}
        type="button"
        role="switch"
        aria-checked={checked}
        aria-labelledby={labelId}
        aria-describedby={descId}
        aria-label={aria['aria-label']}
        disabled={disabled}
        onClick={() => onCheckedChange(!checked)}
        className={cn(
          'relative inline-flex shrink-0 items-center rounded-full p-0.5 transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-50',
          track,
          checked ? 'bg-accent-800' : 'bg-border-strong',
        )}
      >
        <span
          data-on={checked}
          aria-hidden="true"
          className={cn('rounded-full bg-white shadow-sm transition-transform duration-150', thumb)}
        />
      </button>
    </div>
  );
}
