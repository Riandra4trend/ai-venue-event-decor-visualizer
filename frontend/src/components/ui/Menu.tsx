/**
 * Dropdown menu (WAI-ARIA menu button pattern).
 *
 *   <Menu
 *     label={t('shell.userMenu')}
 *     trigger={(p) => <button {...p}>…</button>}
 *     items={[{ label: t('profile'), icon: <User />, to: '/profile' }, { type: 'separator' },
 *             { label: t('logout'), icon: <LogOut />, onSelect: logout, danger: true }]}
 *   />
 *
 * Keyboard: Enter/Space/ArrowDown open and focus the first item; ArrowUp/Down/Home/End move; Escape closes
 * and returns focus to the trigger; Tab closes. Outside clicks close.
 */
import { useEffect, useId, useRef, useState, type KeyboardEvent, type ReactNode, type Ref } from 'react';
import { Link } from 'react-router';
import { cn } from '@/lib/cn';
import { useOutsideClick } from './internal/overlay';

export type MenuEntry =
  | {
      type?: 'item';
      label: ReactNode;
      icon?: ReactNode;
      /** Internal route (rendered as a link). */
      to?: string;
      onSelect?: () => void;
      danger?: boolean;
      disabled?: boolean;
      /** Marks the current choice (e.g. the active organization). */
      checked?: boolean;
      description?: ReactNode;
    }
  | { type: 'separator' }
  | { type: 'label'; label: ReactNode };

export interface MenuTriggerProps {
  ref: Ref<HTMLButtonElement>;
  id: string;
  type: 'button';
  'aria-haspopup': 'menu';
  'aria-expanded': boolean;
  'aria-controls': string;
  onClick: () => void;
  onKeyDown: (e: KeyboardEvent<HTMLButtonElement>) => void;
}

export interface MenuProps {
  /** Accessible name of the menu. */
  label: string;
  trigger: (props: MenuTriggerProps, state: { open: boolean }) => ReactNode;
  items: readonly MenuEntry[];
  align?: 'start' | 'end';
  /** Content shown above the items (e.g. the signed-in user). */
  header?: ReactNode;
  className?: string;
  menuClassName?: string;
}

export function Menu({ label, trigger, items, align = 'start', header, className, menuClassName }: MenuProps) {
  const [open, setOpen] = useState(false);
  const id = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const wrapperRef = useRef<HTMLDivElement>(null);
  const focusOnOpen = useRef<'first' | 'last' | null>(null);

  const itemsEls = () =>
    Array.from(menuRef.current?.querySelectorAll<HTMLElement>('[role="menuitem"]:not([aria-disabled="true"]), [role="menuitemradio"]:not([aria-disabled="true"])') ?? []);

  useEffect(() => {
    if (!open || !focusOnOpen.current) return;
    const els = itemsEls();
    (focusOnOpen.current === 'last' ? els[els.length - 1] : els[0])?.focus();
    focusOnOpen.current = null;
  }, [open]);

  const close = (restoreFocus: boolean) => {
    setOpen(false);
    if (restoreFocus) triggerRef.current?.focus();
  };

  useOutsideClick([wrapperRef], open, () => setOpen(false));

  const onTriggerKeyDown = (e: KeyboardEvent<HTMLButtonElement>) => {
    if (e.key === 'ArrowDown' || e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      focusOnOpen.current = 'first';
      setOpen(true);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      focusOnOpen.current = 'last';
      setOpen(true);
    }
  };

  const onMenuKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    const els = itemsEls();
    const idx = els.indexOf(document.activeElement as HTMLElement);
    if (e.key === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      close(true);
    } else if (e.key === 'Tab') {
      setOpen(false);
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      els[(idx + 1) % els.length]?.focus();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      els[(idx - 1 + els.length) % els.length]?.focus();
    } else if (e.key === 'Home') {
      e.preventDefault();
      els[0]?.focus();
    } else if (e.key === 'End') {
      e.preventDefault();
      els[els.length - 1]?.focus();
    }
  };

  const triggerProps: MenuTriggerProps = {
    ref: triggerRef,
    id: `${id}-trigger`,
    type: 'button',
    'aria-haspopup': 'menu',
    'aria-expanded': open,
    'aria-controls': `${id}-menu`,
    onClick: () => {
      focusOnOpen.current = open ? null : 'first';
      setOpen((o) => !o);
    },
    onKeyDown: onTriggerKeyDown,
  };

  const itemClass = (danger?: boolean, disabled?: boolean) =>
    cn(
      'flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left text-sm outline-none transition-colors [&_svg]:size-4 [&_svg]:shrink-0',
      danger ? 'text-danger-700 focus:bg-danger-50 hover:bg-danger-50' : 'text-fg focus:bg-surface-muted hover:bg-surface-muted',
      disabled && 'cursor-not-allowed opacity-50 hover:bg-transparent',
    );

  return (
    <div ref={wrapperRef} className={cn('relative inline-block', className)}>
      {trigger(triggerProps, { open })}
      {open && (
        <div
          ref={menuRef}
          id={`${id}-menu`}
          role="menu"
          aria-label={label}
          aria-labelledby={undefined}
          onKeyDown={onMenuKeyDown}
          className={cn(
            'absolute top-full z-40 mt-1.5 max-h-[min(70dvh,28rem)] min-w-56 animate-scale-in overflow-y-auto rounded-lg border border-border bg-surface p-1 shadow-lg',
            align === 'end' ? 'right-0' : 'left-0',
            menuClassName,
          )}
        >
          {header && <div className="border-b border-border px-2.5 pb-2 pt-1.5">{header}</div>}
          {items.map((item, i) => {
            if (item.type === 'separator') return <div key={i} role="separator" className="my-1 h-px bg-border" />;
            if (item.type === 'label')
              return (
                <div key={i} className="px-2.5 pb-1 pt-2 text-xs font-semibold uppercase tracking-wide text-fg-subtle" role="presentation">
                  {item.label}
                </div>
              );
            const role = item.checked !== undefined ? 'menuitemradio' : 'menuitem';
            const content = (
              <>
                {item.icon}
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{item.label}</span>
                  {item.description && <span className="block truncate text-xs text-fg-subtle">{item.description}</span>}
                </span>
                {item.checked && <span className="size-2 rounded-full bg-accent-700" aria-hidden="true" />}
              </>
            );
            if (item.to && !item.disabled) {
              return (
                <Link
                  key={i}
                  to={item.to}
                  role={role}
                  aria-checked={item.checked}
                  tabIndex={-1}
                  className={itemClass(item.danger)}
                  onClick={() => {
                    item.onSelect?.();
                    setOpen(false);
                  }}
                >
                  {content}
                </Link>
              );
            }
            return (
              <button
                key={i}
                type="button"
                role={role}
                aria-checked={item.checked}
                aria-disabled={item.disabled || undefined}
                tabIndex={-1}
                className={itemClass(item.danger, item.disabled)}
                onClick={() => {
                  if (item.disabled) return;
                  close(true);
                  item.onSelect?.();
                }}
              >
                {content}
              </button>
            );
          })}
        </div>
      )}
    </div>
  );
}
