/**
 * AuthProvider — owns the signed-in session (user, memberships, current org) for the whole app.
 *
 * - Boot: with stored tokens it loads `GET /auth/me`; offline it falls back to the cached profile so the
 *   shell (and offline AR) still opens; without a cache it reports `status: 'error'` with a retry.
 * - Reacts to token changes from the API client (refresh failure → `expired`) and from other tabs
 *   (logout elsewhere → logged out here with the same reason; login elsewhere → session reloaded).
 * - Logout and user/org changes clear the React Query cache so no data leaks between accounts/orgs.
 * - When the server rejects the current organization (membership removed), reloads the session and falls
 *   back to an organization the user still belongs to.
 * - Adopts the profile locale after login unless the user picked a language on this device; explicit
 *   language changes are saved to the profile (best effort).
 * - Keeps the date formatter timezone in sync with the current organization.
 */
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { api } from '@/api/client';
import { API_BASE } from '@/api/config';
import { ApiError, badResponseError, isAbortError, isApiError, toApiError } from '@/api/errors';
import { toast } from '@/components/ui/Toast';
import i18n, { getLocale, hasExplicitLocale, normalizeLocale, setLocale } from '@/i18n';
import type { Role } from '@/lib/enums';
import { setDefaultTimeZone } from '@/lib/format';
import { can as canRole, type Permission } from '@/lib/permissions';
import { readJSON, readString, removeKey, STORAGE_KEYS, writeJSON } from '@/lib/storage';
import { AuthContext, type AuthContextValue, type AuthStatus, type LogoutReason } from './context';
import { normalizeSession, type AuthMembership, type RegisterPayload, type Session } from './session';
import {
  clearTokens,
  getOrgId,
  getSessionEndReason,
  getTokens,
  setOrgId,
  setTokens,
  subscribeOrgAccessLost,
  subscribeTokens,
  tokensFromResponse,
} from './tokens';

interface State {
  status: AuthStatus;
  session: Session | null;
  orgId: string | null;
  logoutReason: LogoutReason;
  bootError: ApiError | null;
}

const LOGGED_OUT: State = { status: 'unauthenticated', session: null, orgId: null, logoutReason: null, bootError: null };

function pickOrgId(memberships: AuthMembership[], preferred: string | null): string | null {
  if (preferred && memberships.some((m) => m.orgId === preferred)) return preferred;
  return memberships[0]?.orgId ?? null;
}

function cachedSession(): Session | null {
  return normalizeSession(readJSON<unknown>(STORAGE_KEYS.me, null));
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [state, setState] = useState<State>(() =>
    getTokens() ? { ...LOGGED_OUT, status: 'loading' } : LOGGED_OUT,
  );
  const [bootKey, setBootKey] = useState(0);
  const stateRef = useRef(state);
  useLayoutEffect(() => {
    stateRef.current = state;
  }, [state]);
  const explicitLogout = useRef(false);

  const applySession = useCallback((session: Session) => {
    const previous = stateRef.current;
    const orgId = pickOrgId(session.memberships, previous.orgId ?? getOrgId());
    const userChanged = !!previous.session && previous.session.user.id !== session.user.id;
    const orgChanged = !!previous.orgId && previous.orgId !== orgId;
    if (userChanged || orgChanged) queryClient.clear(); // cached data belongs to another account / org
    writeJSON(STORAGE_KEYS.me, session);
    if (orgId !== getOrgId()) setOrgId(orgId);
    const org = session.memberships.find((m) => m.orgId === orgId)?.org;
    setDefaultTimeZone(org?.timezone);
    const next: State = { status: 'authenticated', session, orgId, logoutReason: null, bootError: null };
    stateRef.current = next;
    setState(next);
    const profileLocale = normalizeLocale(session.user.locale);
    if (profileLocale && !hasExplicitLocale() && profileLocale !== getLocale()) {
      void setLocale(profileLocale, { persist: false });
    }
  }, [queryClient]);

  const toLoggedOut = useCallback(
    (reason: LogoutReason) => {
      removeKey(STORAGE_KEYS.me);
      void queryClient.cancelQueries();
      queryClient.clear();
      setDefaultTimeZone(null);
      const next: State = { ...LOGGED_OUT, logoutReason: reason };
      stateRef.current = next;
      setState(next);
    },
    [queryClient],
  );

  const loadMe = useCallback(
    async (signal?: AbortSignal): Promise<Session> => {
      const body = await api.get<unknown>('/auth/me', { signal });
      const session = normalizeSession(body);
      if (!session) throw badResponseError(200);
      return session;
    },
    [],
  );

  // Initial load (and retries).
  useEffect(() => {
    if (!getTokens()) {
      if (stateRef.current.status === 'loading') setState(LOGGED_OUT);
      return;
    }
    const controller = new AbortController();
    setState((s) => (s.status === 'error' ? { ...s, status: 'loading', bootError: null } : s));
    loadMe(controller.signal)
      .then((session) => {
        if (!controller.signal.aborted) applySession(session);
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted || isAbortError(err)) return;
        if (isApiError(err) && (err.status === 401 || err.status === 403)) {
          clearTokens('expired');
          toLoggedOut('expired');
          return;
        }
        const cached = cachedSession();
        if (cached) applySession(cached);
        else setState({ ...LOGGED_OUT, status: 'error', bootError: toApiError(err) });
      });
    return () => controller.abort();
  }, [bootKey, loadMe, applySession, toLoggedOut]);

  // Token changes: expiry/revocation in this tab, logout/login in other tabs.
  useEffect(
    () =>
      subscribeTokens((tokens, source) => {
        if (!tokens) {
          if (stateRef.current.status !== 'unauthenticated') {
            // Another tab's explicit logout is reported as such (no "session expired" warning).
            toLoggedOut(explicitLogout.current ? 'user' : (getSessionEndReason() ?? 'expired'));
          }
          explicitLogout.current = false;
          return;
        }
        if (source === 'external') setBootKey((k) => k + 1); // re-validate (maybe another user)
      }),
    [toLoggedOut],
  );

  // The server rejected this tab's organization (membership removed) → reload and fall back to another.
  const orgResync = useRef(false);
  useEffect(
    () =>
      subscribeOrgAccessLost((lostOrgId) => {
        const s = stateRef.current;
        if (s.status !== 'authenticated' || orgResync.current) return;
        if (lostOrgId && s.orgId && lostOrgId !== s.orgId) return; // late response for an org we already left
        orgResync.current = true;
        const before = s.orgId;
        loadMe()
          .then((session) => {
            if (stateRef.current.status !== 'authenticated') return;
            applySession(session);
            const after = stateRef.current.orgId;
            const name = session.memberships.find((m) => m.orgId === after)?.org.name;
            if (before && after && after !== before && name) toast.warning(i18n.t('common:shell.orgAccessLost', { name }));
          })
          .catch(() => {
            /* the next request / boot retries */
          })
          .finally(() => {
            orgResync.current = false;
          });
      }),
    [loadMe, applySession],
  );

  // Back online after booting from the cached profile → refresh it.
  useEffect(() => {
    const onOnline = () => {
      if (stateRef.current.status === 'authenticated' || stateRef.current.status === 'error') setBootKey((k) => k + 1);
    };
    window.addEventListener('online', onOnline);
    return () => window.removeEventListener('online', onOnline);
  }, []);

  // Persist explicit language choices to the profile (best effort).
  useEffect(() => {
    const onLanguage = (lng: string) => {
      const s = stateRef.current;
      const locale = normalizeLocale(lng);
      if (s.status !== 'authenticated' || !s.session || !locale) return;
      if (normalizeLocale(readString(STORAGE_KEYS.locale)) !== locale) return; // not an explicit choice
      if (normalizeLocale(s.session.user.locale) === locale) return;
      api
        .patch<unknown>('/auth/me', { locale })
        .then((body) => {
          const updated = normalizeSession(body);
          const current = stateRef.current.session;
          if (!current) return;
          applySession(updated && updated.memberships.length ? updated : { ...current, user: { ...current.user, locale } });
        })
        .catch(() => {
          /* profile locale is a convenience; the UI language already changed */
        });
    };
    i18n.on('languageChanged', onLanguage);
    return () => i18n.off('languageChanged', onLanguage);
  }, [applySession]);

  const finishAuth = useCallback(
    async (body: unknown): Promise<Session> => {
      const tokens = tokensFromResponse(body);
      if (!tokens) throw badResponseError(200);
      if (stateRef.current.session) queryClient.clear();
      setTokens(tokens);
      const fromBody = normalizeSession(body);
      const session = fromBody ?? (await loadMe());
      applySession(session);
      if (fromBody) {
        // Login/register responses carry organization briefs only; `/auth/me` adds the full current
        // organization (timezone, settings), so refresh it in the background.
        const userId = session.user.id;
        loadMe()
          .then((full) => {
            const s = stateRef.current;
            if (s.status === 'authenticated' && s.session?.user.id === userId && full.user.id === userId) applySession(full);
          })
          .catch(() => {
            /* keep the brief; the next boot refreshes it */
          });
      }
      return session;
    },
    [applySession, loadMe, queryClient],
  );

  const login = useCallback(
    async (email: string, password: string) => {
      const body = await api.post<unknown>('/auth/login', { email: email.trim(), password }, { auth: false });
      return finishAuth(body);
    },
    [finishAuth],
  );

  const register = useCallback(
    async (payload: RegisterPayload) => {
      const body = await api.post<unknown>(
        '/auth/register',
        { ...payload, email: payload.email.trim(), full_name: payload.full_name.trim(), org_name: payload.org_name.trim() },
        { auth: false },
      );
      return finishAuth(body);
    },
    [finishAuth],
  );

  const logout = useCallback(async () => {
    const tokens = getTokens();
    explicitLogout.current = true;
    if (tokens) {
      // Revoke the refresh token server-side; never block the UI on it.
      try {
        void fetch(`${API_BASE}/auth/logout`, {
          method: 'POST',
          keepalive: true,
          credentials: 'same-origin',
          headers: {
            'Content-Type': 'application/json',
            Accept: 'application/json',
            'Accept-Language': getLocale(),
            Authorization: `Bearer ${tokens.accessToken}`,
          },
          body: JSON.stringify({ refresh_token: tokens.refreshToken }),
        }).catch(() => undefined);
      } catch {
        /* ignore */
      }
      clearTokens('user'); // → subscriber → toLoggedOut('user'); other tabs log out with reason 'user'
    }
    if (stateRef.current.status !== 'unauthenticated') toLoggedOut('user');
    explicitLogout.current = false;
  }, [toLoggedOut]);

  const switchOrg = useCallback(
    async (orgId: string) => {
      const s = stateRef.current;
      if (!s.session || s.orgId === orgId) return;
      const membership = s.session.memberships.find((m) => m.orgId === orgId);
      if (!membership) return;
      await queryClient.cancelQueries();
      queryClient.clear();
      setOrgId(orgId);
      setDefaultTimeZone(membership.org.timezone);
      const next = { ...s, orgId };
      stateRef.current = next;
      setState(next);
      // Membership entries only carry an org brief; `/auth/me` returns the full current org (timezone…).
      loadMe()
        .then((session) => {
          if (stateRef.current.orgId === orgId) applySession(session);
        })
        .catch(() => {
          /* keep the brief; the next boot refreshes it */
        });
    },
    [queryClient, loadMe, applySession],
  );

  const refreshUser = useCallback(async () => {
    if (!getTokens()) return null;
    try {
      const session = await loadMe();
      applySession(session);
      return session;
    } catch (err) {
      if (isApiError(err) && err.status === 401) return null;
      throw err;
    }
  }, [applySession, loadMe]);

  const updateProfile = useCallback(
    async (patch: Record<string, unknown>) => {
      const body = await api.patch<unknown>('/auth/me', patch);
      const updated = normalizeSession(body);
      if (updated && updated.memberships.length) {
        applySession(updated);
        return updated;
      }
      const current = stateRef.current.session;
      if (updated && current) {
        const merged = { ...current, user: updated.user };
        applySession(merged);
        return merged;
      }
      return refreshUser();
    },
    [applySession, refreshUser],
  );

  const changePassword = useCallback(
    async (currentPassword: string, newPassword: string) => {
      await updateProfile({ current_password: currentPassword, new_password: newPassword });
    },
    [updateProfile],
  );

  const retry = useCallback(() => setBootKey((k) => k + 1), []);

  const value = useMemo<AuthContextValue>(() => {
    const memberships = state.session?.memberships ?? [];
    const membership = memberships.find((m) => m.orgId === state.orgId) ?? null;
    const role: Role | null = membership?.role ?? null;
    return {
      status: state.status,
      user: state.session?.user ?? null,
      memberships,
      membership,
      org: membership?.org ?? null,
      orgId: state.orgId,
      role,
      logoutReason: state.logoutReason,
      bootError: state.bootError,
      login,
      register,
      logout,
      switchOrg,
      refreshUser,
      updateProfile,
      changePassword,
      retry,
      can: (permission: Permission | null | undefined) => canRole(role, permission),
    };
  }, [state, login, register, logout, switchOrg, refreshUser, updateProfile, changePassword, retry]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}
