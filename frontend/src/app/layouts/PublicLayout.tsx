/**
 * Minimal branded shell for pages without login (login/register, client share links `/s/:token`).
 * Mobile-first: compact header with the language switcher, content, small footer. On share links the
 * logo leads back to the share page itself — never to the vendor login.
 */
import { type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Outlet, useLocation } from 'react-router';
import { LanguageSwitcher } from '@/components/ui/LanguageSwitcher';
import { Brand } from '../components/Brand';
import { OfflineBanner } from '../OfflineBanner';
import { homePathFor } from '../paths';

export function PublicLayout({ children }: { children?: ReactNode }) {
  const { t } = useTranslation('common');
  const { pathname } = useLocation();
  return (
    <div className="flex min-h-dvh flex-col bg-canvas">
      <a
        href="#main"
        className="sr-only z-[70] rounded-md bg-surface px-4 py-2 text-sm font-semibold text-accent-800 shadow-lg focus:not-sr-only focus:fixed focus:left-3 focus:top-3"
      >
        {t('shell.skipToContent')}
      </a>
      <OfflineBanner />
      <header className="pt-safe">
        <div className="mx-auto flex w-full max-w-6xl items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <Brand to={homePathFor(pathname)} />
          <LanguageSwitcher />
        </div>
      </header>
      <main id="main" tabIndex={-1} className="flex w-full flex-1 flex-col outline-none">
        {children ?? <Outlet />}
      </main>
      <footer className="pb-safe">
        <p className="mx-auto w-full max-w-6xl px-4 py-5 text-center text-xs text-fg-subtle sm:px-6">
          {t('appName')} · {t('tagline')}
        </p>
      </footer>
    </div>
  );
}

export default PublicLayout;
