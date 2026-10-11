import { House } from 'lucide-react';
import { useCanFn } from '@/lib/auth/hooks';
import { navItems } from './featureRegistry';
import type { NavItem } from './types';

/** Synthetic "Home" entry used when no feature contributes a nav item for '/'. */
export const HOME_NAV: NavItem = { path: '/', labelKey: 'nav.home', ns: 'common', icon: House, order: 0, feature: 'app' };

/** Sidebar entries the current role may open, in order (with a Home entry first). */
export function useNavItems(): NavItem[] {
  const can = useCanFn();
  const visible = navItems.filter((item) => can(item.permission));
  return visible.some((item) => item.path === '/') ? visible : [HOME_NAV, ...visible];
}
