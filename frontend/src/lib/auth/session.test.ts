import { describe, expect, it } from 'vitest';
import { normalizeMembership, normalizeSession, normalizeUser } from './session';

const user = {
  id: 'u1',
  email: 'rina@melati.test',
  full_name: 'Rina Kartika',
  locale: 'id',
  is_active: true,
  is_superadmin: false,
  must_change_password: false,
  last_login_at: null,
  created_at: '2026-10-01T00:00:00Z',
};
const membership = (orgId: string, role: string, name: string) => ({
  id: `m-${orgId}`,
  org_id: orgId,
  user_id: 'u1',
  role,
  created_at: '2026-10-01T00:00:00Z',
  org: { id: orgId, name, slug: name.toLowerCase().replace(/\s+/g, '-'), kind: 'decorator' },
});

describe('normalizeSession', () => {
  it('reads AuthOut (login / register / refresh)', () => {
    const session = normalizeSession({
      access_token: 'a',
      refresh_token: 'r',
      token_type: 'bearer',
      expires_in: 100,
      user,
      memberships: [membership('o1', 'owner', 'Melati Dekorasi'), membership('o2', 'designer', 'Hotel Mawar')],
    });
    expect(session?.user).toMatchObject({ id: 'u1', email: 'rina@melati.test', full_name: 'Rina Kartika', must_change_password: false });
    expect(session?.memberships).toEqual([
      { id: 'm-o1', orgId: 'o1', role: 'owner', org: { id: 'o1', name: 'Melati Dekorasi', slug: 'melati-dekorasi', kind: 'decorator' } },
      { id: 'm-o2', orgId: 'o2', role: 'designer', org: { id: 'o2', name: 'Hotel Mawar', slug: 'hotel-mawar', kind: 'decorator' } },
    ]);
  });

  it('merges MeOut.current_org (timezone, settings) into its membership', () => {
    const session = normalizeSession({
      user,
      memberships: [membership('o1', 'owner', 'Melati'), membership('o2', 'sales', 'Mawar')],
      current_org: { id: 'o2', name: 'Mawar Bali', slug: 'mawar', kind: 'decorator', timezone: 'Asia/Makassar', settings: { gemini_mode: 'off' } },
      role: 'sales',
      permissions: ['venue.read'],
    });
    const o2 = session?.memberships.find((m) => m.orgId === 'o2');
    expect(o2?.org).toMatchObject({ name: 'Mawar Bali', timezone: 'Asia/Makassar', settings: { gemini_mode: 'off' } });
    expect(session?.memberships.find((m) => m.orgId === 'o1')?.org.timezone).toBeUndefined();
  });

  it('tolerates missing org briefs, duplicates and junk', () => {
    const session = normalizeSession({
      user,
      memberships: [{ id: 'm1', org_id: 'o1', role: 'crew', org: null }, { id: 'm1b', org_id: 'o1', role: 'owner' }, { role: 'owner' }, 'junk'],
    });
    expect(session?.memberships).toEqual([{ id: 'm1', orgId: 'o1', role: 'crew', org: { id: 'o1', name: 'o1', slug: undefined, kind: undefined } }]);
    expect(normalizeSession(null)).toBeNull();
    expect(normalizeSession({ user: { id: 'x' } })).toBeNull();
    expect(normalizeSession({ memberships: [] })).toBeNull();
  });

  it('normalizes users and memberships individually', () => {
    expect(normalizeUser({ id: 1, email: 'a@b.c' })).toMatchObject({ id: '1', email: 'a@b.c', full_name: 'a@b.c', is_superadmin: false });
    expect(normalizeMembership({ org_id: 'o', role: 'owner' })).toMatchObject({ id: 'o:owner', orgId: 'o', role: 'owner' });
    expect(normalizeMembership({ org_id: 'o' })).toBeNull();
  });
});
