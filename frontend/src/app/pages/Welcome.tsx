/**
 * Fallback home page ('/') used only when no feature registers a '/' route: greets the user and links to
 * every section their role can open.
 */
import { useTranslation } from 'react-i18next';
import { Link } from 'react-router';
import { ChevronRight, Compass } from 'lucide-react';
import { Card } from '@/components/ui/Card';
import { EmptyState } from '@/components/ui/EmptyState';
import { PageHeader } from '@/components/ui/PageHeader';
import { useAuth } from '@/lib/auth/hooks';
import { enumLabel } from '@/lib/enums';
import { useDocumentTitle } from '@/lib/hooks';
import { useNavItems } from '../nav';

export function Welcome() {
  const { t } = useTranslation('common');
  const { user, org, role } = useAuth();
  const items = useNavItems().filter((item) => item.path !== '/');
  const firstName = (user?.full_name ?? '').trim().split(/\s+/)[0] || user?.email || '';
  useDocumentTitle(t('nav.home'));

  return (
    <div>
      <PageHeader
        title={t('pages.welcome.title', { name: firstName })}
        description={
          org ? (
            <>
              {t('pages.welcome.subtitle', { org: org.name })}
              {role && <span className="text-fg-subtle"> · {enumLabel('Role', role)}</span>}
            </>
          ) : undefined
        }
      />
      {items.length === 0 ? (
        <EmptyState icon={<Compass />} title={t('pages.welcome.empty')} />
      ) : (
        <>
          <p className="mb-4 text-sm text-fg-muted">{t('pages.welcome.intro')}</p>
          <ul className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            {items.map((item) => {
              const Icon = item.icon;
              return (
                <li key={item.path}>
                  <Card interactive className="h-full">
                    <Link to={item.path} className="flex h-full items-center gap-4 rounded-xl p-4">
                      <span className="flex size-11 shrink-0 items-center justify-center rounded-lg bg-accent-50 text-accent-800" aria-hidden="true">
                        <Icon className="size-5" />
                      </span>
                      <span className="min-w-0 flex-1 font-medium text-fg">{t(item.labelKey, { ns: item.ns })}</span>
                      <ChevronRight className="size-4 text-fg-subtle" aria-hidden="true" />
                    </Link>
                  </Card>
                </li>
              );
            })}
          </ul>
        </>
      )}
    </div>
  );
}

export default Welcome;
