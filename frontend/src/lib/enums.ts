/**
 * Domain enums — mirror of `backend/app/core/enums.py` (ARCHITECTURE §2.4).
 *
 * Each enum is a readonly tuple (runtime list, stable order for selects) plus a union type.
 * Localized labels live in `src/i18n/locales/{en,id}/enums.json` under `<EnumName>.<value>`;
 * use `enumLabel('ZoneLabel', 'pelaminan')` or `enumOptions('EventType')` instead of hard-coding text.
 */
import i18n from '@/i18n';

export const ROLES = ['owner', 'designer', 'sales', 'crew'] as const;
export const ORG_KINDS = [
  'decorator',
  'venue_owner',
  'organizer',
  'interior_designer',
  'retail',
  'booth_builder',
] as const;
export const VENUE_TYPES = [
  'ballroom',
  'garden',
  'hall',
  'restaurant',
  'home',
  'store',
  'exhibition_hall',
  'outdoor',
  'other',
] as const;
export const VENUE_SHARE_PERMISSIONS = ['view', 'use', 'edit'] as const;
export const FRAME_SOURCES = ['none', 'marker', 'twin', 'manual'] as const;
export const MARKER_KINDS = ['aruco', 'qr', 'image'] as const;
export const MARKER_MOUNTS = ['wall', 'floor', 'stand'] as const;
export const SHOT_TYPES = [
  'entrance',
  'aisle',
  'pelaminan',
  'stage',
  'ceiling',
  'guest_tables',
  'photo_booth',
  'backdrop',
  'seating',
  'registration',
  'booth_area',
  'window_display',
  'room',
  'general',
] as const;
export const ZONE_LABELS = [
  'wall',
  'ceiling',
  'floor',
  'carpet',
  'stage',
  'pelaminan',
  'backdrop',
  'aisle',
  'entrance',
  'table',
  'chair',
  'pillar',
  'window',
  'door',
  'other',
] as const;
/** Zone labels whose pixels are structure-protected by default (never repainted by the editor). */
export const PROTECTED_ZONE_LABELS = ['wall', 'ceiling', 'window', 'door', 'pillar'] as const;
export const ITEM_CATEGORIES = [
  'arch',
  'backdrop',
  'flower_stand',
  'centerpiece',
  'ceiling_drape',
  'chandelier',
  'lighting',
  'aisle_runner',
  'table_linen',
  'chair',
  'chair_cover',
  'gate',
  'signage',
  'carpet',
  'stage',
  'pelaminan',
  'florals',
  'props',
  'furniture',
  'table',
  'other',
] as const;
export const PRICING_MODES = ['rental', 'sale'] as const;
export const UNITS = ['pcs', 'set', 'm', 'm2', 'stem'] as const;
export const QUANTITY_RULES = [
  'per_placement',
  'per_event',
  'per_table',
  'per_chair',
  'per_guest',
  'per_meter_aisle',
  'per_m2_ceiling',
  'per_arrangement_stems',
] as const;
export const EVENT_TYPES = [
  'wedding',
  'engagement',
  'sangjit',
  'corporate',
  'product_launch',
  'birthday',
  'exhibition',
  'retail',
  'interior',
  'other',
] as const;
export const EVENT_STATUSES = [
  'lead',
  'concept',
  'proposal_sent',
  'approved',
  'booked',
  'completed',
  'cancelled',
  'lost',
] as const;
export const SCENE_STATUSES = [
  'draft',
  'internal_review',
  'client_visible',
  'client_selected',
  'approved',
  'archived',
] as const;
export const VERSION_SOURCES = [
  'manual',
  'auto',
  'change_request',
  'restore',
  'template',
  'ai',
  'ar_session',
] as const;
export const JOB_STATUSES = ['queued', 'running', 'succeeded', 'failed', 'cancelled'] as const;
export const TERMINAL_JOB_STATUSES = ['succeeded', 'failed', 'cancelled'] as const;
export const GENERATION_MODES = ['catalog', 'inspiration', 'recolor', 'region_edit'] as const;
export const ASSET_KINDS = ['item', 'concept'] as const;
export const MODEL3D_STATUSES = [
  'none',
  'queued',
  'processing',
  'ready',
  'accepted',
  'rejected',
  'failed',
] as const;
export const VOTER_ROLES = ['couple', 'parent', 'family', 'organizer', 'other'] as const;
export const COMMENT_STATUSES = ['open', 'resolved', 'converted'] as const;
export const QUOTE_STATUSES = ['draft', 'sent', 'accepted', 'rejected', 'expired'] as const;
export const CHECKLIST_STATUSES = ['todo', 'done', 'issue'] as const;
export const FLOWER_TYPES = [
  'rose',
  'peony',
  'hydrangea',
  'orchid',
  'jasmine',
  'baby_breath',
  'carnation',
  'lily',
  'tulip',
  'chrysanthemum',
  'frangipani',
  'sunflower',
  'eucalyptus',
  'pampas',
  'gerbera',
  'calla_lily',
  'lisianthus',
  'ranunculus',
  'dried',
  'mixed_greenery',
] as const;
export const ELEMENT_TYPES = [
  'flowers',
  'ceiling_drapery',
  'lighting',
  'backdrop',
  'aisle_runner',
  'table_linen',
  'centerpiece',
  'chair',
  'entrance_gate',
  'signage',
  'pillar_wrap',
  'carpet',
  'photo_booth',
  'wall_drape',
] as const;
export const LOCALES = ['id', 'en'] as const;

export type Role = (typeof ROLES)[number];
export type OrgKind = (typeof ORG_KINDS)[number];
export type VenueType = (typeof VENUE_TYPES)[number];
export type VenueSharePermission = (typeof VENUE_SHARE_PERMISSIONS)[number];
export type FrameSource = (typeof FRAME_SOURCES)[number];
export type MarkerKind = (typeof MARKER_KINDS)[number];
export type MarkerMount = (typeof MARKER_MOUNTS)[number];
export type ShotType = (typeof SHOT_TYPES)[number];
export type ZoneLabel = (typeof ZONE_LABELS)[number];
export type ItemCategory = (typeof ITEM_CATEGORIES)[number];
export type PricingMode = (typeof PRICING_MODES)[number];
export type Unit = (typeof UNITS)[number];
export type QuantityRule = (typeof QUANTITY_RULES)[number];
export type EventType = (typeof EVENT_TYPES)[number];
export type EventStatus = (typeof EVENT_STATUSES)[number];
export type SceneStatus = (typeof SCENE_STATUSES)[number];
export type VersionSource = (typeof VERSION_SOURCES)[number];
export type JobStatus = (typeof JOB_STATUSES)[number];
export type TerminalJobStatus = (typeof TERMINAL_JOB_STATUSES)[number];
export type GenerationMode = (typeof GENERATION_MODES)[number];
export type AssetKind = (typeof ASSET_KINDS)[number];
export type Model3DStatus = (typeof MODEL3D_STATUSES)[number];
export type VoterRole = (typeof VOTER_ROLES)[number];
export type CommentStatus = (typeof COMMENT_STATUSES)[number];
export type QuoteStatus = (typeof QUOTE_STATUSES)[number];
export type ChecklistStatus = (typeof CHECKLIST_STATUSES)[number];
export type FlowerType = (typeof FLOWER_TYPES)[number];
export type ElementType = (typeof ELEMENT_TYPES)[number];
export type Locale = (typeof LOCALES)[number];

/** Registry of every enum by its backend class name (also the i18n key prefix in `enums.json`). */
export const ENUMS = {
  Role: ROLES,
  OrgKind: ORG_KINDS,
  VenueType: VENUE_TYPES,
  VenueSharePermission: VENUE_SHARE_PERMISSIONS,
  FrameSource: FRAME_SOURCES,
  MarkerKind: MARKER_KINDS,
  MarkerMount: MARKER_MOUNTS,
  ShotType: SHOT_TYPES,
  ZoneLabel: ZONE_LABELS,
  ItemCategory: ITEM_CATEGORIES,
  PricingMode: PRICING_MODES,
  Unit: UNITS,
  QuantityRule: QUANTITY_RULES,
  EventType: EVENT_TYPES,
  EventStatus: EVENT_STATUSES,
  SceneStatus: SCENE_STATUSES,
  VersionSource: VERSION_SOURCES,
  JobStatus: JOB_STATUSES,
  GenerationMode: GENERATION_MODES,
  AssetKind: ASSET_KINDS,
  Model3DStatus: MODEL3D_STATUSES,
  VoterRole: VOTER_ROLES,
  CommentStatus: COMMENT_STATUSES,
  QuoteStatus: QUOTE_STATUSES,
  ChecklistStatus: CHECKLIST_STATUSES,
  FlowerType: FLOWER_TYPES,
  ElementType: ELEMENT_TYPES,
  Locale: LOCALES,
} as const;

export type EnumName = keyof typeof ENUMS;
export type EnumValue<N extends EnumName> = (typeof ENUMS)[N][number];

const ENUM_SETS: { [N in EnumName]: ReadonlySet<string> } = Object.fromEntries(
  Object.entries(ENUMS).map(([name, values]) => [name, new Set<string>(values)]),
) as unknown as { [N in EnumName]: ReadonlySet<string> };

/** Type guard: is `value` a member of enum `name`? */
export function isEnumValue<N extends EnumName>(name: N, value: unknown): value is EnumValue<N> {
  return typeof value === 'string' && ENUM_SETS[name].has(value);
}

/** `per_meter_aisle` → `Per meter aisle` (fallback when a label is missing). */
export function humanizeEnumValue(value: string): string {
  const text = value.replace(/[_-]+/g, ' ').trim();
  return text ? text.charAt(0).toUpperCase() + text.slice(1) : value;
}

/**
 * Localized label for an enum value, e.g. `enumLabel('ZoneLabel', 'pelaminan')` → "Pelaminan".
 * Unknown values (e.g. a newer backend) degrade to a humanized version of the raw value.
 */
export function enumLabel(name: EnumName, value: string | null | undefined, locale?: string): string {
  if (value === null || value === undefined || value === '') return '';
  return i18n.t(`${name}.${value}`, {
    ns: 'enums',
    lng: locale,
    defaultValue: humanizeEnumValue(value),
  });
}

export interface EnumOption<V extends string = string> {
  value: V;
  label: string;
}

/** `[{ value, label }]` for selects/radios, in the canonical backend order (optionally filtered). */
export function enumOptions<N extends EnumName>(
  name: N,
  options: { locale?: string; exclude?: readonly EnumValue<N>[] } = {},
): EnumOption<EnumValue<N>>[] {
  const excluded = new Set<string>(options.exclude ?? []);
  return (ENUMS[name] as readonly EnumValue<N>[])
    .filter((v) => !excluded.has(v))
    .map((value) => ({ value, label: enumLabel(name, value, options.locale) }));
}

export function isTerminalJobStatus(status: string | null | undefined): status is TerminalJobStatus {
  return status === 'succeeded' || status === 'failed' || status === 'cancelled';
}

export function isProtectedZoneLabel(label: string | null | undefined): boolean {
  return !!label && (PROTECTED_ZONE_LABELS as readonly string[]).includes(label);
}
