import { useTranslation } from 'react-i18next';
import { Languages } from 'lucide-react';
import { normalizeLocale, setLocale, SUPPORTED_LOCALES, type AppLocale } from '@/i18n';
import { cn } from '@/lib/cn';
import { SegmentedControl } from './SegmentedControl';

export interface LanguageSwitcherProps {
  /** `segmented`: compact "ID | EN" toggle (top bars); `select`: full names (forms, settings). */
  variant?: 'segmented' | 'select';
  className?: string;
}

/** Switches the UI language (persisted per device; saved to the profile when signed in). */
export function LanguageSwitcher({ variant = 'segmented', className }: LanguageSwitcherProps) {
  const { t, i18n } = useTranslation('common');
  const current: AppLocale = normalizeLocale(i18n.resolvedLanguage ?? i18n.language) ?? 'id';
  const change = (lng: AppLocale) => {
    void setLocale(lng);
  };

  if (variant === 'select') {
    return (
      <label className={cn('inline-flex items-center gap-2 text-sm text-fg-muted', className)}>
        <Languages className="size-4" aria-hidden="true" />
        <span className="sr-only">{t('language.label')}</span>
        <select
          value={current}
          onChange={(e) => change(e.target.value as AppLocale)}
          className="h-9 cursor-pointer rounded-md border border-border-strong bg-surface px-2 text-sm text-fg"
        >
          {SUPPORTED_LOCALES.map((lng) => (
            <option key={lng} value={lng} lang={lng}>
              {t(`language.${lng}`)}
            </option>
          ))}
        </select>
      </label>
    );
  }

  return (
    <SegmentedControl<AppLocale>
      label={t('language.label')}
      size="sm"
      value={current}
      onValueChange={change}
      className={className}
      options={SUPPORTED_LOCALES.map((lng) => ({
        value: lng,
        label: <span lang={lng}>{t(`language.short.${lng}`)}</span>,
        ariaLabel: t(`language.${lng}`),
      }))}
    />
  );
}
