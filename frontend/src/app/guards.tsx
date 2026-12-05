/**
 * Route guards.
 * - RequireAuth: waits for the session, shows a retryable error when it cannot be loaded, and redirects
 *   anonymous users to /login?next=<current path> (no `next` after an explicit logout).
 * - RequirePermission: renders Forbidden when the current role lacks the permission.
 */
import { type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Navigate, useLocation } from 'react-router';
import { RefreshCw, WifiOff } from 'lucide-react';
import { Button } from '@/components/ui/Button';
import { ErrorReference } from '@/components/ui/ErrorReference';
import { LoadingBlock } from '@/components/ui/Spinner';
import { getErrorMessage, serverErrorReference } from '@/api/errors';
import { useAuth } from '@/lib/auth/hooks';
import type { Permission } from '@/lib/permissions';
import { Forbidden } from './pages/Forbidden';
import { StatusPage } from './pages/StatusPage';

/** Only same-app relative paths are accepted as post-login redirects (prevents open redirects). */
export function safeNextPath(next: string | null | undefined): string | null {
  if (!next) return null;
  if (!next.startsWith('/') || next.startsWith('//') || next.startsWith('/\\')) return null;
  if (/^\/(login|register)(\/|\?|#|$)/.test(next)) return null;
  return next;
}

export function FullPageLoader({ label }: { label?: string }) {
  const { t } = useTranslation('common');
  return (
    <div className="flex min-h-dvh items-center justify-center">
      <LoadingBlock label={label ?? t('pages.loadingApp')} />
    </div>
  );
}

export function RequireAuth({ children }: { children: ReactNode }) {
  const { t } = useTranslation('common');
  const auth = useAuth();
  const location = useLocation();

  if (auth.status === 'loading') return <FullPageLoader />;
  if (auth.status === 'error') {
    const reference = serverErrorReference(auth.bootError);
    return (
      <StatusPage
        className="min-h-dvh"
        tone="danger"
        icon={<WifiOff />}
        title={t('pages.error.title')}
        message={
          <>
            {getErrorMessage(auth.bootError)}
            {reference && <ErrorReference reference={reference} />}
          </>
        }
        actions={
          <Button onClick={auth.retry} leftIcon={<RefreshCw className="size-4" aria-hidden="true" />}>
            {t('actions.retry')}
          </Button>
        }
      />
    );
  }
  if (auth.status === 'unauthenticated') {
    const here = `${location.pathname}${location.search}${location.hash}`;
    const params = new URLSearchParams();
    if (auth.logoutReason !== 'user' && safeNextPath(here) && here !== '/') params.set('next', here);
    if (auth.logoutReason === 'expired') params.set('reason', 'expired');
    const qs = params.toString();
    return <Navigate to={qs ? `/login?${qs}` : '/login'} replace />;
  }
  return <>{children}</>;
}

export function RequirePermission({ permission, children }: { permission?: Permission; children: ReactNode }) {
  const { can } = useAuth();
  if (permission && !can(permission)) return <Forbidden />;
  return <>{children}</>;
}
