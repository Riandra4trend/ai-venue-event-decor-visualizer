/**
 * Mirror check: the frontend copies of the backend contract must match it exactly.
 *
 * `__fixtures__/contract.json` is generated from `backend/app/core/enums.py` + `permissions.py` by
 * `backend/app/scripts/export_contract.py` (the backend test-suite fails when the committed file is stale).
 * When this test fails, update `src/lib/enums.ts`, `src/lib/permissions.ts` or `locales/*\/enums.json`
 * (never the fixture).
 */
import { describe, expect, it } from 'vitest';
import enLabels from '@/i18n/locales/en/enums.json';
import idLabels from '@/i18n/locales/id/enums.json';
import contract from './__fixtures__/contract.json';
import { ENUMS, PROTECTED_ZONE_LABELS, ROLES, TERMINAL_JOB_STATUSES, type EnumName } from './enums';
import { PERMISSION_ROLES, PERMISSIONS, ROLE_PERMISSIONS, can, type Permission } from './permissions';

type Labels = Record<string, Record<string, string>>;
const backendEnums = contract.enums as Record<string, string[]>;
const backendLabels = contract.enum_labels as Record<string, Record<string, { en: string; id: string }>>;
const backendRolePerms = contract.role_permissions as Record<string, string[]>;

describe('enums.ts mirrors backend app/core/enums.py', () => {
  it('has exactly the backend enums', () => {
    expect(Object.keys(ENUMS).sort()).toEqual(Object.keys(backendEnums).sort());
  });

  it.each(Object.keys(backendEnums))('%s has the same values in the same order', (name) => {
    expect([...ENUMS[name as EnumName]]).toEqual(backendEnums[name]);
  });

  it('derived constants match (as sets)', () => {
    expect([...PROTECTED_ZONE_LABELS].sort()).toEqual([...contract.protected_zone_labels].sort());
    expect([...TERMINAL_JOB_STATUSES].sort()).toEqual([...contract.terminal_job_statuses].sort());
  });
});

describe('permissions.ts mirrors backend app/core/permissions.py', () => {
  it('lists the same permissions in the same order', () => {
    expect([...PERMISSIONS]).toEqual(contract.permissions);
  });

  it('covers exactly the backend roles', () => {
    expect([...ROLES].sort()).toEqual(Object.keys(backendRolePerms).sort());
    expect(Object.keys(ROLE_PERMISSIONS).sort()).toEqual(Object.keys(backendRolePerms).sort());
  });

  it.each(Object.keys(backendRolePerms))('role %s holds exactly the backend permissions', (role) => {
    const frontend = [...(ROLE_PERMISSIONS as Record<string, ReadonlySet<string>>)[role]!].sort();
    expect(frontend).toEqual(backendRolePerms[role]);
  });

  it('PERMISSION_ROLES and can() agree with the matrix', () => {
    for (const perm of contract.permissions as Permission[]) {
      const holders = Object.keys(backendRolePerms).filter((r) => backendRolePerms[r]!.includes(perm));
      expect([...PERMISSION_ROLES[perm]].sort()).toEqual(holders.sort());
      for (const role of ROLES) expect(can(role, perm)).toBe(holders.includes(role));
    }
  });
});

describe('locales/*/enums.json mirror the backend labels (also served by /meta/enums)', () => {
  it.each([
    ['en', enLabels as Labels],
    ['id', idLabels as Labels],
  ] as const)('%s labels are identical', (locale, labels) => {
    expect(Object.keys(labels).sort()).toEqual(Object.keys(backendEnums).sort());
    for (const [name, values] of Object.entries(backendEnums)) {
      expect(Object.keys(labels[name] ?? {}), name).toEqual(values);
      for (const value of values) {
        expect(labels[name]![value], `${name}.${value}`).toBe(backendLabels[name]![value]![locale]);
      }
    }
  });
});
