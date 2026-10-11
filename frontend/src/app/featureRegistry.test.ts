import { forwardRef, lazy, memo } from 'react';
import { describe, expect, it } from 'vitest';
import { Building2, Store } from 'lucide-react';
import {
  buildRegistry,
  compareRoutes,
  featureNameFromPath,
  hasRoute,
  isAnonymousRoute,
  isComponentLike,
  normalizePath,
  registry,
  validateRoute,
} from './featureRegistry';

const Page = () => null;
const LazyPage = lazy(async () => ({ default: Page }));

describe('validateRoute', () => {
  it('accepts valid routes (function, lazy, memo components)', () => {
    expect(validateRoute({ path: '/a', Component: Page, layout: 'app' })).toBeNull();
    expect(validateRoute({ path: '/a', Component: LazyPage, layout: 'public' })).toBeNull();
    expect(validateRoute({ path: '/a', Component: memo(Page), layout: 'bare', permission: 'ar.edit' })).toBeNull();
    expect(
      validateRoute({ path: '/venues', Component: Page, layout: 'app', nav: { labelKey: 'nav.venues', ns: 'venues', icon: Building2, order: 10 } }),
    ).toBeNull();
  });

  it.each([
    [null, 'route must be an object'],
    [{ path: '', Component: Page, layout: 'app' }, 'path must be a non-empty string'],
    [{ path: '/a b', Component: Page, layout: 'app' }, 'must not contain spaces'],
    [{ path: '/a?x=1', Component: Page, layout: 'app' }, 'must not contain spaces'],
    [{ path: '/a', Component: 'Page', layout: 'app' }, 'must be a React component'],
    [{ path: '/a', Component: Page, layout: 'modal' }, "layout of \"/a\" must be 'app', 'public' or 'bare'"],
    [{ path: '/a', Component: Page, layout: 'app', permission: 'venue.destroy' }, 'unknown permission'],
    [{ path: '/a', Component: Page, layout: 'app', nav: { labelKey: '', ns: 'x', icon: Building2, order: 1 } }, 'nav.labelKey'],
    [{ path: '/a', Component: Page, layout: 'app', nav: { labelKey: 'k', ns: 'x', icon: 'icon', order: 1 } }, 'nav.icon'],
    [{ path: '/a', Component: Page, layout: 'app', nav: { labelKey: 'k', ns: 'x', icon: Building2, order: Number.NaN } }, 'nav.order'],
    [{ path: '/a', Component: Page, layout: 'public', nav: { labelKey: 'k', ns: 'x', icon: Building2, order: 1 } }, 'only supported for layout "app"'],
    [{ path: '/a/:id', Component: Page, layout: 'app', nav: { labelKey: 'k', ns: 'x', icon: Building2, order: 1 } }, 'must not contain parameters'],
    [{ path: '*', Component: Page, layout: 'app' }, 'reserved'],
    [{ path: '/*', Component: Page, layout: 'public' }, 'reserved'],
    [{ path: '/s/:token', Component: Page, layout: 'public', permission: 'event.read' }, 'served without login'],
    [{ path: '/s/:token/ar/:sceneId', Component: Page, layout: 'bare', permission: 'ar.edit' }, 'served without login'],
  ])('rejects %j', (route, message) => {
    expect(validateRoute(route)).toContain(message);
  });

  it('allows permissions on authenticated bare routes', () => {
    expect(validateRoute({ path: '/events/:eventId/options/:sceneId/ar', Component: Page, layout: 'bare', permission: 'event.read' })).toBeNull();
    expect(isAnonymousRoute({ path: '/s/:token/ar/:sceneId', layout: 'bare' })).toBe(true);
    expect(isAnonymousRoute({ path: '/ar/item/:itemId', layout: 'bare' })).toBe(false);
    expect(isAnonymousRoute({ path: '/login', layout: 'public' })).toBe(true);
    expect(isAnonymousRoute({ path: '/venues', layout: 'app' })).toBe(false);
  });
});

describe('helpers', () => {
  it('normalizes paths', () => {
    expect(normalizePath('venues/')).toBe('/venues');
    expect(normalizePath('//venues//new/')).toBe('/venues/new');
    expect(normalizePath('/')).toBe('/');
  });

  it('extracts feature names', () => {
    expect(featureNameFromPath('../features/venues/routes.tsx')).toBe('venues');
    expect(featureNameFromPath('..\\features\\quotes\\routes.tsx')).toBe('quotes');
  });

  it('recognizes component-like values', () => {
    expect(isComponentLike(Page)).toBe(true);
    expect(isComponentLike(LazyPage)).toBe(true);
    expect(isComponentLike(forwardRef(() => null))).toBe(true);
    expect(isComponentLike(Store)).toBe(true);
    expect(isComponentLike({})).toBe(false);
    expect(isComponentLike(null)).toBe(false);
  });

  it('orders static segments before params, params before splats', () => {
    const paths = ['/venues/:venueId', '/venues/new', '*', '/venues', '/venues/:venueId/photos/:photoId', '/a/:x?'];
    expect([...paths].map((path) => ({ path })).sort(compareRoutes).map((r) => r.path)).toEqual([
      '/a/:x?',
      '/venues',
      '/venues/new',
      '/venues/:venueId',
      '/venues/:venueId/photos/:photoId',
      '*',
    ]);
  });
});

describe('buildRegistry', () => {
  const modules = {
    '../features/venues/routes.tsx': {
      routes: [
        { path: '/venues/:venueId', Component: Page, layout: 'app', permission: 'venue.read' },
        { path: '/venues', Component: LazyPage, layout: 'app', permission: 'venue.read', nav: { labelKey: 'nav.venues', ns: 'venues', icon: Building2, order: 20 } },
        { path: '/venues/new/', Component: Page, layout: 'app', permission: 'venue.write' },
      ],
    },
    '../features/catalog/routes.tsx': {
      routes: [
        { path: '/catalog', Component: Page, layout: 'app', nav: { labelKey: 'nav.catalog', ns: 'catalog', icon: Store, order: 10, permission: 'catalog.read' } },
        { path: '/venues', Component: Page, layout: 'app' }, // duplicate of venues' path (catalog sorts first → wins)
        { path: 'bad path', Component: Page, layout: 'app' },
      ],
    },
    '../features/broken/routes.tsx': { default: [] },
    '../features/share/routes.tsx': { routes: [{ path: '/s/:token', Component: Page, layout: 'public' }] },
  };

  it('validates, normalizes, de-duplicates and sorts routes', () => {
    const reg = buildRegistry(modules);
    expect(reg.routes.map((r) => `${r.feature}:${r.path}`)).toEqual([
      'catalog:/catalog',
      'share:/s/:token',
      'catalog:/venues',
      'venues:/venues/new',
      'venues:/venues/:venueId',
    ]);
    // Exactly the three contract violations in the fixture, in feature-name order.
    expect(reg.errors).toEqual([
      '[broken] routes.tsx must export "routes: FeatureRoute[]"',
      '[catalog] route #2: path "bad path" must not contain spaces, "?" or "#"',
      '[venues] duplicate path "/venues" (already defined by "catalog") — skipped',
    ]);
  });

  it('sorts subtrees alphabetically and parents before children', () => {
    const reg = buildRegistry({
      '../features/x/routes.tsx': {
        routes: [
          { path: '/events/:eventId/options/:sceneId/studio', Component: Page, layout: 'app' },
          { path: '/events/calendar', Component: Page, layout: 'app' },
          { path: '/events/:eventId', Component: Page, layout: 'app' },
          { path: '/catalog/items/:itemId', Component: Page, layout: 'app' },
          { path: '/', Component: Page, layout: 'app' },
          { path: '/events', Component: Page, layout: 'app' },
        ],
      },
    });
    expect(reg.routes.map((r) => r.path)).toEqual([
      '/',
      '/catalog/items/:itemId',
      '/events',
      '/events/calendar',
      '/events/:eventId',
      '/events/:eventId/options/:sceneId/studio',
    ]);
  });

  it('builds nav items sorted by order with inherited permissions', () => {
    const reg = buildRegistry({
      '../features/a/routes.tsx': {
        routes: [
          { path: '/second', Component: Page, layout: 'app', permission: 'quote.read', nav: { labelKey: 'b', ns: 'a', icon: Store, order: 20 } },
          { path: '/first', Component: Page, layout: 'app', nav: { labelKey: 'a', ns: 'a', icon: Store, order: 10, permission: 'metrics.read' } },
          { path: '/hidden', Component: Page, layout: 'app' },
        ],
      },
    });
    expect(reg.errors).toEqual([]);
    expect(reg.nav.map((n) => [n.path, n.permission])).toEqual([
      ['/first', 'metrics.read'],
      ['/second', 'quote.read'],
    ]);
  });

  it('handles empty input', () => {
    expect(buildRegistry({})).toEqual({ routes: [], nav: [], errors: [] });
  });
});

describe('real registry', () => {
  it('discovers the auth feature routes', () => {
    const auth = registry.routes.filter((r) => r.feature === 'auth');
    expect(auth.map((r) => [r.path, r.layout])).toEqual([
      ['/login', 'public'],
      ['/register', 'public'],
    ]);
    expect(registry.errors.filter((e) => e.startsWith('[auth]'))).toEqual([]);
    expect(hasRoute('/login')).toBe(true);
    expect(hasRoute('/login/')).toBe(true);
    expect(hasRoute('/definitely-not-a-route')).toBe(false);
  });
});
