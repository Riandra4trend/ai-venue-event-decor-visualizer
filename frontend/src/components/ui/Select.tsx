import { type ReactNode, type Ref, type SelectHTMLAttributes } from 'react';
import { ChevronDown } from 'lucide-react';
import { cn } from '@/lib/cn';
import { useFieldControl } from './Field';
import { controlBase, controlInvalid, controlSizes, type ControlSize } from './styles';

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectProps extends Omit<SelectHTMLAttributes<HTMLSelectElement>, 'size'> {
  options?: readonly SelectOption[];
  /** Adds an empty first option (shown when value is ''). */
  placeholder?: string;
  size?: ControlSize;
  invalid?: boolean;
  children?: ReactNode;
  ref?: Ref<HTMLSelectElement>;
}

/** Native select (best accessibility and mobile pickers), styled like the other controls. */
export function Select({ options, placeholder, size = 'md', invalid, className, children, ref, ...rest }: SelectProps) {
  const { invalid: isInvalid, ...props } = useFieldControl(rest, invalid);
  return (
    <div className="relative">
      <select
        ref={ref}
        className={cn(
          controlBase,
          controlSizes[size],
          'cursor-pointer appearance-none pr-10',
          isInvalid && controlInvalid,
          props.value === '' && placeholder ? 'text-fg-subtle' : undefined,
          className,
        )}
        {...props}
      >
        {placeholder !== undefined && (
          <option value="" disabled={props.required}>
            {placeholder}
          </option>
        )}
        {options?.map((o) => (
          <option key={o.value} value={o.value} disabled={o.disabled}>
            {o.label}
          </option>
        ))}
        {children}
      </select>
      <ChevronDown
        className="pointer-events-none absolute right-3 top-1/2 size-4 -translate-y-1/2 text-fg-subtle"
        aria-hidden="true"
      />
    </div>
  );
}
