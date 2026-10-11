import { type InputHTMLAttributes, type Ref } from 'react';
import { cn } from '@/lib/cn';
import { useFieldControl } from './Field';

export interface SliderProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'type' | 'value' | 'onChange'> {
  value: number;
  onValueChange: (value: number) => void;
  min?: number;
  max?: number;
  step?: number;
  /** Text announced/shown for the value, e.g. `(v) => `${Math.round(v * 100)}%``. */
  formatValue?: (value: number) => string;
  showValue?: boolean;
  ref?: Ref<HTMLInputElement>;
}

/** Native range input (keyboard, touch and screen-reader support built in). */
export function Slider({
  value,
  onValueChange,
  min = 0,
  max = 100,
  step = 1,
  formatValue,
  showValue = false,
  className,
  ref,
  ...rest
}: SliderProps) {
  const { invalid: _invalid, ...props } = useFieldControl(rest);
  void _invalid;
  const pct = max > min ? ((value - min) / (max - min)) * 100 : 0;
  const text = formatValue ? formatValue(value) : String(value);
  return (
    <div className={cn('flex items-center gap-3', className)}>
      <input
        ref={ref}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        aria-valuetext={formatValue ? text : undefined}
        onChange={(e) => onValueChange(Number(e.target.value))}
        className="h-2 w-full cursor-pointer appearance-none rounded-full bg-surface-sunken accent-accent-800 disabled:cursor-not-allowed disabled:opacity-50"
        style={{
          background: `linear-gradient(to right, var(--color-accent-800) 0%, var(--color-accent-800) ${pct}%, var(--color-surface-sunken) ${pct}%, var(--color-surface-sunken) 100%)`,
        }}
        {...props}
      />
      {showValue && <output className="min-w-12 text-right text-sm tabular-nums text-fg-muted">{text}</output>}
    </div>
  );
}
