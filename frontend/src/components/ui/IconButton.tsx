import { type ButtonHTMLAttributes, type ReactNode, type Ref } from 'react';
import { cn } from '@/lib/cn';
import { Spinner } from './Spinner';

const variants = {
  ghost: 'text-fg-muted hover:bg-surface-muted hover:text-fg active:bg-surface-sunken',
  secondary: 'bg-surface text-fg border border-border-strong shadow-xs hover:bg-surface-muted',
  primary: 'bg-accent text-accent-fg hover:bg-accent-hover',
  danger: 'text-danger-700 hover:bg-danger-50',
  overlay: 'bg-surface-inverse/70 text-white backdrop-blur-sm hover:bg-surface-inverse/85',
} as const;

const sizes = { sm: 'size-8 rounded-md', md: 'size-10 rounded-md', lg: 'size-12 rounded-lg' } as const;

export interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'children'> {
  /** Accessible name (also shown as tooltip). Required: icon-only buttons need a label. */
  label: string;
  icon: ReactNode;
  variant?: keyof typeof variants;
  size?: keyof typeof sizes;
  loading?: boolean;
  /** For toggle buttons. */
  pressed?: boolean;
  ref?: Ref<HTMLButtonElement>;
}

export function IconButton({
  label,
  icon,
  variant = 'ghost',
  size = 'md',
  loading,
  pressed,
  className,
  disabled,
  type = 'button',
  ref,
  ...rest
}: IconButtonProps) {
  return (
    <button
      ref={ref}
      type={type}
      aria-label={label}
      title={label}
      aria-pressed={pressed}
      aria-busy={loading || undefined}
      disabled={disabled || loading}
      className={cn(
        'inline-flex shrink-0 items-center justify-center transition-colors duration-150 disabled:cursor-not-allowed disabled:opacity-50 [&_svg]:size-5',
        size === 'sm' && '[&_svg]:size-4',
        variants[variant],
        sizes[size],
        pressed && 'bg-accent-50 text-accent-800 hover:bg-accent-100',
        className,
      )}
      {...rest}
    >
      {loading ? <Spinner size="sm" decorative /> : icon}
    </button>
  );
}
