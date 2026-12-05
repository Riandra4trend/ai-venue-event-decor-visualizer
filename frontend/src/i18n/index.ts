/**
 * i18n bootstrap (i18next + react-i18next).
 *
 * - Every `src/i18n/locales/<lng>/<namespace>.json` is bundled eagerly via `import.meta.glob`, so a
 *   feature adds a namespace just by dropping `locales/en/<ns>.json` + `locales/id/<ns>.json`.
 * - Default locale `id`, fallback `en`; keys missing in a namespace fall back to `common`.
 * - The chosen language is persisted in localStorage (`dv.locale`) and mirrored to `<html lang>`.
 * - The API client sends `Accept-Language: getLocale()` with every request.
 *
 * Usage in components: `const { t } = useTranslation('venues'); t('title')`, or `t('common:actions.save')`.
 */
import i18n, { type Resource } from 'i18next';
import { initReactI18next } from 'react-i18next';
import { LOG_EVENT, LOG_THROTTLE_MS, logger } from '@/lib/logger';
import { readString, STORAGE_KEYS, writeString } from '@/lib/storage';

export const SUPPORTED_LOCALES = ['id', 'en'] as const;
export type AppLocale = (typeof SUPPORTED_LOCALES)[number];
export const DEFAULT_LOCALE: AppLocale = 'id';
export const FALLBACK_LOCALE: AppLocale = 'en';

type LocaleModules = Record<string, unknown>;

/**
 * Turns `{ './locales/en/common.json': {...} }` into i18next resources `{ en: { common: {...} } }`.
 * Files outside the `<lng>/<ns>.json` pattern, unsupported languages and non-object payloads are skipped.
 */
export function buildResources(modules: LocaleModules): Resource {
  const resources: Resource = {};
  for (const [path, mod] of Object.entries(modules)) {
    const match = /\/locales\/([^/]+)\/([^/]+)\.json$/.exec(path);
    if (!match) continue;
    const [, lng, ns] = match as unknown as [string, string, string];
    if (!(SUPPORTED_LOCALES as readonly string[]).includes(lng)) continue;
    const data =
      mod && typeof mod === 'object' && 'default' in (mod as Record<string, unknown>)
        ? (mod as { default: unknown }).default
        : mod;
    if (!data || typeof data !== 'object' || Array.isArray(data)) continue;
    resources[lng] = { ...(resources[lng] ?? {}), [ns]: data as Record<string, unknown> };
  }
  return resources;
}

const localeModules = import.meta.glob<Record<string, unknown>>('./locales/*/*.json', {
  eager: true,
  import: 'default',
});

export const resources = buildResources(localeModules);
export const namespaces: string[] = Array.from(
  new Set(Object.values(resources).flatMap((byNs) => Object.keys(byNs))),
).sort();

/** Maps any locale-ish string (`id-ID`, `in`, `en_US`, `EN`) to a supported app locale, or null. */
export function normalizeLocale(value: string | null | undefined): AppLocale | null {
  if (!value) return null;
  const v = value.trim().toLowerCase().replace('_', '-');
  if (v === 'id' || v.startsWith('id-') || v === 'in' || v.startsWith('in-')) return 'id';
  if (v === 'en' || v.startsWith('en-')) return 'en';
  return null;
}

function initialLocale(): AppLocale {
  return normalizeLocale(readString(STORAGE_KEYS.locale)) ?? DEFAULT_LOCALE;
}

function applyDocumentLang(lng: string | undefined): void {
  if (typeof document === 'undefined') return;
  document.documentElement.lang = normalizeLocale(lng) ?? DEFAULT_LOCALE;
}

const warnMissing = import.meta.env.DEV && import.meta.env.MODE !== 'test';

void i18n.use(initReactI18next).init({
  resources,
  lng: initialLocale(),
  fallbackLng: FALLBACK_LOCALE,
  supportedLngs: [...SUPPORTED_LOCALES],
  load: 'languageOnly',
  ns: namespaces.length ? namespaces : ['common'],
  defaultNS: 'common',
  fallbackNS: 'common',
  interpolation: { escapeValue: false }, // React already escapes rendered strings.
  returnNull: false,
  initAsync: false, // resources are bundled → initialise synchronously
  react: { useSuspense: false },
  saveMissing: warnMissing,
  missingKeyHandler: warnMissing
    ? (lngs, ns, key) => {
        const missing = `${ns}:${key}`;
        logger.warn(LOG_EVENT.I18N_MISSING_KEY, { key: missing, languages: lngs }, { throttleMs: LOG_THROTTLE_MS, throttleKey: missing });
      }
    : undefined,
});

applyDocumentLang(i18n.language);
i18n.on('languageChanged', applyDocumentLang);

/** The active app locale (`id` | `en`). */
export function getLocale(): AppLocale {
  return normalizeLocale(i18n.resolvedLanguage ?? i18n.language) ?? DEFAULT_LOCALE;
}

/** True when the user explicitly picked a language on this device (vs. the default). */
export function hasExplicitLocale(): boolean {
  return normalizeLocale(readString(STORAGE_KEYS.locale)) !== null;
}

/**
 * Switches the UI language. `persist: false` applies it for this session only (used when adopting the
 * user's profile locale after login without overriding an explicit device choice later).
 */
export async function setLocale(locale: AppLocale, options: { persist?: boolean } = {}): Promise<void> {
  const next = normalizeLocale(locale) ?? DEFAULT_LOCALE;
  if (options.persist !== false) writeString(STORAGE_KEYS.locale, next);
  if (getLocale() !== next || i18n.language !== next) await i18n.changeLanguage(next);
}

/** BCP 47 tag for Intl APIs. English uses en-GB (day-first dates, 24 h clock, familiar in Indonesia). */
export function intlLocale(locale: string = getLocale()): string {
  return normalizeLocale(locale) === 'en' ? 'en-GB' : 'id-ID';
}

export default i18n;
