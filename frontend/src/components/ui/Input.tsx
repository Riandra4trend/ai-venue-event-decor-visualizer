import { type InputHTMLAttributes, type ReactNode, type Ref } from 'react';
import { cn } from '@/lib/cn';
import { useFieldControl } from './Field';
import { controlBase, controlInvalid, controlSizes, type ControlSize } from './styles';

export interface InputProps extends Omit<InputHTMLAttributes<HTMLInputElement>, 'size'> {
  size?: ControlSize;
  invalid?: boolean;
  /** Icon or text inside the left edge (e.g. a search icon or "Rp"). */
  leading?: ReactNode;
  /** Icon, unit or button inside the right edge (e.g. "m", a clear button). */
  trailing?: ReactNode;
  /** Classes for the outer wrapper (when leading/trailing are used). */
  wrapperClassName?: string;
  ref?: Ref<HTMLInputElement>;
}

export function Input({ size = 'md', invalid, leading, trailing, className, wrapperClassName, ref, ...rest }: InputProps) {
  const { invalid: isInvalid, ...props } = useFieldControl(rest, invalid);
  const input = (
    <input
      ref={ref}
      className={cn(
        controlBase,
        controlSizes[size],
        isInvalid && controlInvalid,
        leading ? 'pl-10' : undefined,
        trailing ? 'pr-11' : undefined,
        className,
      )}
      {...props}
    />
  );
  if (!leading && !trailing) return input;
  return (
    <div className={cn('relative', wrapperClassName)}>
      {leading && (
        <span className="pointer-events-none absolute inset-y-0 left-0 flex w-10 items-center justify-center text-sm text-fg-subtle [&_svg]:size-4">
          {leading}
        </span>
      )}
      {input}
      {trailing && (
        <span className="absolute inset-y-0 right-0 flex min-w-10 items-center justify-center pr-1 text-sm text-fg-subtle [&_svg]:size-4">
          {trailing}
        </span>
      )}
    </div>
  );
}
