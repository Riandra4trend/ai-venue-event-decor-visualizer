import { type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { Check } from 'lucide-react';

/** Two-column auth page: brand story on large screens, the form card everywhere. */
export function AuthShell({ title, subtitle, children, footer }: { title: string; subtitle: string; children: ReactNode; footer?: ReactNode }) {
  const { t } = useTranslation('auth');
  const points = [t('brand.point1'), t('brand.point2'), t('brand.point3')];
  return (
    <div className="mx-auto grid w-full max-w-6xl flex-1 items-center gap-10 px-4 py-6 sm:px-6 lg:grid-cols-[1.05fr_1fr] lg:py-12">
      <section
        aria-hidden="true"
        className="relative hidden overflow-hidden rounded-2xl bg-accent-900 p-10 text-white shadow-xl lg:block"
      >
        <div className="pointer-events-none absolute -right-24 -top-24 size-72 rounded-full border-[28px] border-gold-500/25" />
        <div className="pointer-events-none absolute -bottom-32 -left-16 size-80 rounded-full bg-accent-700/40 blur-2xl" />
        <div className="relative">
          <p className="font-display text-sm font-semibold uppercase tracking-[0.2em] text-gold-300">{t('common:appName')}</p>
          <h2 className="mt-4 font-display text-4xl font-semibold leading-tight">{t('brand.headline')}</h2>
          <ul className="mt-8 flex flex-col gap-4">
            {points.map((p) => (
              <li key={p} className="flex items-start gap-3 text-base text-accent-50">
                <span className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-full bg-gold-500/90 text-accent-950">
                  <Check className="size-4" />
                </span>
                {p}
              </li>
            ))}
          </ul>
        </div>
      </section>

      <section className="mx-auto w-full max-w-md">
        <div className="rounded-2xl border border-border bg-surface p-6 shadow-md sm:p-8">
          <h1 className="font-display text-2xl font-semibold text-fg">{title}</h1>
          <p className="mt-1.5 text-sm text-fg-muted">{subtitle}</p>
          <div className="mt-6">{children}</div>
        </div>
        {footer && <div className="mt-5 text-center text-sm text-fg-muted">{footer}</div>}
      </section>
    </div>
  );
}
