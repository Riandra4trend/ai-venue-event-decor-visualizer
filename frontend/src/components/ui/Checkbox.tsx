import { useEffect, useId, useRef, type InputHTMLAttributes, type ReactNode, type Ref } from 'react';
import { cn } from '@/lib/cn';

export interface CheckboxProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'type'> {
  label?: ReactNode;
  description?: ReactNode;
  indeterminate?: boolean;
  invalid?: boolean;
  ref?: Ref<HTMLInputElement>;
}

export function Checkbox({ label, description, indeterminate = false, invalid, className, id, ref, ...rest }: CheckboxProps) {
  const autoId = useId();
  const inputId = id ?? `cb${autoId.replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const descId = description ? `${inputId}-desc` : undefined;
  const inner = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (inner.current) inner.current.indeterminate = indeterminate;
  }, [indeterminate]);

  return (
    <div className={cn('flex items-start gap-3', className)}>
      <input
        ref={(el) => {
          inner.current = el;
          if (typeof ref === 'function') ref(el);
          else if (ref) (ref as { current: HTMLInputElement | null }).current = el;
        }}
        id={inputId}
        type="checkbox"
        aria-describedby={descId}
        aria-invalid={invalid || undefined}
        className={cn(
          'mt-0.5 size-5 shrink-0 cursor-pointer rounded border-border-strong accent-accent-800 disabled:cursor-not-allowed disabled:opacity-50 sm:size-4',
          invalid && 'outline outline-2 outline-danger-600',
        )}
        {...rest}
      />
      {(label || description) && (
        <div className="min-w-0 text-sm">
          {label && (
            <label htmlFor={inputId} className={cn('cursor-pointer font-medium text-fg', rest.disabled && 'cursor-not-allowed text-fg-subtle')}>
              {label}
            </label>
          )}
          {description && (
            <p id={descId} className="text-fg-muted">
              {description}
            </p>
          )}
        </div>
      )}
    </div>
  );
}
