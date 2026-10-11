import { createContext } from 'react';
import type { ApiError } from '@/api/errors';
import type { Role } from '@/lib/enums';
import type { Permission } from '@/lib/permissions';
import type { AuthMembership, AuthOrg, AuthUser, RegisterPayload, Session } from './session';

export type AuthStatus = 'loading' | 'authenticated' | 'unauthenticated' | 'error';

/** Why the user is logged out: they clicked "log out", or the session expired/was revoked. */
export type LogoutReason = 'user' | 'expired' | null;

export interface AuthContextValue {
  status: AuthStatus;
  user: AuthUser | null;
  memberships: AuthMembership[];
  /** Membership of the current organization. */
  membership: AuthMembership | null;
  org: AuthOrg | null;
  orgId: string | null;
  role: Role | null;
  logoutReason: LogoutReason;
  /** Error that prevented loading the session (status `error`, e.g. offline without a cached profile). */
  bootError: ApiError | null;
  login(email: string, password: string): Promise<Session>;
  register(payload: RegisterPayload): Promise<Session>;
  logout(): Promise<void>;
  /** Switches the current organization (clears cached data of the previous one). */
  switchOrg(orgId: string): Promise<void>;
  /** Re-reads `/auth/me`. */
  refreshUser(): Promise<Session | null>;
  /** `PATCH /auth/me` (full_name, locale, current_password + new_password). */
  updateProfile(patch: Record<string, unknown>): Promise<Session | null>;
  changePassword(currentPassword: string, newPassword: string): Promise<void>;
  /** Retries the initial session load after an error. */
  retry(): void;
  can(permission: Permission | null | undefined): boolean;
}

export const AuthContext = createContext<AuthContextValue | null>(null);
AuthContext.displayName = 'AuthContext';
