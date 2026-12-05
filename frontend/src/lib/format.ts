/**
 * Locale-aware formatting for the Decor Visualizer UI.
 *
 * - Money is integer IDR and always renders Indonesian-style: `Rp 12.500.000` (both UI languages).
 * - Numbers/dates follow the active UI locale (`id` → id-ID, `en` → en-GB) unless a locale is passed.
 * - Date-times render in the organization's timezone (default Asia/Jakarta; AuthProvider calls
 *   `setDefaultTimeZone(org.timezone)`). Date-only values (`2026-10-05`, e.g. Event.event_date) are calendar
 *   dates and never shift across timezones. Naive ISO date-times (no offset) are treated as UTC, matching
 *   the backend convention (§2.2).
 * - Invalid/missing inputs render a placeholder (`NOT_SET`, a plain hyphen) instead of "NaN" or "Invalid Date".
 */
import i18n, { getLocale, intlLocale } from '@/i18n';

export const NOT_SET = '-';
export const PLACEHOLDER = NOT_SET;
export const DEFAULT_TIME_ZONE = 'Asia/Jakarta';

let defaultTimeZone = DEFAULT_TIME_ZONE;

export function isValidTimeZone(tz: string | null | undefined): tz is string {
  if (!tz) return false;
  try {
    new Intl.DateTimeFormat('en-US', { timeZone: tz });
    return true;
  } catch {
    return false;
  }
}

/** Sets the timezone used by date-time formatters (invalid zones are ignored). */
export function setDefaultTimeZone(tz: string | null | undefined): void {
  defaultTimeZone = isValidTimeZone(tz) ? tz : DEFAULT_TIME_ZONE;
}

export function getDefaultTimeZone(): string {
  return defaultTimeZone;
}

/* ------------------------------------------------------------------------------------------------ */
/* Money                                                                                             */
/* ------------------------------------------------------------------------------------------------ */

export type MoneyInput = number | bigint | string | null | undefined;

function groupThousands(digits: string, separator: string): string {
  return digits.replace(/\B(?=(\d{3})+(?!\d))/g, separator);
}

/** Rounds half away from zero (matches Python `Decimal.quantize(ROUND_HALF_UP)` used by the backend). */
export function roundHalfUp(value: number): number {
  if (!Number.isFinite(value)) return value;
  const r = Math.sign(value) * Math.round(Math.abs(value));
  return Object.is(r, -0) ? 0 : r;
}

function toIntegerDigits(value: Exclude<MoneyInput, null | undefined>): { negative: boolean; digits: string } | null {
  if (typeof value === 'bigint') {
    const negative = value < 0n;
    return { negative, digits: (negative ? -value : value).toString() };
  }
  if (typeof value === 'string') {
    const s = value.trim();
    if (/^[+-]?\d+$/.test(s)) {
      const negative = s.startsWith('-');
      const digits = s.replace(/^[+-]/, '').replace(/^0+(?=\d)/, '');
      return { negative: negative && /[1-9]/.test(digits), digits };
    }
    const n = Number(s);
    if (s === '' || !Number.isFinite(n)) return null;
    return toIntegerDigits(n);
  }
  if (!Number.isFinite(value)) return null;
  const rounded = roundHalfUp(value);
  if (Math.abs(rounded) > Number.MAX_SAFE_INTEGER) {
    return { negative: rounded < 0, digits: BigInt(Math.abs(rounded)).toString() };
  }
  return { negative: rounded < 0, digits: Math.abs(rounded).toString() };
}

/**
 * `formatIDR(12500000)` → `"Rp 12.500.000"`; negatives → `"-Rp 12.500"`. Non-integers are rounded half
 * up. Accepts numbers, bigints and integer strings. Missing/invalid → placeholder.
 */
export function formatIDR(
  value: MoneyInput,
  options: { placeholder?: string; signDisplay?: 'auto' | 'always' } = {},
): string {
  if (value === null || value === undefined || value === '') return options.placeholder ?? PLACEHOLDER;
  const parsed = toIntegerDigits(value);
  if (!parsed) return options.placeholder ?? PLACEHOLDER;
  const body = `Rp ${groupThousands(parsed.digits, '.')}`;
  if (parsed.negative) return `-${body}`;
  if (options.signDisplay === 'always' && parsed.digits !== '0') return `+${body}`;
  return body;
}

/** Short money for dashboards: id → `Rp 12,5 jt`, en → `Rp 12.5M`. */
export function formatIDRCompact(value: MoneyInput, locale?: string): string {
  if (value === null || value === undefined || value === '') return PLACEHOLDER;
  const n = typeof value === 'bigint' ? Number(value) : Number(value);
  if (!Number.isFinite(n)) return PLACEHOLDER;
  // en-US for English: "12.5M" / "1.2B" (en-GB would print a lowercase "m").
  const loc = intlLocale(locale) === 'id-ID' ? 'id-ID' : 'en-US';
  const compact = new Intl.NumberFormat(loc, { notation: 'compact', maximumFractionDigits: 1 }).format(Math.abs(n));
  return `${n < 0 ? '-' : ''}Rp ${compact}`;
}

/**
 * Parses user-typed money: `"Rp 12.500.000"`, `"12.500.000"`, `"12500000"`, `"12,500,000"` → 12500000.
 * Dots/commas/spaces/apostrophes are thousands separators (IDR has no minor unit); a trailing 1–2 digit
 * fraction (`"12.500,50"`) is rounded half up. Accepts `-` and accounting parentheses for negatives.
 * Returns null for empty or non-numeric input.
 */
export function parseIDR(input: string | null | undefined): number | null {
  if (input === null || input === undefined) return null;
  let s = String(input).trim();
  if (!s) return null;
  let negative = false;
  if (/^\(.*\)$/.test(s)) {
    negative = true;
    s = s.slice(1, -1);
  }
  s = s.replace(/rp|idr/gi, '').replace(/[\s ]/g, '');
  if (s.startsWith('-')) {
    negative = !negative;
    s = s.slice(1);
  } else if (s.startsWith('+')) {
    s = s.slice(1);
  }
  if (!/^\d[\d.,']*$/.test(s)) return null;
  let intPart = s;
  let fraction = '';
  const frac = /^(.*\d)[.,](\d{1,2})$/.exec(s);
  if (frac) {
    intPart = frac[1] ?? '';
    fraction = frac[2] ?? '';
  }
  const digits = intPart.replace(/[.,']/g, '');
  if (!/^\d+$/.test(digits)) return null;
  const n = roundHalfUp(Number(digits) + (fraction ? Number(`0.${fraction}`) : 0));
  if (!Number.isSafeInteger(n)) return null;
  return negative && n !== 0 ? -n : n;
}

/* ------------------------------------------------------------------------------------------------ */
/* Numbers                                                                                           */
/* ------------------------------------------------------------------------------------------------ */

export interface NumberFormatOptions {
  locale?: string;
  maximumFractionDigits?: number;
  minimumFractionDigits?: number;
  placeholder?: string;
}

export function formatNumber(value: number | null | undefined, options: NumberFormatOptions = {}): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return options.placeholder ?? PLACEHOLDER;
  const max = options.maximumFractionDigits ?? 2;
  const min = Math.min(options.minimumFractionDigits ?? 0, max);
  return new Intl.NumberFormat(intlLocale(options.locale), {
    maximumFractionDigits: max,
    minimumFractionDigits: min,
  }).format(value);
}

/** `formatPercent(0.305)` → `"31%"`. Takes a ratio (0..1); divide percentage points by 100 first. */
export function formatPercent(
  ratio: number | null | undefined,
  options: { locale?: string; maximumFractionDigits?: number; placeholder?: string } = {},
): string {
  if (ratio === null || ratio === undefined || !Number.isFinite(ratio)) return options.placeholder ?? PLACEHOLDER;
  return new Intl.NumberFormat(intlLocale(options.locale), {
    style: 'percent',
    maximumFractionDigits: options.maximumFractionDigits ?? 0,
  }).format(ratio);
}

/**
 * Parses a user-typed decimal in the given locale: id `"2,5"` → 2.5, en `"2.5"` → 2.5; grouping
 * separators are ignored (`"1.234,5"` → 1234.5 in id). Returns null for empty/invalid input.
 */
export function parseLocaleNumber(input: string | null | undefined, locale?: string): number | null {
  if (input === null || input === undefined) return null;
  let s = String(input).trim().replace(/[\s ]/g, '');
  if (!s) return null;
  const decimalSep = (locale ? intlLocale(locale) : intlLocale()) === 'id-ID' ? ',' : '.';
  const groupSep = decimalSep === ',' ? '.' : ',';
  const hasDecimal = s.includes(decimalSep);
  const groups = s.split(groupSep);
  // A lone "other" separator followed by != 3 digits is a decimal typed the other way ("2.5" in id).
  if (!hasDecimal && groups.length === 2 && groups[1] !== undefined && groups[1].length !== 3) {
    s = groups.join('.');
  } else {
    s = s.split(groupSep).join('').replace(decimalSep, '.');
  }
  if (!/^[+-]?(\d+\.?\d*|\.\d+)$/.test(s)) return null;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

/* ------------------------------------------------------------------------------------------------ */
/* Measurements                                                                                      */
/* ------------------------------------------------------------------------------------------------ */

/** `2.2` → id `"2,2 m"` / en `"2.2 m"`. */
export function formatMeters(value: number | null | undefined, options: NumberFormatOptions = {}): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return options.placeholder ?? PLACEHOLDER;
  return `${formatNumber(value, { maximumFractionDigits: 2, ...options })} m`;
}

/** `32.5` → `"32,5 m²"`. */
export function formatArea(value: number | null | undefined, options: NumberFormatOptions = {}): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return options.placeholder ?? PLACEHOLDER;
  return `${formatNumber(value, { maximumFractionDigits: 1, ...options })} m²`;
}

/** `(8, 4)` → `"8 × 4 m"`; `(1.2, 0.6, 2.2)` → `"1,2 × 0,6 × 2,2 m"`. Missing parts are skipped. */
export function formatDimensions(
  dims: Array<number | null | undefined>,
  options: NumberFormatOptions = {},
): string {
  const parts = dims.filter((d): d is number => d !== null && d !== undefined && Number.isFinite(d));
  if (!parts.length) return options.placeholder ?? PLACEHOLDER;
  return `${parts.map((d) => formatNumber(d, { maximumFractionDigits: 2, ...options })).join(' × ')} m`;
}

/** Bytes → `"25 MB"` (binary multiples, labelled KB/MB/GB as users expect). */
export function formatBytes(bytes: number | null | undefined, options: { locale?: string } = {}): string {
  if (bytes === null || bytes === undefined || !Number.isFinite(bytes) || bytes < 0) return PLACEHOLDER;
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  const digits = unit === 0 ? 0 : value < 10 ? 1 : 0;
  return `${formatNumber(value, { maximumFractionDigits: digits, locale: options.locale })} ${units[unit]}`;
}

/** Milliseconds → `"850 ms"`, `"12 dtk"`/`"12 sec"`, `"3 mnt 5 dtk"`/`"3 min, 5 sec"`. */
export function formatDuration(ms: number | null | undefined, options: { locale?: string } = {}): string {
  if (ms === null || ms === undefined || !Number.isFinite(ms) || ms < 0) return PLACEHOLDER;
  const loc = intlLocale(options.locale);
  const unit = (n: number, u: 'millisecond' | 'second' | 'minute' | 'hour') =>
    new Intl.NumberFormat(loc, { style: 'unit', unit: u, unitDisplay: 'short', maximumFractionDigits: 1 }).format(n);
  if (ms < 1000) return unit(Math.round(ms), 'millisecond');
  const totalSeconds = ms / 1000;
  if (totalSeconds < 60) return unit(Math.round(totalSeconds * 10) / 10, 'second');
  const totalMinutes = Math.floor(totalSeconds / 60);
  const seconds = Math.round(totalSeconds - totalMinutes * 60);
  if (totalMinutes < 60) {
    return seconds ? `${unit(totalMinutes, 'minute')} ${unit(seconds, 'second')}` : unit(totalMinutes, 'minute');
  }
  const hours = Math.floor(totalMinutes / 60);
  const minutes = totalMinutes - hours * 60;
  return minutes ? `${unit(hours, 'hour')} ${unit(minutes, 'minute')}` : unit(hours, 'hour');
}

/* ------------------------------------------------------------------------------------------------ */
/* Dates                                                                                             */
/* ------------------------------------------------------------------------------------------------ */

export type DateInput = string | number | Date | null | undefined;

const DATE_ONLY_RE = /^(\d{4})-(\d{2})-(\d{2})$/;
const NAIVE_DATETIME_RE = /^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/;

interface ParsedDate {
  date: Date;
  /** Calendar date without time → format in UTC so it never shifts. */
  dateOnly: boolean;
}

export function parseDateInput(input: DateInput): ParsedDate | null {
  if (input === null || input === undefined || input === '') return null;
  if (input instanceof Date) return Number.isNaN(input.getTime()) ? null : { date: input, dateOnly: false };
  if (typeof input === 'number') {
    const d = new Date(input);
    return Number.isNaN(d.getTime()) ? null : { date: d, dateOnly: false };
  }
  const s = input.trim();
  const m = DATE_ONLY_RE.exec(s);
  if (m) {
    const [, y, mo, d] = m as unknown as [string, string, string, string];
    const date = new Date(Date.UTC(Number(y), Number(mo) - 1, Number(d)));
    // Reject impossible dates like 2026-02-31 (Date.UTC would roll them over).
    if (date.getUTCMonth() !== Number(mo) - 1 || date.getUTCDate() !== Number(d)) return null;
    return { date, dateOnly: true };
  }
  const iso = NAIVE_DATETIME_RE.test(s) ? `${s.replace(' ', 'T')}Z` : s;
  const ms = Date.parse(iso);
  return Number.isNaN(ms) ? null : { date: new Date(ms), dateOnly: false };
}

export type DateStyle = 'short' | 'medium' | 'long' | 'full';

export interface DateFormatOptions {
  locale?: string;
  timeZone?: string;
  placeholder?: string;
}

/** `formatDate('2026-10-05')` → id `"5 Okt 2026"` / en `"5 Oct 2026"`. */
export function formatDate(
  input: DateInput,
  options: DateFormatOptions & { style?: DateStyle } = {},
): string {
  const parsed = parseDateInput(input);
  if (!parsed) return options.placeholder ?? PLACEHOLDER;
  return new Intl.DateTimeFormat(intlLocale(options.locale), {
    dateStyle: options.style ?? 'medium',
    timeZone: parsed.dateOnly ? 'UTC' : (options.timeZone ?? defaultTimeZone),
  }).format(parsed.date);
}

/** `"5 Okt 2026 14.30"` (id) / `"5 Oct 2026, 14:30"` (en) in the org timezone. */
export function formatDateTime(
  input: DateInput,
  options: DateFormatOptions & { dateStyle?: DateStyle; timeStyle?: 'short' | 'medium'; showTimeZone?: boolean } = {},
): string {
  const parsed = parseDateInput(input);
  if (!parsed) return options.placeholder ?? PLACEHOLDER;
  if (parsed.dateOnly) return formatDate(input, { ...options, style: options.dateStyle });
  const tz = options.timeZone ?? defaultTimeZone;
  const text = new Intl.DateTimeFormat(intlLocale(options.locale), {
    dateStyle: options.dateStyle ?? 'medium',
    timeStyle: options.timeStyle ?? 'short',
    timeZone: tz,
  }).format(parsed.date);
  return options.showTimeZone ? `${text} ${timeZoneLabel(tz, parsed.date, options.locale)}` : text;
}

/** `"14.30"` (id) / `"14:30"` (en). */
export function formatTime(input: DateInput, options: DateFormatOptions = {}): string {
  const parsed = parseDateInput(input);
  if (!parsed || parsed.dateOnly) return options.placeholder ?? PLACEHOLDER;
  return new Intl.DateTimeFormat(intlLocale(options.locale), {
    timeStyle: 'short',
    timeZone: options.timeZone ?? defaultTimeZone,
  }).format(parsed.date);
}

/** Short zone name: `WIB` for Asia/Jakarta in Indonesian, else Intl's short name (e.g. `GMT+7`). */
export function timeZoneLabel(tz: string = defaultTimeZone, at: Date = new Date(), locale?: string): string {
  const known: Record<string, string> = {
    'Asia/Jakarta': 'WIB',
    'Asia/Pontianak': 'WIB',
    'Asia/Makassar': 'WITA',
    'Asia/Jayapura': 'WIT',
  };
  if (known[tz]) return known[tz];
  try {
    const parts = new Intl.DateTimeFormat(intlLocale(locale), { timeZone: tz, timeZoneName: 'short' }).formatToParts(at);
    return parts.find((p) => p.type === 'timeZoneName')?.value ?? tz;
  } catch {
    return tz;
  }
}

/** `YYYY-MM-DD` of an instant in a timezone (for date pickers and "same day" comparisons). */
export function toISODateInTimeZone(input: DateInput, timeZone: string = defaultTimeZone): string | null {
  const parsed = parseDateInput(input);
  if (!parsed) return null;
  if (parsed.dateOnly) return parsed.date.toISOString().slice(0, 10);
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone,
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  }).formatToParts(parsed.date);
  const get = (type: string) => parts.find((p) => p.type === type)?.value ?? '';
  return `${get('year')}-${get('month')}-${get('day')}`;
}

const DAY_MS = 86_400_000;

/**
 * Relative time: `"baru saja"`, `"5 menit yang lalu"`, `"kemarin"`, `"dalam 3 hari"` / `"just now"`,
 * `"5 minutes ago"`, `"yesterday"`, `"in 3 days"`. Date-only inputs compare calendar days.
 */
export function formatRelative(input: DateInput, options: { now?: DateInput; locale?: string } = {}): string {
  const parsed = parseDateInput(input);
  if (!parsed) return PLACEHOLDER;
  const nowParsed = parseDateInput(options.now ?? Date.now());
  const now = nowParsed?.date ?? new Date();
  const rtf = new Intl.RelativeTimeFormat(intlLocale(options.locale), { numeric: 'auto' });

  if (parsed.dateOnly) {
    const today = toISODateInTimeZone(now) ?? now.toISOString().slice(0, 10);
    const todayUtc = Date.parse(`${today}T00:00:00Z`);
    const days = Math.round((parsed.date.getTime() - todayUtc) / DAY_MS);
    if (Math.abs(days) < 7) return rtf.format(days, 'day');
    if (Math.abs(days) < 30) return rtf.format(Math.round(days / 7), 'week');
    if (Math.abs(days) < 365) return rtf.format(Math.round(days / 30), 'month');
    return rtf.format(Math.round(days / 365), 'year');
  }

  const diffSec = (parsed.date.getTime() - now.getTime()) / 1000;
  const abs = Math.abs(diffSec);
  if (abs < 45) {
    const lng = options.locale ?? getLocale();
    return i18n.t('common:time.justNow', { lng });
  }
  if (abs < 45 * 60) return rtf.format(Math.round(diffSec / 60), 'minute');
  if (abs < 22 * 3600) return rtf.format(Math.round(diffSec / 3600), 'hour');
  if (abs < 7 * 86400) return rtf.format(Math.round(diffSec / 86400), 'day');
  if (abs < 30 * 86400) return rtf.format(Math.round(diffSec / (7 * 86400)), 'week');
  if (abs < 365 * 86400) return rtf.format(Math.round(diffSec / (30 * 86400)), 'month');
  return rtf.format(Math.round(diffSec / (365 * 86400)), 'year');
}
