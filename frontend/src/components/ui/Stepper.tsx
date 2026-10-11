import { type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Check } from 'lucide-react';
import { cn } from '@/lib/cn';

export interface StepItem {
  id: string;
  label: ReactNode;
  description?: ReactNode;
  optional?: boolean;
}

export interface StepperProps {
  steps: readonly StepItem[];
  /** Index of the current step. */
  current: number;
  /** Indices of completed steps (default: all steps before `current`). */
  completed?: ReadonlySet<number> | number[];
  /** Makes completed/current steps clickable. */
  onStepClick?: (index: number) => void;
  orientation?: 'horizontal' | 'vertical';
  className?: string;
}

/** Progress through a multi-step flow (capture wizards, setup). Phones show a compact "Step 2 of 6". */
export function Stepper({ steps, current, completed, onStepClick, orientation = 'horizontal', className }: StepperProps) {
  const { t } = useTranslation('common');
  const doneSet = completed instanceof Set ? completed : new Set(Array.isArray(completed) ? completed : steps.map((_, i) => i).filter((i) => i < current));
  const safeCurrent = Math.min(Math.max(current, 0), Math.max(steps.length - 1, 0));

  return (
    <nav aria-label={t('stepper.label')} className={className}>
      <p className={cn('mb-2 text-sm font-medium text-fg-muted', orientation === 'horizontal' && 'sm:hidden')}>
        {t('stepper.step', { current: safeCurrent + 1, total: steps.length })}
        {steps[safeCurrent] && <span className="text-fg"> — {steps[safeCurrent]!.label}</span>}
      </p>
      <ol
        className={cn(
          orientation === 'horizontal' ? 'hidden items-start gap-2 sm:flex' : 'flex flex-col gap-1',
        )}
      >
        {steps.map((step, i) => {
          const isDone = doneSet.has(i) && i !== safeCurrent;
          const isCurrent = i === safeCurrent;
          const clickable = !!onStepClick && (isDone || isCurrent);
          const state = isCurrent ? t('stepper.current') : isDone ? t('stepper.completed') : t('stepper.upcoming');
          const content = (
            <>
              <span
                className={cn(
                  'flex size-7 shrink-0 items-center justify-center rounded-full border text-xs font-semibold',
                  isDone && 'border-accent-800 bg-accent-800 text-white',
                  isCurrent && 'border-accent-800 bg-accent-50 text-accent-800',
                  !isDone && !isCurrent && 'border-border-strong bg-surface text-fg-subtle',
                )}
                aria-hidden="true"
              >
                {isDone ? <Check className="size-4" /> : i + 1}
              </span>
              <span className="min-w-0 text-left">
                <span className={cn('block text-sm font-medium', isCurrent ? 'text-fg' : 'text-fg-muted')}>{step.label}</span>
                {step.description && <span className="block text-xs text-fg-subtle">{step.description}</span>}
                <span className="sr-only">({state})</span>
              </span>
            </>
          );
          return (
            <li
              key={step.id}
              className={cn('flex min-w-0 items-center gap-2', orientation === 'horizontal' && 'flex-1')}
              aria-current={isCurrent ? 'step' : undefined}
            >
              {clickable ? (
                <button type="button" onClick={() => onStepClick?.(i)} className="flex min-w-0 items-center gap-2 rounded-md p-1 hover:bg-surface-muted">
                  {content}
                </button>
              ) : (
                <div className="flex min-w-0 items-center gap-2 p-1">{content}</div>
              )}
              {orientation === 'horizontal' && i < steps.length - 1 && (
                <span className={cn('h-px min-w-4 flex-1', isDone ? 'bg-accent-800' : 'bg-border-strong')} aria-hidden="true" />
              )}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
