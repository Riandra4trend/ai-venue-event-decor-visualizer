/**
 * Route `errorElement`: renders errors thrown while rendering/loading a route.
 * - 404 responses / ApiError 404 → NotFound; ApiError 403 → Forbidden.
 * - Failed lazy chunk loads (new deployment while the tab was open) → reload once automatically, then
 *   offer a reload button.
 * - Anything else → error panel with "Try again" (re-navigates to the same URL, resetting the boundary).
 */
import { useEffect } from 'react';
import { useTranslation } from 'react-i18next';
import { isRouteErrorResponse, useLocation, useNavigate, useRouteError } from 'react-router';
import { CircleAlert, House, RefreshCw } from 'lucide-react';
import { isApiError } from '@/api/errors';
import { Button, ButtonLink } from '@/components/ui/Button';
import { LOG_EVENT, logger } from '@/lib/logger';
import { redactPath } from '@/lib/redact';
import { readString, STORAGE_KEYS, writeString } from '@/lib/storage';
import { Forbidden } from './pages/Forbidden';
import { homePathFor } from './paths';
import { NotFound } from './pages/NotFound';
import { StatusPage } from './pages/StatusPage';

export function isChunkLoadError(error: unknown): boolean {
  const message = error instanceof Error ? `${error.name} ${error.message}` : String(error ?? '');
  return /Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module|ChunkLoadError|Unable to preload CSS/i.test(
    message,
  );
}

const RELOAD_GUARD_MS = 30_000;

export function RouteErrorBoundary() {
  const { t } = useTranslation('common');
  const error = useRouteError();
  const navigate = useNavigate();
  const location = useLocation();
  const chunk = isChunkLoadError(error);

  useEffect(() => {
    if (!chunk) {
      logger.error(LOG_EVENT.ROUTE_RENDER_FAILED, { err: error, path: redactPath(location.pathname) });
      return;
    }
    // Reload once to fetch the new build; avoid reload loops if the asset is really gone.
    const last = Number(readString(STORAGE_KEYS.chunkReload, 'session') ?? 0);
    if (!last || Date.now() - last > RELOAD_GUARD_MS) {
      writeString(STORAGE_KEYS.chunkReload, String(Date.now()), 'session');
      window.location.reload();
    } else {
      logger.warn(LOG_EVENT.ROUTE_CHUNK_LOAD_FAILED, { err: error, path: redactPath(location.pathname) });
    }
  }, [chunk, error]);

  if (isRouteErrorResponse(error) && error.status === 404) return <NotFound />;
  if (isApiError(error) && error.isNotFound) return <NotFound />;
  if (isApiError(error) && error.isForbidden) return <Forbidden />;

  if (chunk) {
    return (
      <StatusPage
        icon={<RefreshCw />}
        title={t('pages.error.title')}
        message={t('errors.chunkLoad')}
        actions={
          <Button onClick={() => window.location.reload()} leftIcon={<RefreshCw className="size-4" aria-hidden="true" />}>
            {t('actions.reload')}
          </Button>
        }
      />
    );
  }

  const details = error instanceof Error ? `${error.name}: ${error.message}` : isRouteErrorResponse(error) ? `${error.status} ${error.statusText}` : null;
  return (
    <StatusPage
      tone="danger"
      icon={<CircleAlert />}
      title={t('pages.error.title')}
      message={
        <>
          {t('pages.error.message')}
          {import.meta.env.DEV && details && (
            <details className="mt-4 text-left text-xs">
              <summary className="cursor-pointer text-fg-subtle">{t('pages.error.details')}</summary>
              <pre className="mt-2 max-w-full overflow-auto whitespace-pre-wrap rounded-md bg-surface-muted p-3 text-fg-muted">{details}</pre>
            </details>
          )}
        </>
      }
      actions={
        <>
          <Button
            variant="secondary"
            leftIcon={<RefreshCw className="size-4" aria-hidden="true" />}
            onClick={() => navigate(`${location.pathname}${location.search}${location.hash}`, { replace: true })}
          >
            {t('actions.retry')}
          </Button>
          <ButtonLink to={homePathFor(location.pathname)} leftIcon={<House className="size-4" aria-hidden="true" />}>
            {t('actions.goHome')}
          </ButtonLink>
        </>
      }
    />
  );
}
