import { describe, expect, it } from 'vitest';
import { ROLES, type Role } from './enums';
import { can, canAll, canAny, isPermission, PERMISSIONS, ROLE_PERMISSIONS, type Permission } from './permissions';

/** ARCHITECTURE §2.6, transcribed row by row: [permission, owner, designer, sales, crew]. */
const MATRIX: Array<[Permission, boolean, boolean, boolean, boolean]> = [
  ['org.manage', true, false, false, false],
  ['venue.read', true, true, true, true],
  ['venue.write', true, true, false, false],
  ['venue.share', true, false, false, false],
  ['catalog.read', true, true, true, true],
  ['catalog.write', true, true, false, false],
  ['catalog.price', true, false, true, false],
  ['client.read', true, true, true, false],
  ['client.write', true, false, true, false],
  ['client.erase', true, false, false, false],
  ['event.read', true, true, true, true],
  ['event.write', true, true, true, false],
  ['scene.write', true, true, false, false],
  ['scene.approve', true, true, false, false],
  ['ai.generate', true, true, false, false],
  ['share.manage', true, true, true, false],
  ['comment.respond', true, true, true, false],
  ['quote.read', true, true, true, false],
  ['quote.write', true, false, true, false],
  ['setup.read', true, true, true, true],
  ['setup.check', true, true, true, true],
  ['ar.edit', true, true, false, false],
  ['metrics.read', true, false, true, false],
];

describe('permission matrix', () => {
  it('covers exactly the permissions of §2.6', () => {
    expect([...PERMISSIONS].sort()).toEqual(MATRIX.map(([p]) => p).sort());
  });

  it.each(MATRIX)('%s → owner=%s designer=%s sales=%s crew=%s', (perm, owner, designer, sales, crew) => {
    const expected: Record<Role, boolean> = { owner, designer, sales, crew };
    for (const role of ROLES) expect(can(role, perm)).toBe(expected[role]);
  });

  it('has the expected permission counts per role', () => {
    expect(ROLE_PERMISSIONS.owner.size).toBe(23);
    expect(ROLE_PERMISSIONS.designer.size).toBe(16);
    expect(ROLE_PERMISSIONS.sales.size).toBe(14);
    expect(ROLE_PERMISSIONS.crew.size).toBe(5);
  });

  it('denies unknown/missing roles and allows missing permissions', () => {
    expect(can(null, 'venue.read')).toBe(false);
    expect(can(undefined, 'venue.read')).toBe(false);
    expect(can('auditor' as Role, 'venue.read')).toBe(false);
    expect(can('crew', undefined)).toBe(true);
  });

  it('combines permissions', () => {
    expect(canAll('sales', ['quote.write', 'catalog.price'])).toBe(true);
    expect(canAll('designer', ['quote.write', 'scene.write'])).toBe(false);
    expect(canAny('crew', ['quote.write', 'setup.check'])).toBe(true);
    expect(canAny('crew', [])).toBe(true);
  });

  it('recognizes permission strings', () => {
    expect(isPermission('ar.edit')).toBe(true);
    expect(isPermission('ar.delete')).toBe(false);
    expect(isPermission(42)).toBe(false);
  });
});
