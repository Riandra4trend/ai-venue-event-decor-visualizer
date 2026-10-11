/**
 * Feature route contract (ARCHITECTURE §6). Every `src/features/<name>/routes.tsx` exports
 * `routes: FeatureRoute[]`; the app shell discovers them through `featureRegistry.ts`.
 *
 *   export const routes: FeatureRoute[] = [
 *     { path: '/venues', Component: lazy(() => import('./pages/VenueListPage')), layout: 'app',
 *       permission: 'venue.read',
 *       nav: { labelKey: 'nav.venues', ns: 'venues', icon: Building2, order: 20 } },
 *   ];
 *
 * Layouts: `app` = authenticated shell with sidebar/topbar (redirects to /login); `public` = no auth,
 * minimal branded shell (login, share pages); `bare` = full screen (AR/3D), auth required unless the
 * path starts with `/s/`.
 */
import type { ComponentType, LazyExoticComponent } from 'react';
import type { LucideIcon } from 'lucide-react';
import type { Permission } from '@/lib/permissions';

export type RouteLayout = 'app' | 'public' | 'bare';

export interface FeatureRoute {
  path: string;
  Component: LazyExoticComponent<ComponentType> | ComponentType;
  layout: 'app' | 'public' | 'bare';
  permission?: Permission;
  nav?: { labelKey: string; ns: string; icon: LucideIcon; order: number; permission?: Permission };
}

export interface FeatureModule {
  routes: FeatureRoute[];
}

/** A validated route with the feature folder it came from. */
export interface RegisteredRoute extends FeatureRoute {
  feature: string;
}

export interface NavItem {
  path: string;
  labelKey: string;
  ns: string;
  icon: LucideIcon;
  order: number;
  permission?: Permission;
  feature: string;
}
