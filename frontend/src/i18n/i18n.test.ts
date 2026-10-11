/**
 * Bilingual contract (ARCHITECTURE §0.7): every namespace exists in `en` and `id` with identical keys and
 * identical `{{placeholders}}`, no empty strings, and every enum value has a label in both languages.
 * Runs over ALL namespaces, including the ones features add.
 */
import { describe, expect, it } from 'vitest';
import { ENUMS } from '@/lib/enums';
import i18n, { buildResources, intlLocale, namespaces, normalizeLocale, resources, setLocale } from './index';

type Json = Record<string, unknown>;

const PLURAL_SUFFIX = /_(zero|one|two|few|many|other)$/;

function leaves(obj: unknown, prefix = ''): Array<[string, unknown]> {
  if (!obj || typeof obj !== 'object' || Array.isArray(obj)) return [[prefix, obj]];
  return Object.entries(obj as Json).flatMap(([k, v]) => leaves(v, prefix ? `${prefix}.${k}` : k));
}

/** Leaf keys with plural suffixes folded into their base key → placeholders used under that key. */
function index(obj: unknown): Map<string, Set<string>> {
  const out = new Map<string, Set<string>>();
  for (const [key, value] of leaves(obj)) {
    const base = key.replace(PLURAL_SUFFIX, '');
    const vars = out.get(base) ?? new Set<string>();
    if (typeof value === 'string') for (const m of value.matchAll(/\{\{\s*([\w.]+)[^}]*\}\}/g)) vars.add(m[1]!);
    out.set(base, vars);
  }
  return out;
}

describe('translations', () => {
  it('bundles the shell namespaces', () => {
    expect(namespaces).toEqual(expect.arrayContaining(['auth', 'common', 'enums']));
  });

  it.each(namespaces)('namespace "%s" has the same keys and placeholders in en and id', (ns) => {
    const en = index(resources.en?.[ns] ?? {});
    const id = index(resources.id?.[ns] ?? {});
    const missingInId = [...en.keys()].filter((k) => !id.has(k));
    const missingInEn = [...id.keys()].filter((k) => !en.has(k));
    const placeholderMismatch = [...en.keys()]
      .filter((k) => id.has(k))
      .filter((k) => [...en.get(k)!].sort().join(',') !== [...id.get(k)!].sort().join(','))
      .map((k) => `${k}: en {${[...en.get(k)!].join(',')}} vs id {${[...id.get(k)!].join(',')}}`);
    expect({ missingInId, missingInEn, placeholderMismatch }).toEqual({ missingInId: [], missingInEn: [], placeholderMismatch: [] });
  });

  it.each(namespaces)('namespace "%s" has no empty or non-string values', (ns) => {
    for (const lng of ['en', 'id'] as const) {
      const bad = leaves(resources[lng]?.[ns] ?? {})
        .filter(([, v]) => typeof v !== 'string' || !v.trim())
        .map(([k]) => `${lng}:${k}`);
      expect(bad).toEqual([]);
    }
  });

  it('labels every enum value in both languages', () => {
    const missing: string[] = [];
    for (const lng of ['en', 'id'] as const) {
      const enums = (resources[lng]?.enums ?? {}) as Record<string, Record<string, string> | undefined>;
      for (const [name, values] of Object.entries(ENUMS)) {
        for (const value of values) if (!enums[name]?.[value]) missing.push(`${lng}:${name}.${value}`);
      }
    }
    expect(missing).toEqual([]);
  });
});

describe('i18n helpers', () => {
  it('normalizes locale tags', () => {
    expect(normalizeLocale('id-ID')).toBe('id');
    expect(normalizeLocale('in')).toBe('id');
    expect(normalizeLocale('EN_us')).toBe('en');
    expect(normalizeLocale('fr')).toBeNull();
    expect(normalizeLocale(null)).toBeNull();
    expect(intlLocale('en')).toBe('en-GB');
    expect(intlLocale('id')).toBe('id-ID');
  });

  it('builds resources from <lng>/<ns>.json modules only', () => {
    expect(
      buildResources({
        './locales/en/venues.json': { default: { title: 'Venues' } },
        './locales/id/venues.json': { title: 'Venue' },
        './locales/fr/venues.json': { title: 'Lieux' },
        './locales/en/broken.json': ['not', 'an', 'object'],
        './elsewhere/en.json': { x: 1 },
      }),
    ).toEqual({ en: { venues: { title: 'Venues' } }, id: { venues: { title: 'Venue' } } });
  });

  it('defaults to Indonesian, persists explicit choices and updates <html lang>', async () => {
    expect(i18n.language).toBe('id');
    expect(document.documentElement.lang).toBe('id');
    await setLocale('en');
    expect(localStorage.getItem('dv.locale')).toBe('en');
    expect(document.documentElement.lang).toBe('en');
    expect(i18n.t('common:actions.save')).toBe('Save');
    await setLocale('id', { persist: false });
    expect(localStorage.getItem('dv.locale')).toBe('en');
    expect(i18n.t('common:actions.save')).toBe('Simpan');
    // Missing keys in a feature namespace fall back to common.
    expect(i18n.t('auth:actions.cancel')).toBe('Batal');
  });
});
