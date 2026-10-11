/**
 * Role → permission matrix. Mirrors `backend/app/core/permissions.py` (ARCHITECTURE §2.6) exactly.
 * The backend is the authority; the frontend uses this only to hide/disable UI the user cannot use.
 */
import type { Role } from './enums';

export const PERMISSIONS = [
  'org.manage',
  'venue.read',
  'venue.write',
  'venue.share',
  'catalog.read',
  'catalog.write',
  'catalog.price',
  'client.read',
  'client.write',
  'client.erase',
  'event.read',
  'event.write',
  'scene.write',
  'scene.approve',
  'ai.generate',
  'share.manage',
  'comment.respond',
  'quote.read',
  'quote.write',
  'setup.read',
  'setup.check',
  'ar.edit',
  'metrics.read',
] as const;

export type Permission = (typeof PERMISSIONS)[number];

const ALL: readonly Role[] = ['owner', 'designer', 'sales', 'crew'];

/** Which roles hold each permission (the §2.6 table, column by column). */
export const PERMISSION_ROLES: Readonly<Record<Permission, readonly Role[]>> = {
  'org.manage': ['owner'],
  'venue.read': ALL,
  'venue.write': ['owner', 'designer'],
  'venue.share': ['owner'],
  'catalog.read': ALL,
  'catalog.write': ['owner', 'designer'],
  'catalog.price': ['owner', 'sales'],
  'client.read': ['owner', 'designer', 'sales'],
  'client.write': ['owner', 'sales'],
  'client.erase': ['owner'],
  'event.read': ALL,
  'event.write': ['owner', 'designer', 'sales'],
  'scene.write': ['owner', 'designer'],
  'scene.approve': ['owner', 'designer'],
  'ai.generate': ['owner', 'designer'],
  'share.manage': ['owner', 'designer', 'sales'],
  'comment.respond': ['owner', 'designer', 'sales'],
  'quote.read': ['owner', 'designer', 'sales'],
  'quote.write': ['owner', 'sales'],
  'setup.read': ALL,
  'setup.check': ALL,
  'ar.edit': ['owner', 'designer'],
  'metrics.read': ['owner', 'sales'],
};

/** Inverse view: the set of permissions each role holds. */
export const ROLE_PERMISSIONS: Readonly<Record<Role, ReadonlySet<Permission>>> = (() => {
  const out: Record<Role, Set<Permission>> = {
    owner: new Set(),
    designer: new Set(),
    sales: new Set(),
    crew: new Set(),
  };
  for (const perm of PERMISSIONS) {
    for (const role of PERMISSION_ROLES[perm]) out[role].add(perm);
  }
  return out;
})();

const PERMISSION_SET: ReadonlySet<string> = new Set(PERMISSIONS);

export function isPermission(value: unknown): value is Permission {
  return typeof value === 'string' && PERMISSION_SET.has(value);
}

/**
 * True when `role` holds `permission`. Unknown/missing roles hold nothing; an undefined permission
 * means "no permission required".
 */
export function can(role: Role | null | undefined, permission: Permission | null | undefined): boolean {
  if (!permission) return true;
  if (!role) return false;
  return ROLE_PERMISSIONS[role]?.has(permission) ?? false;
}

export function canAll(role: Role | null | undefined, permissions: readonly Permission[]): boolean {
  return permissions.every((p) => can(role, p));
}

export function canAny(role: Role | null | undefined, permissions: readonly Permission[]): boolean {
  return permissions.length === 0 || permissions.some((p) => can(role, p));
}
