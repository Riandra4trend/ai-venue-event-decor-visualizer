import { useCallback, useLayoutEffect, useRef, type Ref, type TextareaHTMLAttributes } from 'react';
import { cn } from '@/lib/cn';
import { useFieldControl } from './Field';
import { controlBase, controlInvalid } from './styles';

export interface TextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  invalid?: boolean;
  /** Grow with content up to `maxRows` (default 10). */
  autoResize?: boolean;
  maxRows?: number;
  /** Show "n / maxLength" under the field (requires maxLength). */
  showCount?: boolean;
  ref?: Ref<HTMLTextAreaElement>;
}

export function Textarea({
  invalid,
  autoResize = false,
  maxRows = 10,
  showCount = false,
  rows = 3,
  className,
  ref,
  onChange,
  ...rest
}: TextareaProps) {
  const { invalid: isInvalid, ...props } = useFieldControl(rest, invalid);
  const inner = useRef<HTMLTextAreaElement | null>(null);

  const setRef = useCallback(
    (el: HTMLTextAreaElement | null) => {
      inner.current = el;
      if (typeof ref === 'function') ref(el);
      else if (ref) (ref as { current: HTMLTextAreaElement | null }).current = el;
    },
    [ref],
  );

  const resize = useCallback(() => {
    const el = inner.current;
    if (!el || !autoResize) return;
    el.style.height = 'auto';
    const style = window.getComputedStyle(el);
    const line = Number.parseFloat(style.lineHeight) || 20;
    const padding = Number.parseFloat(style.paddingTop) + Number.parseFloat(style.paddingBottom);
    const border = Number.parseFloat(style.borderTopWidth) + Number.parseFloat(style.borderBottomWidth);
    const max = line * maxRows + padding + border;
    el.style.height = `${Math.min(el.scrollHeight + border, max)}px`;
    el.style.overflowY = el.scrollHeight + border > max ? 'auto' : 'hidden';
  }, [autoResize, maxRows]);

  useLayoutEffect(resize, [resize, props.value]);

  const length = typeof props.value === 'string' ? props.value.length : undefined;
  const max = props.maxLength;

  return (
    <div className="flex flex-col gap-1">
      <textarea
        ref={setRef}
        rows={rows}
        className={cn(controlBase, 'min-h-20 px-3 py-2 text-base leading-6 sm:text-sm', isInvalid && controlInvalid, className)}
        onChange={(e) => {
          onChange?.(e);
          resize();
        }}
        {...props}
      />
      {showCount && max !== undefined && length !== undefined && (
        <p className={cn('self-end text-xs tabular-nums', length >= max ? 'text-danger-700' : 'text-fg-subtle')} aria-live="polite">
          {length} / {max}
        </p>
      )}
    </div>
  );
}
