/**
 * Test helpers for components and hooks (vitest + Testing Library, jsdom).
 *
 *   const { user } = renderWithProviders(<VenueListPage />, { route: '/venues', auth: { role: 'crew' } });
 *   const api = mockFetch([{ method: 'GET', path: '/api/v1/venues', body: { items: [], total: 0, limit: 50, offset: 0 } }]);
 *   expect(await screen.findByText(…)).toBeInTheDocument();
 *   expect(api.calls[0]!.headers.get('X-Org-Id')).toBe('org-1');
 *
 * - `renderWithProviders` mounts the same providers as the app (React Query, i18n, auth, confirm dialogs,
 *   toasts) around a memory router. Auth is a static mock (`mockAuth`) with no network; role defaults to owner.
 * - `mockFetch` replaces `fetch` with a router of canned JSON responses and records every call.
 * - The UI language is `id` by default (as in the app); call `await i18n.changeLanguage('en')` to switch.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { render, type RenderOptions, type RenderResult } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { type ReactElement } from 'react';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, RouterProvider, type RouteObject } from 'react-router';
import { vi } from 'vitest';
import { ConfirmProvider } from '@/components/ui/ConfirmDialog';
import { Toaster } from '@/components/ui/Toast';
import i18n from '@/i18n';
import { AuthContext, type AuthContextValue } from '@/lib/auth/context';
import type { AuthMembership, AuthOrg, AuthUser, Session } from '@/lib/auth/session';
import type { Role } from '@/lib/enums';
import { can } from '@/lib/permissions';

/** A QueryClient for tests: no retries, no refetch on focus, nothing garbage-collected mid-test. */
export function createTestQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: Number.POSITIVE_INFINITY, refetchOnWindowFocus: false },
      mutations: { retry: false },
    },
  });
}

export const TEST_USER: AuthUser = {
  id: 'user-1',
  email: 'rina@melati.test',
  full_name: 'Rina Kartika',
  locale: 'id',
  is_active: true,
  is_superadmin: false,
  must_change_password: false,
};

export const TEST_ORG: AuthOrg = {
  id: 'org-1',
  name: 'Melati Dekorasi',
  slug: 'melati-dekorasi',
  kind: 'decorator',
  default_locale: 'id',
  timezone: 'Asia/Jakarta',
  currency: 'IDR',
};

export interface MockAuthOptions extends Partial<Omit<AuthContextValue, 'role' | 'user' | 'can'>> {
  /** Role in the current organization (default `owner`); `null` = member of no organization. */
  role?: Role | null;
  /** `null` renders the app as signed out. */
  user?: AuthUser | null;
}

/** A complete, static `AuthContextValue` (actions are `vi.fn()`s that resolve). */
export function mockAuth(options: MockAuthOptions = {}): AuthContextValue {
  const { role: roleOption, user: userOption, ...rest } = options;
  const user = userOption === undefined ? TEST_USER : userOption;
  const role: Role | null = user ? (roleOption === undefined ? 'owner' : roleOption) : null;
  const membership: AuthMembership | null = user && role ? { id: 'membership-1', orgId: TEST_ORG.id, role, org: TEST_ORG } : null;
  const memberships = rest.memberships ?? (membership ? [membership] : []);
  const session: Session | null = user ? { user, memberships } : null;
  return {
    status: user ? 'authenticated' : 'unauthenticated',
    user,
    memberships,
    membership,
    org: membership?.org ?? null,
    orgId: membership?.orgId ?? null,
    role,
    logoutReason: null,
    bootError: null,
    login: vi.fn(async () => session ?? { user: TEST_USER, memberships: [] }),
    register: vi.fn(async () => session ?? { user: TEST_USER, memberships: [] }),
    logout: vi.fn(async () => undefined),
    switchOrg: vi.fn(async () => undefined),
    refreshUser: vi.fn(async () => session),
    updateProfile: vi.fn(async () => session),
    changePassword: vi.fn(async () => undefined),
    retry: vi.fn(),
    can: (permission) => can(role, permission),
    ...rest,
  };
}

function isAuthValue(value: unknown): value is AuthContextValue {
  return !!value && typeof value === 'object' && typeof (value as AuthContextValue).can === 'function';
}

export interface RenderWithProvidersOptions extends Omit<RenderOptions, 'wrapper' | 'queries'> {
  /** Initial URL (default `/`). */
  route?: string;
  /** Route pattern the element is mounted at, so `useParams` works (default `*`). */
  path?: string;
  /** Extra routes (e.g. navigation targets) next to the element's route. */
  routes?: RouteObject[];
  auth?: MockAuthOptions | AuthContextValue;
  queryClient?: QueryClient;
}

export interface RenderWithProvidersResult extends RenderResult {
  router: ReturnType<typeof createMemoryRouter>;
  queryClient: QueryClient;
  auth: AuthContextValue;
  user: ReturnType<typeof userEvent.setup>;
}

export function renderWithProviders(ui: ReactElement, options: RenderWithProvidersOptions = {}): RenderWithProvidersResult {
  const { route = '/', path = '*', routes = [], auth: authOption, queryClient: qc, ...renderOptions } = options;
  const queryClient = qc ?? createTestQueryClient();
  const auth = isAuthValue(authOption) ? authOption : mockAuth(authOption);
  const router = createMemoryRouter([{ path, element: ui }, ...routes], { initialEntries: [route] });
  const user = userEvent.setup();
  const result = render(
    <QueryClientProvider client={queryClient}>
      <I18nextProvider i18n={i18n}>
        <AuthContext.Provider value={auth}>
          <ConfirmProvider>
            <RouterProvider router={router} />
            <Toaster />
          </ConfirmProvider>
        </AuthContext.Provider>
      </I18nextProvider>
    </QueryClientProvider>,
    renderOptions,
  );
  return { ...result, router, queryClient, auth, user };
}

/* ------------------------------------------------------------------------------------------------ */
/* fetch mock                                                                                        */
/* ------------------------------------------------------------------------------------------------ */

export interface MockRequest {
  url: URL;
  method: string;
  headers: Headers;
  /** Raw body passed to fetch (string for JSON requests). */
  body: unknown;
  /** Parsed JSON body (null when absent / not JSON). */
  json: unknown;
}

export interface MockRoute {
  method?: string;
  /** Exact pathname (`/api/v1/venues`) or a RegExp tested against pathname + search. */
  path: string | RegExp;
  status?: number;
  body?: unknown;
  headers?: Record<string, string>;
  /** Full control: return a Response (or a promise of one). */
  handler?: (request: MockRequest) => Response | Promise<Response>;
  /** Serve this route only once (default: every matching call). */
  once?: boolean;
}

/** `Response` with a JSON body (`null`/`undefined` → empty body, e.g. for 204). */
export function jsonResponse(body: unknown, init: { status?: number; headers?: Record<string, string> } = {}): Response {
  const status = init.status ?? 200;
  const empty = body === undefined || body === null || status === 204;
  return new Response(empty ? null : JSON.stringify(body), {
    status,
    headers: { ...(empty ? {} : { 'content-type': 'application/json' }), ...init.headers },
  });
}

/**
 * Replaces global `fetch` with canned responses (first matching route wins; `once` routes are consumed).
 * Unmatched requests get a 404 error envelope. Restored automatically (`unstubGlobals` in vite.config).
 */
export function mockFetch(routes: MockRoute[]) {
  const pending = [...routes];
  const calls: MockRequest[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init: RequestInit = {}): Promise<Response> => {
    const raw = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url;
    const url = new URL(raw, 'http://localhost');
    const method = (init.method ?? 'GET').toUpperCase();
    if (init.signal?.aborted) throw new DOMException('The operation was aborted.', 'AbortError');
    let json: unknown = null;
    if (typeof init.body === 'string') {
      try {
        json = JSON.parse(init.body);
      } catch {
        json = null;
      }
    }
    const request: MockRequest = { url, method, headers: new Headers(init.headers), body: init.body, json };
    calls.push(request);
    const index = pending.findIndex(
      (r) =>
        (!r.method || r.method.toUpperCase() === method) &&
        (typeof r.path === 'string' ? url.pathname === r.path : r.path.test(url.pathname + url.search)),
    );
    const route = index >= 0 ? pending[index] : undefined;
    if (!route) {
      return jsonResponse({ error: { code: 'not_found', message: `No mock for ${method} ${url.pathname}`, details: null } }, { status: 404 });
    }
    if (route.once) pending.splice(index, 1);
    if (route.handler) return route.handler(request);
    return jsonResponse(route.body, { status: route.status, headers: route.headers });
  });
  vi.stubGlobal('fetch', fn);
  return { fetch: fn, calls };
}
