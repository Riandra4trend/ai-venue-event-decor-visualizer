/**
 * Authenticated application shell: sidebar navigation (from feature nav metadata, filtered by the current
 * role), top bar with organization switcher, language switcher and user menu, and a drawer for phones.
 * Renders `children` when given (e.g. the catch-all 404), otherwise the matched route via <Outlet/>.
 */
import { useEffect, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router';
import { Building2, ChevronDown, LogOut, Menu as MenuIcon, UserRound } from 'lucide-react';
import { Avatar } from '@/components/ui/Avatar';
import { Badge } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { Drawer } from '@/components/ui/Drawer';
import { IconButton } from '@/components/ui/IconButton';
import { LanguageSwitcher } from '@/components/ui/LanguageSwitcher';
import { Menu, type MenuEntry } from '@/components/ui/Menu';
import { toast } from '@/components/ui/Toast';
import { useAuth } from '@/lib/auth/hooks';
import { MustChangePasswordDialog } from '@/lib/auth/MustChangePasswordDialog';
import { cn } from '@/lib/cn';
import { enumLabel } from '@/lib/enums';
import { Brand } from '../components/Brand';
import { hasRoute } from '../featureRegistry';
import { useNavItems } from '../nav';
import { OfflineBanner } from '../OfflineBanner';
import { StatusPage } from '../pages/StatusPage';
import type { NavItem } from '../types';

function SidebarNav({ items, onNavigate }: { items: NavItem[]; onNavigate?: () => void }) {
  const { t } = useTranslation('common');
  return (
    <nav aria-label={t('nav.main')} className="flex flex-col gap-0.5">
      {items.map((item) => {
        const Icon = item.icon;
        return (
          <NavLink
            key={item.path}
            to={item.path}
            end={item.path === '/'}
            onClick={onNavigate}
            className={({ isActive }) =>
              cn(
                'group flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors',
                isActive ? 'bg-accent-50 text-accent-900' : 'text-fg-muted hover:bg-surface-muted hover:text-fg',
              )
            }
          >
            {({ isActive }) => (
              <>
                <Icon className={cn('size-5 shrink-0', isActive ? 'text-accent-800' : 'text-fg-subtle group-hover:text-fg-muted')} aria-hidden="true" />
                <span className="truncate">{t(item.labelKey, { ns: item.ns })}</span>
              </>
            )}
          </NavLink>
        );
      })}
    </nav>
  );
}

function OrgSwitcher({ className, align = 'end' }: { className?: string; align?: 'start' | 'end' }) {
  const { t } = useTranslation('common');
  const { memberships, org, orgId, switchOrg } = useAuth();
  const navigate = useNavigate();
  if (!org) return null;
  if (memberships.length < 2) {
    return (
      <span className={cn('inline-flex min-w-0 items-center gap-2 text-sm text-fg-muted', className)}>
        <Building2 className="size-4 shrink-0" aria-hidden="true" />
        <span className="max-w-48 truncate">{org.name}</span>
      </span>
    );
  }
  const items: MenuEntry[] = [
    { type: 'label', label: t('shell.orgSwitcher') },
    ...memberships.map(
      (m): MenuEntry => ({
        label: m.org.name,
        description: enumLabel('Role', m.role),
        checked: m.orgId === orgId,
        onSelect: () => {
          if (m.orgId === orgId) return;
          void switchOrg(m.orgId).then(() => {
            navigate('/');
            toast.success(t('shell.switchedOrg', { name: m.org.name }));
          });
        },
      }),
    ),
  ];
  return (
    <Menu
      label={t('shell.orgSwitcher')}
      align={align}
      className={className}
      items={items}
      trigger={(props) => (
        <button
          {...props}
          className="inline-flex h-9 max-w-56 items-center gap-2 rounded-md border border-border px-2.5 text-sm font-medium text-fg hover:bg-surface-muted"
        >
          <Building2 className="size-4 shrink-0 text-fg-subtle" aria-hidden="true" />
          <span className="truncate">{org.name}</span>
          <ChevronDown className="size-4 shrink-0 text-fg-subtle" aria-hidden="true" />
        </button>
      )}
    />
  );
}

function UserMenu() {
  const { t } = useTranslation('common');
  const { user, role, logout } = useAuth();
  const navigate = useNavigate();
  if (!user) return null;
  const items: MenuEntry[] = [];
  if (hasRoute('/profile')) items.push({ label: t('shell.profile'), icon: <UserRound />, to: '/profile' });
  if (items.length) items.push({ type: 'separator' });
  items.push({
    label: t('actions.logout'),
    icon: <LogOut />,
    danger: true,
    onSelect: () => {
      void logout().then(() => navigate('/login', { replace: true }));
    },
  });
  return (
    <Menu
      label={t('shell.userMenu')}
      align="end"
      items={items}
      header={
        <div className="min-w-0">
          <p className="text-xs text-fg-subtle">{t('shell.signedInAs')}</p>
          <p className="truncate text-sm font-semibold text-fg">{user.full_name}</p>
          <p className="truncate text-xs text-fg-muted">{user.email}</p>
          {role && (
            <Badge tone="gold" className="mt-1.5">
              {enumLabel('Role', role)}
            </Badge>
          )}
        </div>
      }
      trigger={(props, { open }) => (
        <button
          {...props}
          aria-label={t('shell.userMenu')}
          className={cn('inline-flex items-center gap-2 rounded-full p-0.5 pr-0.5 hover:bg-surface-muted sm:pr-2', open && 'bg-surface-muted')}
        >
          <Avatar name={user.full_name} size="sm" />
          <span className="hidden max-w-36 truncate text-sm font-medium text-fg sm:block">{user.full_name}</span>
        </button>
      )}
    />
  );
}

function NoOrganization() {
  const { t } = useTranslation('common');
  const { logout } = useAuth();
  const navigate = useNavigate();
  return (
    <StatusPage
      icon={<Building2 />}
      title={t('pages.noOrg.title')}
      message={t('pages.noOrg.message')}
      actions={
        <Button variant="secondary" leftIcon={<LogOut className="size-4" aria-hidden="true" />} onClick={() => void logout().then(() => navigate('/login', { replace: true }))}>
          {t('actions.logout')}
        </Button>
      }
    />
  );
}

export function AppLayout({ children }: { children?: ReactNode }) {
  const { t } = useTranslation('common');
  const { memberships, org, role } = useAuth();
  const items = useNavItems();
  const location = useLocation();
  const [drawerOpen, setDrawerOpen] = useState(false);

  useEffect(() => {
    setDrawerOpen(false);
  }, [location.pathname]);

  const hasOrg = memberships.length > 0;

  return (
    <div className="min-h-dvh lg:pl-(--spacing-sidebar)">
      <a
        href="#main"
        className="sr-only z-[70] rounded-md bg-surface px-4 py-2 text-sm font-semibold text-accent-800 shadow-lg focus:not-sr-only focus:fixed focus:left-3 focus:top-3"
      >
        {t('shell.skipToContent')}
      </a>

      {hasOrg && (
        <aside className="fixed inset-y-0 left-0 z-30 hidden w-(--spacing-sidebar) flex-col border-r border-border bg-surface lg:flex">
          <div className="flex h-(--spacing-topbar) items-center border-b border-border px-5">
            <Brand />
          </div>
          <div className="scrollbar-thin flex-1 overflow-y-auto px-3 py-4">
            <SidebarNav items={items} />
          </div>
          {org && (
            <div className="border-t border-border px-5 py-3">
              <p className="truncate text-sm font-semibold text-fg">{org.name}</p>
              {role && <p className="text-xs text-fg-subtle">{enumLabel('Role', role)}</p>}
            </div>
          )}
        </aside>
      )}

      <div className="flex min-h-dvh flex-col">
        <OfflineBanner />
        <header className="sticky top-0 z-20 flex h-(--spacing-topbar) items-center gap-2 border-b border-border bg-surface/90 px-3 backdrop-blur-md supports-[backdrop-filter]:bg-surface/80 sm:gap-3 sm:px-6">
          {hasOrg && (
            <IconButton
              className="lg:hidden"
              label={t('actions.openMenu')}
              icon={<MenuIcon />}
              aria-expanded={drawerOpen}
              onClick={() => setDrawerOpen(true)}
            />
          )}
          <Brand compact className={cn(hasOrg && 'lg:hidden')} />
          <div className="flex-1" />
          {/* Phones switch organizations from the navigation drawer (keeps the top bar from overflowing). */}
          {hasOrg && (
            <div className="hidden min-w-0 md:block">
              <OrgSwitcher />
            </div>
          )}
          <LanguageSwitcher />
          <UserMenu />
        </header>
        <main id="main" tabIndex={-1} className="flex-1 px-4 py-6 outline-none sm:px-6 lg:px-8">
          <div className="mx-auto w-full max-w-[1600px]">{hasOrg ? (children ?? <Outlet />) : <NoOrganization />}</div>
        </main>
      </div>

      {hasOrg && (
        <Drawer open={drawerOpen} onClose={() => setDrawerOpen(false)} side="left" title={t('nav.mobileTitle')} bodyClassName="px-3">
          <SidebarNav items={items} onNavigate={() => setDrawerOpen(false)} />
          {org && (
            <div className="mt-6 flex flex-col gap-1 border-t border-border px-3 pt-4">
              <p className="text-xs font-semibold uppercase tracking-wide text-fg-subtle">{t('shell.organization')}</p>
              <OrgSwitcher align="start" className="max-w-full" />
              {role && <p className="text-xs text-fg-subtle">{enumLabel('Role', role)}</p>}
            </div>
          )}
        </Drawer>
      )}

      <MustChangePasswordDialog />
    </div>
  );
}

export default AppLayout;
