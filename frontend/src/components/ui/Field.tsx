/**
 * Field — label + control + hint + error, with ids and ARIA wired automatically.
 *
 *   <Field label={t('fields.email')} error={errors.email} required>
 *     <Input type="email" value={email} onChange={…} />
 *   </Field>
 *
 * Controls (Input, Textarea, Select, ColorInput, Slider) read the field context via `useFieldControl`,
 * so they get `id`, `aria-describedby`, `aria-invalid` and `required` without extra props.
 */
import { createContext, useContext, useId, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { CircleAlert } from 'lucide-react';
import { cn } from '@/lib/cn';

interface FieldContextValue {
  id: string;
  describedBy: string | undefined;
  invalid: boolean;
  required: boolean;
  labelId: string;
}

const FieldContext = createContext<FieldContextValue | null>(null);

export function useFieldContext(): FieldContextValue | null {
  return useContext(FieldContext);
}

interface ControlA11yProps {
  id?: string;
  'aria-describedby'?: string;
  'aria-invalid'?: boolean | 'true' | 'false' | 'grammar' | 'spelling';
  required?: boolean;
}

/** Merges field context into a control's props (explicit props win). */
export function useFieldControl<P extends ControlA11yProps>(props: P, invalidProp?: boolean): P & { invalid: boolean } {
  const field = useContext(FieldContext);
  const invalid = invalidProp ?? field?.invalid ?? false;
  const describedBy = [props['aria-describedby'], field?.describedBy].filter(Boolean).join(' ') || undefined;
  return {
    ...props,
    id: props.id ?? field?.id,
    'aria-describedby': describedBy,
    'aria-invalid': invalid || props['aria-invalid'] || undefined,
    required: props.required ?? field?.required,
    invalid,
  };
}

export interface FieldProps {
  label?: ReactNode;
  /** Visually hide the label (still announced). */
  labelHidden?: boolean;
  hint?: ReactNode;
  error?: ReactNode;
  required?: boolean;
  /** Shows "(optional)" after the label. */
  optional?: boolean;
  id?: string;
  className?: string;
  /** Extra element aligned right of the label (e.g. a "Forgot?" link or a counter). */
  labelAside?: ReactNode;
  children: ReactNode;
}

export function Field({
  label,
  labelHidden,
  hint,
  error,
  required = false,
  optional = false,
  id,
  className,
  labelAside,
  children,
}: FieldProps) {
  const { t } = useTranslation('common');
  const autoId = useId();
  const controlId = id ?? `f${autoId.replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const hintId = hint ? `${controlId}-hint` : undefined;
  const errorId = error ? `${controlId}-error` : undefined;
  const labelId = `${controlId}-label`;
  const value: FieldContextValue = {
    id: controlId,
    describedBy: [errorId, hintId].filter(Boolean).join(' ') || undefined,
    invalid: !!error,
    required,
    labelId,
  };

  return (
    <FieldContext.Provider value={value}>
      <div className={cn('flex flex-col gap-1.5', className)}>
        {(label || labelAside) && (
          <div className={cn('flex items-baseline justify-between gap-2', labelHidden && 'sr-only')}>
            {label && (
              <label id={labelId} htmlFor={controlId} className="text-sm font-medium text-fg">
                {label}
                {required && (
                  <span className="ml-0.5 text-danger-700" aria-hidden="true">
                    *
                  </span>
                )}
                {optional && !required && (
                  <span className="ml-1 font-normal text-fg-subtle">({t('states.optional').toLowerCase()})</span>
                )}
              </label>
            )}
            {labelAside && <div className="text-sm">{labelAside}</div>}
          </div>
        )}
        {children}
        {error && (
          <p id={errorId} className="flex items-start gap-1.5 text-sm text-danger-700" role="alert">
            <CircleAlert className="mt-0.5 size-4 shrink-0" aria-hidden="true" />
            <span>{error}</span>
          </p>
        )}
        {hint && (
          <p id={hintId} className="text-sm text-fg-muted">
            {hint}
          </p>
        )}
      </div>
    </FieldContext.Provider>
  );
}

/** Fieldset with a legend for grouped controls (radios, checkbox groups). */
export function FieldGroup({
  legend,
  description,
  children,
  className,
}: {
  legend: ReactNode;
  description?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <fieldset className={cn('flex flex-col gap-3', className)}>
      <legend className="text-sm font-semibold text-fg">{legend}</legend>
      {description && <p className="-mt-2 text-sm text-fg-muted">{description}</p>}
      {children}
    </fieldset>
  );
}
