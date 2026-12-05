import { useEffect, useId, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check } from 'lucide-react';
import { normalizeHex, readableTextColor } from '@/lib/color';
import { cn } from '@/lib/cn';
import { useFieldControl } from './Field';
import { controlBase, controlInvalid, controlSizes } from './styles';

export interface ColorInputProps {
  /** Current color `#RRGGBB` ('' when empty and `allowEmpty`). */
  value: string;
  /** Receives normalized `#RRGGBB` values only (or '' when cleared with `allowEmpty`). */
  onChange: (hex: string) => void;
  /** Preset colors offered as one-tap swatches (e.g. the theme palette or brand colors). */
  swatches?: readonly string[];
  allowEmpty?: boolean;
  disabled?: boolean;
  invalid?: boolean;
  id?: string;
  name?: string;
  className?: string;
  'aria-describedby'?: string;
}

/**
 * Hex color field: swatch (opens the native color picker), hex text input with validation, and optional
 * preset swatches. Partial input is kept as a draft and only valid colors are emitted; leaving the field
 * with an invalid draft restores the last valid color and explains why (until the next edit).
 */
export function ColorInput({
  value,
  onChange,
  swatches,
  allowEmpty = false,
  disabled,
  invalid,
  id,
  name,
  className,
  ...aria
}: ColorInputProps) {
  const { t } = useTranslation('common');
  const field = useFieldControl({ id, 'aria-describedby': aria['aria-describedby'] }, invalid);
  const errorId = `${useId().replace(/[^a-zA-Z0-9_-]/g, '')}-hex-error`;
  const normalized = normalizeHex(value);
  const [draft, setDraft] = useState(normalized ?? value ?? '');
  const [focused, setFocused] = useState(false);
  /** The last edit was invalid and has been reverted on blur, so tell the user why. */
  const [rejected, setRejected] = useState(false);

  useEffect(() => {
    if (!focused) setDraft(normalizeHex(value) ?? value ?? '');
  }, [value, focused]);

  const draftValid = draft.trim() === '' ? allowEmpty : !!normalizeHex(draft);
  const showError = rejected && !focused;
  const showInvalid = field.invalid || showError || (!draftValid && draft.replace('#', '').length >= 6);

  const commit = (text: string) => {
    setRejected(false);
    setDraft(text);
    const hex = normalizeHex(text);
    if (hex && /^#?[0-9a-f]{6}$/i.test(text.trim())) onChange(hex);
    else if (allowEmpty && text.trim() === '') onChange('');
  };

  return (
    <div className={cn('flex flex-col gap-2', className)}>
      <div className="flex items-center gap-2">
        <span
          className={cn(
            'relative inline-flex size-10 shrink-0 overflow-hidden rounded-md border border-border-strong shadow-xs',
            !normalized && 'checkerboard',
            disabled && 'opacity-50',
          )}
          style={normalized ? { backgroundColor: normalized } : undefined}
        >
          <input
            type="color"
            aria-label={t('color.picker')}
            value={(normalized ?? '#000000').toLowerCase()}
            disabled={disabled}
            onChange={(e) => {
              const hex = normalizeHex(e.target.value);
              if (hex) {
                setRejected(false);
                setDraft(hex);
                onChange(hex);
              }
            }}
            className="absolute inset-0 size-full cursor-pointer opacity-0 disabled:cursor-not-allowed"
          />
        </span>
        <input
          id={field.id}
          name={name}
          type="text"
          inputMode="text"
          autoComplete="off"
          spellCheck={false}
          maxLength={7}
          placeholder="#9F1239"
          disabled={disabled}
          value={draft}
          aria-invalid={showInvalid || undefined}
          aria-describedby={[field['aria-describedby'], showError ? errorId : undefined].filter(Boolean).join(' ') || undefined}
          onFocus={() => setFocused(true)}
          onBlur={() => {
            setFocused(false);
            if (!draftValid) {
              setDraft(normalizeHex(value) ?? (allowEmpty ? '' : value));
              setRejected(true);
            } else {
              const hex = normalizeHex(draft);
              if (hex) {
                setDraft(hex);
                if (hex !== normalized) onChange(hex);
              }
            }
          }}
          onChange={(e) => commit(e.target.value.startsWith('#') || e.target.value === '' ? e.target.value : `#${e.target.value}`)}
          className={cn(controlBase, controlSizes.md, 'w-32 font-mono uppercase', showInvalid && controlInvalid)}
        />
      </div>
      {showError && (
        <p id={errorId} role="alert" className="text-sm text-danger-700">
          {t('color.invalid')}
        </p>
      )}
      {swatches && swatches.length > 0 && (
        <div role="group" aria-label={t('color.swatches')} className="flex flex-wrap gap-1.5">
          {swatches.map((s) => {
            const hex = normalizeHex(s);
            if (!hex) return null;
            const selected = hex === normalized;
            return (
              <button
                key={hex}
                type="button"
                disabled={disabled}
                aria-pressed={selected}
                aria-label={t('color.swatch', { color: hex })}
                title={hex}
                onClick={() => {
                  setRejected(false);
                  setDraft(hex);
                  onChange(hex);
                }}
                className={cn(
                  'inline-flex size-8 items-center justify-center rounded-full border border-black/10 shadow-xs transition-transform hover:scale-110 disabled:cursor-not-allowed disabled:opacity-50',
                  selected && 'ring-2 ring-accent-700 ring-offset-2',
                )}
                style={{ backgroundColor: hex }}
              >
                {selected && <Check className="size-4" style={{ color: readableTextColor(hex) }} aria-hidden="true" />}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
