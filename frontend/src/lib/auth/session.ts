/**
 * Session model (user + memberships) and tolerant normalization of auth responses
 * (`POST /auth/login|register` → TokenPair + user + memberships, `GET /auth/me`).
 */
import type { OrgKind, Role } from '@/lib/enums';

export interface AuthOrg {
  id: string;
  name: string;
  slug?: string;
  kind?: OrgKind | string;
  default_locale?: string;
  timezone?: string;
  currency?: string;
  [key: string]: unknown;
}

export interface AuthMembership {
  /** Membership id (used by `/org/members/{membership_id}`). */
  id: string;
  orgId: string;
  role: Role;
  org: AuthOrg;
}

export interface AuthUser {
  id: string;
  email: string;
  full_name: string;
  locale?: string;
  is_active?: boolean;
  is_superadmin?: boolean;
  must_change_password?: boolean;
  last_login_at?: string | null;
  [key: string]: unknown;
}

export interface Session {
  user: AuthUser;
  memberships: AuthMembership[];
}

export interface RegisterPayload {
  email: string;
  password: string;
  full_name: string;
  org_name: string;
  org_kind: OrgKind;
  locale: string;
}

type Obj = Record<string, unknown>;

function asObj(v: unknown): Obj | null {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Obj) : null;
}

function str(v: unknown): string | undefined {
  return typeof v === 'string' ? v : typeof v === 'number' ? String(v) : undefined;
}

export function normalizeUser(raw: unknown): AuthUser | null {
  const u = asObj(raw);
  if (!u) return null;
  const id = str(u.id);
  const email = str(u.email);
  if (!id || !email) return null;
  return {
    ...u,
    id,
    email,
    full_name: str(u.full_name) ?? str(u.name) ?? email,
    locale: str(u.locale),
    is_active: u.is_active === undefined ? undefined : Boolean(u.is_active),
    is_superadmin: Boolean(u.is_superadmin),
    must_change_password: Boolean(u.must_change_password),
  };
}

export function normalizeMembership(raw: unknown): AuthMembership | null {
  const m = asObj(raw);
  if (!m) return null;
  const orgObj = asObj(m.org) ?? asObj(m.organization);
  const orgId = str(m.org_id) ?? str(orgObj?.id);
  const role = str(m.role);
  if (!orgId || !role) return null;
  const org: AuthOrg = {
    ...(orgObj ?? {}),
    id: orgId,
    name: str(orgObj?.name) ?? str(m.org_name) ?? orgId,
    slug: str(orgObj?.slug) ?? str(m.org_slug),
    kind: str(orgObj?.kind) ?? str(m.org_kind),
  };
  return {
    id: str(m.id) ?? str(m.membership_id) ?? `${orgId}:${role}`,
    orgId,
    role: role as Role,
    org,
  };
}

/**
 * Accepts `{user, memberships}`, `{user: {..., memberships}}` or a bare user object with `memberships`.
 * Returns null when no valid user is present.
 */
export function normalizeSession(body: unknown): Session | null {
  const b = asObj(body);
  if (!b) return null;
  const userRaw = asObj(b.user) ?? (b.email ? b : null);
  const user = normalizeUser(userRaw);
  if (!user) return null;
  const list = Array.isArray(b.memberships)
    ? b.memberships
    : Array.isArray(userRaw?.memberships)
      ? (userRaw.memberships as unknown[])
      : Array.isArray(b.orgs)
        ? (b.orgs as unknown[])
        : [];
  const seen = new Set<string>();
  const memberships: AuthMembership[] = [];
  // `GET /auth/me` adds the full current organization (timezone, locale, settings…) as `current_org`;
  // membership entries only carry a brief (id, name, slug, kind).
  const currentOrg = asObj(b.current_org);
  for (const item of list) {
    const m = normalizeMembership(item);
    if (m && !seen.has(m.orgId)) {
      seen.add(m.orgId);
      if (currentOrg && str(currentOrg.id) === m.orgId) m.org = { ...m.org, ...currentOrg, id: m.orgId, name: str(currentOrg.name) ?? m.org.name };
      memberships.push(m);
    }
  }
  // Do not keep nested membership copies on the user object.
  if ('memberships' in user) delete (user as Obj).memberships;
  return { user, memberships };
}
