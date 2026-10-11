import { afterEach, describe, expect, it } from 'vitest';
import {
  formatArea,
  formatBytes,
  formatDate,
  formatDateTime,
  formatDimensions,
  formatDuration,
  formatIDR,
  formatIDRCompact,
  formatMeters,
  formatNumber,
  formatPercent,
  formatRelative,
  formatTime,
  parseDateInput,
  parseIDR,
  parseLocaleNumber,
  PLACEHOLDER,
  roundHalfUp,
  setDefaultTimeZone,
  toISODateInTimeZone,
} from './format';

// Intl output may use narrow/no-break spaces depending on the ICU version.
const norm = (s: string) => s.replace(/[  ]/g, ' ');

afterEach(() => setDefaultTimeZone('Asia/Jakarta'));

describe('formatIDR', () => {
  it('formats integer rupiah with dot thousands separators', () => {
    expect(formatIDR(12_500_000)).toBe('Rp 12.500.000');
    expect(formatIDR(0)).toBe('Rp 0');
    expect(formatIDR(999)).toBe('Rp 999');
    expect(formatIDR(1000)).toBe('Rp 1.000');
    expect(formatIDR(1_234_567_890)).toBe('Rp 1.234.567.890');
  });

  it('handles negatives, rounding (half up, away from zero), bigint and strings', () => {
    expect(formatIDR(-12_500)).toBe('-Rp 12.500');
    expect(formatIDR(1499.5)).toBe('Rp 1.500');
    expect(formatIDR(-1499.5)).toBe('-Rp 1.500');
    expect(formatIDR(-0.4)).toBe('Rp 0');
    expect(formatIDR(12_345_678_901_234_567_890n)).toBe('Rp 12.345.678.901.234.567.890');
    expect(formatIDR('2500000')).toBe('Rp 2.500.000');
    expect(formatIDR('-007')).toBe('-Rp 7');
    expect(formatIDR(5000, { signDisplay: 'always' })).toBe('+Rp 5.000');
  });

  it('renders a placeholder for missing or invalid values', () => {
    expect(formatIDR(null)).toBe(PLACEHOLDER);
    expect(formatIDR(undefined)).toBe(PLACEHOLDER);
    expect(formatIDR(Number.NaN)).toBe(PLACEHOLDER);
    expect(formatIDR(Number.POSITIVE_INFINITY)).toBe(PLACEHOLDER);
    expect(formatIDR('abc')).toBe(PLACEHOLDER);
    expect(formatIDR('', { placeholder: '-' })).toBe('-');
  });

  it('compact form follows the locale', () => {
    expect(norm(formatIDRCompact(12_500_000, 'id'))).toBe('Rp 12,5 jt');
    expect(norm(formatIDRCompact(12_500_000, 'en'))).toBe('Rp 12.5M');
    expect(norm(formatIDRCompact(-1_200_000_000, 'en'))).toBe('-Rp 1.2B');
    expect(formatIDRCompact(null)).toBe(PLACEHOLDER);
  });
});

describe('parseIDR', () => {
  it.each([
    ['Rp 12.500.000', 12_500_000],
    ['12.500.000', 12_500_000],
    ['12,500,000', 12_500_000],
    ['12500000', 12_500_000],
    ['  Rp12.500  ', 12_500],
    ['-Rp 5.000', -5000],
    ['Rp -5.000', -5000],
    ['(5.000)', -5000],
    ['12.500,50', 12_501],
    ['1,5', 2],
    ['0', 0],
  ])('parses %s', (input, expected) => {
    expect(parseIDR(input)).toBe(expected);
  });

  it.each(['', '   ', 'abc', 'Rp', '12a00', '--5', null, undefined])('rejects %s', (input) => {
    expect(parseIDR(input as string | null | undefined)).toBeNull();
  });
});

describe('roundHalfUp', () => {
  it('rounds .5 away from zero like Python Decimal ROUND_HALF_UP', () => {
    expect(roundHalfUp(2.5)).toBe(3);
    expect(roundHalfUp(-2.5)).toBe(-3);
    expect(roundHalfUp(2.4999)).toBe(2);
    expect(Object.is(roundHalfUp(-0.2), -0)).toBe(false);
  });
});

describe('numbers & measurements', () => {
  it('formats numbers per locale', () => {
    expect(formatNumber(1234.5, { locale: 'id' })).toBe('1.234,5');
    expect(formatNumber(1234.5, { locale: 'en' })).toBe('1,234.5');
    expect(formatNumber(2.345, { locale: 'en', maximumFractionDigits: 1 })).toBe('2.3');
    expect(formatNumber(Number.NaN)).toBe(PLACEHOLDER);
  });

  it('formats percentages from ratios', () => {
    expect(norm(formatPercent(0.305, { locale: 'en' }))).toBe('31%');
    expect(norm(formatPercent(0.305, { locale: 'id' }))).toBe('31%');
    expect(formatPercent(null)).toBe(PLACEHOLDER);
  });

  it('formats meters, areas and dimensions', () => {
    expect(formatMeters(2.2, { locale: 'id' })).toBe('2,2 m');
    expect(formatMeters(2.2, { locale: 'en' })).toBe('2.2 m');
    expect(formatMeters(10, { locale: 'en' })).toBe('10 m');
    expect(formatArea(32.25, { locale: 'id' })).toBe('32,3 m²');
    expect(formatDimensions([8, 4], { locale: 'en' })).toBe('8 × 4 m');
    expect(formatDimensions([1.2, null, 2.2], { locale: 'id' })).toBe('1,2 × 2,2 m');
    expect(formatDimensions([null, undefined])).toBe(PLACEHOLDER);
    expect(formatMeters(undefined)).toBe(PLACEHOLDER);
  });

  it('formats bytes and durations', () => {
    expect(formatBytes(25 * 1024 * 1024, { locale: 'en' })).toBe('25 MB');
    expect(formatBytes(1536, { locale: 'en' })).toBe('1.5 KB');
    expect(formatBytes(512, { locale: 'en' })).toBe('512 B');
    expect(formatBytes(-1)).toBe(PLACEHOLDER);
    expect(norm(formatDuration(850, { locale: 'en' }))).toMatch(/^850\s?ms$/);
    expect(norm(formatDuration(185_000, { locale: 'en' }))).toMatch(/^3 mins? 5 secs?$/);
    expect(norm(formatDuration(185_000, { locale: 'id' }))).toMatch(/^3 mnt 5 dtk$/);
    expect(formatDuration(-5)).toBe(PLACEHOLDER);
  });

  it('parses locale numbers', () => {
    expect(parseLocaleNumber('2,5', 'id')).toBe(2.5);
    expect(parseLocaleNumber('1.234,5', 'id')).toBe(1234.5);
    expect(parseLocaleNumber('2.5', 'id')).toBe(2.5);
    expect(parseLocaleNumber('1.234', 'id')).toBe(1234);
    expect(parseLocaleNumber('1,234.5', 'en')).toBe(1234.5);
    expect(parseLocaleNumber('2,5', 'en')).toBe(2.5);
    expect(parseLocaleNumber('-0,75', 'id')).toBe(-0.75);
    expect(parseLocaleNumber('abc', 'en')).toBeNull();
    expect(parseLocaleNumber('', 'en')).toBeNull();
    expect(parseLocaleNumber('1,2,3', 'id')).toBeNull();
  });
});

describe('dates (Asia/Jakarta)', () => {
  it('keeps date-only values on their calendar day', () => {
    expect(norm(formatDate('2026-10-05', { locale: 'id', style: 'long' }))).toBe('5 Oktober 2026');
    expect(norm(formatDate('2026-10-05', { locale: 'en', style: 'long' }))).toBe('5 October 2026');
    expect(toISODateInTimeZone('2026-10-05')).toBe('2026-10-05');
  });

  it('formats instants in the organization timezone', () => {
    // 2026-10-04T18:30Z is 5 Oct 01:30 in Jakarta (UTC+7)
    expect(norm(formatDate('2026-10-04T18:30:00Z', { locale: 'en', style: 'long' }))).toBe('5 October 2026');
    expect(norm(formatTime('2026-10-04T18:30:00Z', { locale: 'en' }))).toBe('01:30');
    expect(norm(formatTime('2026-10-04T18:30:00Z', { locale: 'id' }))).toBe('01.30');
    expect(toISODateInTimeZone('2026-10-04T18:30:00Z')).toBe('2026-10-05');
    setDefaultTimeZone('Asia/Makassar');
    expect(norm(formatTime('2026-10-04T18:30:00Z', { locale: 'en' }))).toBe('02:30');
    expect(formatDateTime('2026-10-04T18:30:00Z', { locale: 'id', showTimeZone: true })).toMatch(/WITA$/);
  });

  it('treats naive ISO date-times as UTC (SQLite convention)', () => {
    expect(parseDateInput('2026-10-04 18:30:00')?.date.toISOString()).toBe('2026-10-04T18:30:00.000Z');
    expect(norm(formatTime('2026-10-04T18:30:00', { locale: 'en' }))).toBe('01:30');
  });

  it('ignores invalid timezones and rejects impossible dates', () => {
    setDefaultTimeZone('Mars/Olympus');
    expect(norm(formatTime('2026-10-04T18:30:00Z', { locale: 'en' }))).toBe('01:30');
    expect(parseDateInput('2026-02-31')).toBeNull();
    expect(formatDate('not a date')).toBe(PLACEHOLDER);
    expect(formatDate(null)).toBe(PLACEHOLDER);
    expect(formatDateTime(Number.NaN)).toBe(PLACEHOLDER);
  });

  it('formats relative times in both languages', () => {
    const now = '2026-10-05T12:00:00Z';
    expect(formatRelative('2026-10-05T11:59:40Z', { now, locale: 'en' })).toBe('just now');
    expect(formatRelative('2026-10-05T11:59:40Z', { now, locale: 'id' })).toBe('baru saja');
    expect(formatRelative('2026-10-05T11:55:00Z', { now, locale: 'en' })).toBe('5 minutes ago');
    expect(formatRelative('2026-10-05T11:55:00Z', { now, locale: 'id' })).toBe('5 menit yang lalu');
    expect(formatRelative('2026-10-05T15:00:00Z', { now, locale: 'en' })).toBe('in 3 hours');
    expect(formatRelative('2026-10-04', { now, locale: 'en' })).toBe('yesterday');
    expect(formatRelative('2026-10-08', { now, locale: 'id' })).toBe('dalam 3 hari');
    expect(formatRelative(undefined)).toBe(PLACEHOLDER);
  });
});
