import { type HTMLAttributes, type ReactNode } from 'react';
import { cn } from '@/lib/cn';

export type BadgeTone = 'neutral' | 'accent' | 'gold' | 'success' | 'warning' | 'danger' | 'info';

const soft: Record<BadgeTone, string> = {
  neutral: 'bg-surface-muted text-fg-muted ring-border',
  accent: 'bg-accent-50 text-accent-800 ring-accent-200',
  gold: 'bg-gold-50 text-gold-800 ring-gold-200',
  success: 'bg-success-50 text-success-800 ring-success-200',
  warning: 'bg-warning-50 text-warning-800 ring-warning-200',
  danger: 'bg-danger-50 text-danger-800 ring-danger-200',
  info: 'bg-info-50 text-info-800 ring-info-200',
};

const solid: Record<BadgeTone, string> = {
  neutral: 'bg-surface-inverse text-fg-inverse ring-transparent',
  accent: 'bg-accent-800 text-white ring-transparent',
  gold: 'bg-gold-700 text-white ring-transparent',
  success: 'bg-success-700 text-white ring-transparent',
  warning: 'bg-warning-700 text-white ring-transparent',
  danger: 'bg-danger-700 text-white ring-transparent',
  info: 'bg-info-700 text-white ring-transparent',
};

const dots: Record<BadgeTone, string> = {
  neutral: 'bg-fg-subtle',
  accent: 'bg-accent-700',
  gold: 'bg-gold-500',
  success: 'bg-success-600',
  warning: 'bg-warning-500',
  danger: 'bg-danger-600',
  info: 'bg-info-600',
};

export interface BadgeProps extends HTMLAttributes<HTMLSpanElement> {
  tone?: BadgeTone;
  variant?: 'soft' | 'solid';
  size?: 'sm' | 'md';
  dot?: boolean;
  icon?: ReactNode;
}

export function Badge({ tone = 'neutral', variant = 'soft', size = 'sm', dot, icon, className, children, ...props }: BadgeProps) {
  return (
    <span
      className={cn(
        'inline-flex max-w-full items-center gap-1 whitespace-nowrap rounded-full font-medium ring-1 ring-inset [&_svg]:size-3.5',
        size === 'sm' ? 'h-6 px-2 text-xs' : 'h-7 px-2.5 text-sm',
        variant === 'solid' ? solid[tone] : soft[tone],
        className,
      )}
      {...props}
    >
      {dot && <span className={cn('size-1.5 rounded-full', dots[tone])} aria-hidden="true" />}
      {icon}
      <span className="truncate">{children}</span>
    </span>
  );
}
