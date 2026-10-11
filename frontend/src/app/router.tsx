/**
 * Builds the route tree from the feature registry:
 *
 *   root (error boundary, scroll restoration, route announcer)
 *   ├── RequireAuth + AppLayout   → every `layout: 'app'` route (+ Welcome at '/' if no feature owns it)
 *   ├── PublicLayout              → every `layout: 'public'` route
 *   ├── BareLayout                → every `layout: 'bare'` route (RequireAuth unless the path starts with /s/)
 *   └── *                         → NotFound (inside AppLayout when signed in, else PublicLayout)
 *
 * Each page is wrapped in RequirePermission (→ Forbidden), Suspense (lazy pages) and its own error
 * boundary so a failing page keeps the shell usable.
 */
import { Suspense, useEffect, useRef, useState, type ReactNode } from 'react';
import { createBrowserRouter, Outlet, ScrollRestoration, useLocation, type RouteObject } from 'react-router';
import { LoadingBlock } from '@/components/ui/Spinner';
import { useAuth } from '@/lib/auth/hooks';
import { featureRoutes } from './featureRegistry';
import { FullPageLoader, RequireAuth, RequirePermission } from './guards';
import { AppLayout } from './layouts/AppLayout';
import { BareLayout } from './layouts/BareLayout';
import { PublicLayout } from './layouts/PublicLayout';
import { NotFound } from './pages/NotFound';
import { Welcome } from './pages/Welcome';
import { RouteErrorBoundary } from './RouteErrorBoundary';
import type { RegisteredRoute } from './types';

/** Announces the new page title to screen readers after client-side navigation. */
function RouteAnnouncer() {
  const location = useLocation();
  const [message, setMessage] = useState('');
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    // Wait for the page to set its document title.
    const timer = setTimeout(() => setMessage(document.title), 150);
    return () => clearTimeout(timer);
  }, [location.pathname]);
  return (
    <div className="sr-only" aria-live="polite" aria-atomic="true">
      {message}
    </div>
  );
}

function Root() {
  return (
    <>
      <ScrollRestoration />
      <RouteAnnouncer />
      <Outlet />
    </>
  );
}

function PageFallback({ bare }: { bare?: boolean }) {
  return <LoadingBlock className={bare ? 'h-full text-fg-inverse' : 'min-h-[50dvh]'} />;
}

function RoutePage({ route }: { route: RegisteredRoute }) {
  const Component = route.Component;
  return (
    <RequirePermission permission={route.permission}>
      <Suspense fallback={<PageFallback bare={route.layout === 'bare'} />}>
        <Component />
      </Suspense>
    </RequirePermission>
  );
}

function CatchAll() {
  const { status } = useAuth();
  // Wait for the session so signed-in users never see the public 404 flash before the app shell.
  if (status === 'loading') return <FullPageLoader />;
  if (status === 'authenticated') {
    return (
      <AppLayout>
        <NotFound />
      </AppLayout>
    );
  }
  return (
    <PublicLayout>
      <NotFound />
    </PublicLayout>
  );
}

function withAuth(node: ReactNode): ReactNode {
  return <RequireAuth>{node}</RequireAuth>;
}

export function buildRouteObjects(routes: readonly RegisteredRoute[]): RouteObject[] {
  const toChild = (r: RegisteredRoute, element: ReactNode): RouteObject => ({
    path: r.path,
    element,
    errorElement: <RouteErrorBoundary />,
  });

  const appChildren: RouteObject[] = routes.filter((r) => r.layout === 'app').map((r) => toChild(r, <RoutePage route={r} />));
  if (!routes.some((r) => r.path === '/')) {
    appChildren.unshift({ path: '/', element: <Welcome />, errorElement: <RouteErrorBoundary /> });
  }
  const publicChildren = routes.filter((r) => r.layout === 'public').map((r) => toChild(r, <RoutePage route={r} />));
  const bareChildren = routes
    .filter((r) => r.layout === 'bare')
    .map((r) => toChild(r, r.path.startsWith('/s/') ? <RoutePage route={r} /> : withAuth(<RoutePage route={r} />)));

  return [
    {
      element: <Root />,
      errorElement: <RouteErrorBoundary />,
      children: [
        { element: withAuth(<AppLayout />), errorElement: <RouteErrorBoundary />, children: appChildren },
        { element: <PublicLayout />, errorElement: <RouteErrorBoundary />, children: publicChildren },
        { element: <BareLayout />, errorElement: <RouteErrorBoundary />, children: bareChildren },
        { path: '*', element: <CatchAll /> },
      ],
    },
  ];
}

export function createAppRouter() {
  return createBrowserRouter(buildRouteObjects(featureRoutes));
}
