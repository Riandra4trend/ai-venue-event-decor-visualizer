/**
 * Accessible tabs (WAI-ARIA tabs pattern, automatic activation).
 *
 *   <Tabs defaultValue="photos">
 *     <TabList label={t('sections')}>
 *       <Tab value="photos">{t('photos')}</Tab>
 *       <Tab value="markers">{t('markers')}</Tab>
 *     </TabList>
 *     <TabPanel value="photos">…</TabPanel>
 *     <TabPanel value="markers">…</TabPanel>
 *   </Tabs>
 */
import { createContext, useContext, useId, useState, type KeyboardEvent, type ReactNode } from 'react';
import { cn } from '@/lib/cn';

interface TabsContextValue {
  value: string;
  setValue: (v: string) => void;
  baseId: string;
  variant: 'underline' | 'pills';
}

const TabsContext = createContext<TabsContextValue | null>(null);

function useTabs(): TabsContextValue {
  const ctx = useContext(TabsContext);
  if (!ctx) throw new Error('Tab components must be used inside <Tabs>');
  return ctx;
}

function safe(v: string): string {
  return v.replace(/[^a-zA-Z0-9_-]/g, '_');
}

export interface TabsProps {
  value?: string;
  defaultValue?: string;
  onValueChange?: (value: string) => void;
  variant?: 'underline' | 'pills';
  className?: string;
  children: ReactNode;
}

export function Tabs({ value, defaultValue, onValueChange, variant = 'underline', className, children }: TabsProps) {
  const [inner, setInner] = useState(defaultValue ?? '');
  const current = value ?? inner;
  const baseId = `tabs${useId().replace(/[^a-zA-Z0-9_-]/g, '')}`;
  const setValue = (v: string) => {
    if (value === undefined) setInner(v);
    onValueChange?.(v);
  };
  return (
    <TabsContext.Provider value={{ value: current, setValue, baseId, variant }}>
      <div className={className}>{children}</div>
    </TabsContext.Provider>
  );
}

export function TabList({ label, className, children }: { label: string; className?: string; children: ReactNode }) {
  const { variant } = useTabs();
  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const tabs = Array.from(e.currentTarget.querySelectorAll<HTMLButtonElement>('[role="tab"]:not([disabled])'));
    const idx = tabs.indexOf(document.activeElement as HTMLButtonElement);
    if (idx < 0) return;
    let next = -1;
    if (e.key === 'ArrowRight') next = (idx + 1) % tabs.length;
    else if (e.key === 'ArrowLeft') next = (idx - 1 + tabs.length) % tabs.length;
    else if (e.key === 'Home') next = 0;
    else if (e.key === 'End') next = tabs.length - 1;
    if (next < 0) return;
    e.preventDefault();
    tabs[next]?.focus();
    tabs[next]?.click();
  };
  return (
    <div
      role="tablist"
      aria-label={label}
      onKeyDown={onKeyDown}
      className={cn(
        'scrollbar-thin flex max-w-full overflow-x-auto',
        variant === 'underline' ? 'gap-1 border-b border-border' : 'gap-1 rounded-lg bg-surface-muted p-1',
        className,
      )}
    >
      {children}
    </div>
  );
}

export function Tab({
  value,
  disabled,
  className,
  children,
  badge,
}: {
  value: string;
  disabled?: boolean;
  className?: string;
  children: ReactNode;
  /** Small count/status shown after the label. */
  badge?: ReactNode;
}) {
  const { value: current, setValue, baseId, variant } = useTabs();
  const selected = current === value;
  return (
    <button
      type="button"
      role="tab"
      id={`${baseId}-tab-${safe(value)}`}
      aria-selected={selected}
      aria-controls={`${baseId}-panel-${safe(value)}`}
      tabIndex={selected ? 0 : -1}
      disabled={disabled}
      onClick={() => setValue(value)}
      className={cn(
        'inline-flex shrink-0 items-center gap-2 whitespace-nowrap text-sm font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 [&_svg]:size-4',
        variant === 'underline'
          ? cn(
              '-mb-px border-b-2 px-3 py-2.5',
              selected ? 'border-accent-800 text-accent-800' : 'border-transparent text-fg-muted hover:border-border-strong hover:text-fg',
            )
          : cn('rounded-md px-3 py-1.5', selected ? 'bg-surface text-fg shadow-sm' : 'text-fg-muted hover:text-fg'),
        className,
      )}
    >
      {children}
      {badge}
    </button>
  );
}

export function TabPanel({
  value,
  className,
  children,
  keepMounted = false,
}: {
  value: string;
  className?: string;
  children: ReactNode;
  /** Keep the panel in the DOM when hidden (preserves state of heavy editors). */
  keepMounted?: boolean;
}) {
  const { value: current, baseId } = useTabs();
  const selected = current === value;
  if (!selected && !keepMounted) return null;
  return (
    <div
      role="tabpanel"
      id={`${baseId}-panel-${safe(value)}`}
      aria-labelledby={`${baseId}-tab-${safe(value)}`}
      hidden={!selected}
      tabIndex={0}
      className={cn('pt-4 focus-visible:outline-offset-4', className)}
    >
      {children}
    </div>
  );
}
