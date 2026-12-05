/**
 * Feature registry: discovers `src/features/<name>/routes.tsx` at build time (eager glob), validates each
 * route and builds the route list + sidebar navigation.
 *
 * Invalid routes and duplicate paths are skipped and reported (console in dev, and `registry.errors`), so
 * one broken feature cannot take the whole app down. Routes are sorted deterministically (static before
 * dynamic segments, then alphabetically); nav items by `order`, then path.
 */
import { LOG_EVENT, logger } from '@/lib/logger';
import { isPermission } from '@/lib/permissions';
import type { FeatureModule, FeatureRoute, NavItem, RegisteredRoute } from './types';

const LAYOUTS = new Set(['app', 'public', 'bare']);

export interface Registry {
  routes: RegisteredRoute[];
  nav: NavItem[];
  errors: string[];
}

export function featureNameFromPath(file: string): string {
  const m = /features\/([^/]+)\/routes\.tsx?$/.exec(file.replace(/\\/g, '/'));
  return m?.[1] ?? file;
}

/** Function components, classes, and React exotic objects (lazy, memo, forwardRef, e.g. lucide icons). */
export function isComponentLike(value: unknown): boolean {
  if (typeof value === 'function') return true;
  return !!value && typeof value === 'object' && '$$typeof' in (value as Record<string, unknown>);
}

/** `/venues/` → `/venues`, `venues` → `/venues`, `//a//b` → `/a/b`. */
export function normalizePath(path: string): string {
  let p = path.trim().replace(/\/{2,}/g, '/');
  if (!p.startsWith('/')) p = `/${p}`;
  if (p.length > 1) p = p.replace(/\/+$/, '');
  return p;
}

const STATIC_SEGMENT = 3;

function segmentRank(seg: string): number {
  if (seg === '*') return 0;
  if (seg.startsWith(':') && seg.endsWith('?')) return 1;
  if (seg.startsWith(':')) return 2;
  return STATIC_SEGMENT;
}

/** Locale-independent string order (the registry must sort identically on every machine). */
function compareText(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

/**
 * Deterministic tree order, compared segment by segment:
 * - a path comes right before its own sub-paths (`/venues` < `/venues/new`);
 * - at the first differing segment the more specific kind wins (static > `:param` > `:optional?` > `*`);
 * - two different static segments are different subtrees and sort alphabetically (`/catalog` < `/s/…` < `/venues`);
 * - parameter names do not matter (`/:a/x` vs `/:b/y` is decided by `x` vs `y`); full path breaks ties.
 *
 * React Router ranks routes by specificity itself, so this order is for stable output, not for matching.
 */
export function compareRoutes(a: { path: string }, b: { path: string }): number {
  const as = a.path.split('/').filter(Boolean);
  const bs = b.path.split('/').filter(Boolean);
  const n = Math.max(as.length, bs.length);
  for (let i = 0; i < n; i++) {
    const x = as[i];
    const y = bs[i];
    if (x === undefined) return -1;
    if (y === undefined) return 1;
    const rx = segmentRank(x);
    const diff = segmentRank(y) - rx;
    if (diff !== 0) return diff;
    if (rx === STATIC_SEGMENT && x !== y) return compareText(x, y);
  }
  return compareText(a.path, b.path);
}

/**
 * Whether a route is served without login: `public` routes, and `bare` routes under `/s/` (client share
 * links, ARCHITECTURE §6). Such routes cannot require a permission (an anonymous visitor has no role).
 */
export function isAnonymousRoute(route: Pick<FeatureRoute, 'path' | 'layout'>): boolean {
  return route.layout === 'public' || (route.layout === 'bare' && normalizePath(route.path).startsWith('/s/'));
}

/** Returns a reason when `route` violates the FeatureRoute contract, else null. */
export function validateRoute(route: unknown): string | null {
  if (!route || typeof route !== 'object') return 'route must be an object';
  const r = route as Partial<FeatureRoute> & Record<string, unknown>;
  if (typeof r.path !== 'string' || !r.path.trim()) return 'path must be a non-empty string';
  if (/[\s?#]/.test(r.path)) return `path "${r.path}" must not contain spaces, "?" or "#"`;
  if (normalizePath(r.path) === '/*') return 'path "*" is reserved for the app shell\'s not-found page';
  if (!isComponentLike(r.Component)) return `Component of "${r.path}" must be a React component or React.lazy()`;
  if (typeof r.layout !== 'string' || !LAYOUTS.has(r.layout)) return `layout of "${r.path}" must be 'app', 'public' or 'bare'`;
  if (r.permission !== undefined && !isPermission(r.permission)) return `unknown permission "${String(r.permission)}"`;
  if (r.permission !== undefined && isAnonymousRoute(r as FeatureRoute)) {
    return `"${r.path}" is served without login, so it cannot require permission "${String(r.permission)}"`;
  }
  if (r.nav !== undefined) {
    const nav = r.nav as unknown as Record<string, unknown>;
    if (!nav || typeof nav !== 'object') return 'nav must be an object';
    if (typeof nav.labelKey !== 'string' || !nav.labelKey) return 'nav.labelKey must be a non-empty string';
    if (typeof nav.ns !== 'string' || !nav.ns) return 'nav.ns must be a non-empty string';
    if (!isComponentLike(nav.icon)) return 'nav.icon must be a lucide icon component';
    if (typeof nav.order !== 'number' || !Number.isFinite(nav.order)) return 'nav.order must be a finite number';
    if (nav.permission !== undefined && !isPermission(nav.permission)) return `unknown nav permission "${String(nav.permission)}"`;
    if (r.layout !== 'app') return 'nav entries are only supported for layout "app"';
    if (/[:*]/.test(r.path)) return `nav entry "${r.path}" must not contain parameters`;
  }
  return null;
}

export function buildRegistry(modules: Record<string, unknown>): Registry {
  const errors: string[] = [];
  const owners = new Map<string, string>();
  const routes: RegisteredRoute[] = [];

  const entries = Object.entries(modules).sort(([a], [b]) =>
    featureNameFromPath(a).localeCompare(featureNameFromPath(b)),
  );
  for (const [file, mod] of entries) {
    const feature = featureNameFromPath(file);
    const list = (mod as Partial<FeatureModule> | null | undefined)?.routes;
    if (!Array.isArray(list)) {
      errors.push(`[${feature}] routes.tsx must export "routes: FeatureRoute[]"`);
      continue;
    }
    list.forEach((route: unknown, index: number) => {
      const problem = validateRoute(route);
      if (problem) {
        errors.push(`[${feature}] route #${index}: ${problem}`);
        return;
      }
      const r = route as FeatureRoute;
      const path = normalizePath(r.path);
      const owner = owners.get(path);
      if (owner) {
        errors.push(`[${feature}] duplicate path "${path}" skipped, already defined by "${owner}"`);
        return;
      }
      owners.set(path, feature);
      routes.push({ ...r, path, feature });
    });
  }

  routes.sort(compareRoutes);

  const nav: NavItem[] = routes
    .filter((r): r is RegisteredRoute & { nav: NonNullable<FeatureRoute['nav']> } => !!r.nav)
    .map((r) => ({
      path: r.path,
      labelKey: r.nav.labelKey,
      ns: r.nav.ns,
      icon: r.nav.icon,
      order: r.nav.order,
      permission: r.nav.permission ?? r.permission,
      feature: r.feature,
    }))
    .sort((a, b) => a.order - b.order || a.path.localeCompare(b.path));

  return { routes, nav, errors };
}

const modules = import.meta.glob('../features/*/routes.tsx', { eager: true });

export const registry: Registry = buildRegistry(modules);

if (registry.errors.length && import.meta.env.MODE !== 'test') {
  logger.error(LOG_EVENT.FEATURE_REGISTRY_INVALID, { problems: registry.errors });
}

export const featureRoutes = registry.routes;
export const navItems = registry.nav;

/** Whether some feature registered exactly this path (e.g. '/profile'). */
export function hasRoute(path: string): boolean {
  const p = normalizePath(path);
  return registry.routes.some((r) => r.path === p);
}
