import { useCallback, useContext } from 'react';
import { can, type Permission } from '@/lib/permissions';
import { AuthContext, type AuthContextValue } from './context';

/** Session state and actions: `{ user, org, role, memberships, switchOrg, logout, … }`. */
export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth() must be used inside <AuthProvider>');
  return ctx;
}

/** True when the current role in the current organization holds `permission` (undefined → true). */
export function useCan(permission: Permission | null | undefined): boolean {
  const { role } = useAuth();
  return can(role, permission);
}

/** Permission checker for loops/lists (hooks cannot be called conditionally). */
export function useCanFn(): (permission: Permission | null | undefined) => boolean {
  const { role } = useAuth();
  return useCallback((permission) => can(role, permission), [role]);
}
