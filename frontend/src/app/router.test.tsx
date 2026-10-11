import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen } from '@testing-library/react';
import { I18nextProvider } from 'react-i18next';
import { createMemoryRouter, RouterProvider, useLocation } from 'react-router';
import { describe, expect, it } from 'vitest';
import i18n from '@/i18n';
import { AuthContext, type AuthContextValue } from '@/lib/auth/context';
import { createTestQueryClient, mockAuth, type MockAuthOptions } from '@/test/utils';
import { safeNextPath } from './guards';
import { homePathFor, shareRootPath } from './paths';
import { buildRouteObjects } from './router';
import type { RegisteredRoute } from './types';

function Probe({ name }: { name: string }) {
  const location = useLocation();
  return (
    <p data-testid="page">
      {name} {location.pathname}
      {location.search}
    </p>
  );
}

const page = (name: string) => () => <Probe name={name} />;

const ROUTES: RegisteredRoute[] = [
  { path: '/login', Component: page('login'), layout: 'public', feature: 'auth' },
  { path: '/venues', Component: page('venues'), layout: 'app', permission: 'venue.read', feature: 'venues' },
  { path: '/venues/new', Component: page('venue-new'), layout: 'app', permission: 'venue.write', feature: 'venues' },
  { path: '/s/:token', Component: page('share'), layout: 'public', feature: 'share' },
  { path: '/s/:token/ar/:sceneId', Component: page('share-ar'), layout: 'bare', feature: 'ar' },
  { path: '/ar/item/:itemId', Component: page('item-ar'), layout: 'bare', feature: 'ar' },
];

function renderAt(url: string, auth: MockAuthOptions | AuthContextValue = {}) {
  const value = 'can' in auth ? (auth as AuthContextValue) : mockAuth(auth as MockAuthOptions);
  const router = createMemoryRouter(buildRouteObjects(ROUTES), { initialEntries: [url] });
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <I18nextProvider i18n={i18n}>
        <AuthContext.Provider value={value}>
          <RouterProvider router={router} />
        </AuthContext.Provider>
      </I18nextProvider>
    </QueryClientProvider>,
  );
  return router;
}

describe('safeNextPath', () => {
  it.each([
    ['/venues?q=1#x', '/venues?q=1#x'],
    ['/events/e1/options/s1/studio?photo=p1', '/events/e1/options/s1/studio?photo=p1'],
    ['//evil.example', null],
    ['/\\evil.example', null],
    ['https://evil.example', null],
    ['venues', null],
    ['/login?next=/x', null],
    ['/register', null],
    ['/login-help', '/login-help'],
    ['', null],
    [null, null],
  ])('%s → %s', (input, expected) => {
    expect(safeNextPath(input)).toBe(expected);
  });
});

describe('route tree', () => {
  it('redirects anonymous visitors of app routes to /login with the return path', async () => {
    const router = renderAt('/venues?q=melati', { user: null });
    expect(await screen.findByTestId('page')).toHaveTextContent('login /login');
    expect(router.state.location.search).toBe(`?next=${encodeURIComponent('/venues?q=melati')}`);
  });

  it('marks expired sessions in the redirect', async () => {
    const router = renderAt('/venues', { user: null, logoutReason: 'expired' });
    await screen.findByTestId('page');
    expect(new URLSearchParams(router.state.location.search).get('reason')).toBe('expired');
  });

  it('does not carry a return path after an explicit logout', async () => {
    const router = renderAt('/venues', { user: null, logoutReason: 'user' });
    await screen.findByTestId('page');
    expect(router.state.location.search).toBe('');
  });

  it('renders app routes inside the shell for permitted roles', async () => {
    renderAt('/venues', { role: 'crew' });
    expect(await screen.findByTestId('page')).toHaveTextContent('venues /venues');
    expect(screen.getByRole('navigation', { name: 'Navigasi utama' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Langsung ke konten' })).toHaveAttribute('href', '#main');
  });

  it('shows Forbidden when the role lacks the route permission', async () => {
    renderAt('/venues/new', { role: 'crew' });
    expect(await screen.findByRole('heading', { name: 'Akses ditolak' })).toBeInTheDocument();
    expect(screen.queryByTestId('page')).toBeNull();
  });

  it('serves public and /s/ bare routes without login, other bare routes with login', async () => {
    renderAt('/s/abc', { user: null });
    expect(await screen.findByTestId('page')).toHaveTextContent('share /s/abc');
  });

  it('serves bare share AR pages without login', async () => {
    renderAt('/s/abc/ar/scene-1', { user: null });
    expect(await screen.findByTestId('page')).toHaveTextContent('share-ar /s/abc/ar/scene-1');
  });

  it('protects bare pages outside /s/', async () => {
    renderAt('/ar/item/i1', { user: null });
    expect(await screen.findByTestId('page')).toHaveTextContent('login /login');
  });

  it('shows the fallback home at / when no feature registers it', async () => {
    renderAt('/', {});
    expect(await screen.findByRole('heading', { name: /Selamat datang, Rina/ })).toBeInTheDocument();
  });

  it('renders 404 in the shell for signed-in users and publicly otherwise', async () => {
    renderAt('/nope', {});
    expect(await screen.findByRole('heading', { name: 'Halaman tidak ditemukan' })).toBeInTheDocument();
    expect(screen.getByRole('navigation', { name: 'Navigasi utama' })).toBeInTheDocument();
  });

  it('renders 404 without the shell for visitors', async () => {
    renderAt('/nope', { user: null });
    expect(await screen.findByRole('heading', { name: 'Halaman tidak ditemukan' })).toBeInTheDocument();
    expect(screen.queryByRole('navigation', { name: 'Navigasi utama' })).toBeNull();
  });

  it('keeps share visitors on the share page when they tap the logo', async () => {
    renderAt('/s/tok-1', { user: null });
    await screen.findByTestId('page');
    expect(screen.getByRole('link', { name: 'Decor Visualizer' })).toHaveAttribute('href', '/s/tok-1');
    expect(shareRootPath('/s/tok-1/ar/s1')).toBe('/s/tok-1');
    expect(shareRootPath('/login')).toBeNull();
    expect(homePathFor('/s/tok-1/unknown')).toBe('/s/tok-1');
    expect(homePathFor('/venues')).toBe('/');
  });

  it('sends share visitors on a broken share URL back to the share page, not to the vendor login', async () => {
    renderAt('/s/tok-1/nope/deeper', { user: null });
    expect(await screen.findByRole('heading', { name: 'Halaman tidak ditemukan' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Ke beranda' })).toHaveAttribute('href', '/s/tok-1');
  });

  it('shows the organization fallback when the user belongs to none', async () => {
    renderAt('/venues', { role: null });
    expect(await screen.findByRole('heading', { name: 'Belum ada organisasi' })).toBeInTheDocument();
  });
});
