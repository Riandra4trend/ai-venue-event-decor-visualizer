/**
 * Toast notifications.
 *
 *   const toast = useToast();            // or `import { toast }` outside React
 *   toast.success(t('saved'));
 *   toast.error(error);                  // ApiError/unknown → localized message
 *   toast.show({ tone: 'info', title, message, action: { label: t('undo'), onClick: undo } });
 *
 * Mount `<Toaster />` once (done in the app providers). Identical visible toasts are merged instead of
 * stacked; at most 4 are shown; timers pause while hovered/focused; errors stay longer and use
 * `role="alert"`.
 */
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { CircleAlert, CircleCheck, Info, TriangleAlert, X } from 'lucide-react';
import { create } from 'zustand';
import { getErrorMessage, serverErrorReference } from '@/api/errors';
import { cn } from '@/lib/cn';
import { ErrorReference } from './ErrorReference';
import { Portal } from './Portal';

export type ToastTone = 'success' | 'error' | 'info' | 'warning';

export interface ToastOptions {
  title?: string;
  message: string;
  tone?: ToastTone;
  /** Milliseconds; 0 keeps the toast until dismissed. Default 5 s (errors 8 s). */
  duration?: number;
  action?: { label: string; onClick: () => void };
  /** Merge with a visible toast that has the same id. */
  id?: string;
  /** Request id shown under the message so users can quote it to support (server errors). */
  reference?: string;
}

export interface ToastItem extends Required<Pick<ToastOptions, 'message' | 'tone' | 'duration'>> {
  id: string;
  title?: string;
  action?: ToastOptions['action'];
  reference?: string;
  /** Bumped when a duplicate is merged (restarts the timer). */
  version: number;
}

interface ToastState {
  toasts: ToastItem[];
  push: (options: ToastOptions) => string;
  dismiss: (id: string) => void;
  clear: () => void;
}

const MAX_TOASTS = 4;
let counter = 0;

export const useToastStore = create<ToastState>()((set, get) => ({
  toasts: [],
  push: (options) => {
    const tone = options.tone ?? 'info';
    const duration = options.duration ?? (tone === 'error' ? 8000 : 5000);
    const existing = get().toasts.find(
      (t) => (options.id && t.id === options.id) || (!options.id && t.tone === tone && t.message === options.message && t.title === options.title),
    );
    if (existing) {
      set((s) => ({
        toasts: s.toasts.map((t) =>
          t.id === existing.id ? { ...t, ...options, tone, duration, id: t.id, version: t.version + 1 } : t,
        ),
      }));
      return existing.id;
    }
    counter += 1;
    const id = options.id ?? `toast-${Date.now().toString(36)}-${counter}`;
    const item: ToastItem = { id, tone, duration, message: options.message, title: options.title, action: options.action, reference: options.reference, version: 0 };
    set((s) => ({ toasts: [...s.toasts, item].slice(-MAX_TOASTS) }));
    return id;
  },
  dismiss: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
  clear: () => set({ toasts: [] }),
}));

type Shortcut = (message: string, options?: Omit<ToastOptions, 'message' | 'tone'>) => string;

export interface ToastApi {
  show: (options: ToastOptions) => string;
  success: Shortcut;
  info: Shortcut;
  warning: Shortcut;
  /** Accepts a message or any error (ApiError → server/localized message). */
  error: (messageOrError: unknown, options?: Omit<ToastOptions, 'message' | 'tone'>) => string;
  dismiss: (id: string) => void;
  clear: () => void;
}

export const toast: ToastApi = {
  show: (options) => useToastStore.getState().push(options),
  success: (message, options) => useToastStore.getState().push({ ...options, message, tone: 'success' }),
  info: (message, options) => useToastStore.getState().push({ ...options, message, tone: 'info' }),
  warning: (message, options) => useToastStore.getState().push({ ...options, message, tone: 'warning' }),
  error: (messageOrError, options) =>
    useToastStore.getState().push({
      ...options,
      message: typeof messageOrError === 'string' ? messageOrError : getErrorMessage(messageOrError),
      reference: serverErrorReference(messageOrError) ?? undefined,
      tone: 'error',
    }),
  dismiss: (id) => useToastStore.getState().dismiss(id),
  clear: () => useToastStore.getState().clear(),
};

export function useToast(): ToastApi {
  return toast;
}

const toneStyles: Record<ToastTone, { icon: ReactNode; accent: string }> = {
  success: { icon: <CircleCheck className="size-5 text-success-600" aria-hidden="true" />, accent: 'before:bg-success-600' },
  error: { icon: <CircleAlert className="size-5 text-danger-600" aria-hidden="true" />, accent: 'before:bg-danger-600' },
  warning: { icon: <TriangleAlert className="size-5 text-warning-600" aria-hidden="true" />, accent: 'before:bg-warning-500' },
  info: { icon: <Info className="size-5 text-info-600" aria-hidden="true" />, accent: 'before:bg-info-600' },
};

function ToastView({ item }: { item: ToastItem }) {
  const { t } = useTranslation('common');
  const dismiss = useToastStore((s) => s.dismiss);
  const [paused, setPaused] = useState(false);
  const remaining = useRef(item.duration);
  const startedAt = useRef(Date.now());

  useEffect(() => {
    remaining.current = item.duration;
  }, [item.version, item.duration]);

  useEffect(() => {
    if (paused || item.duration <= 0) return;
    startedAt.current = Date.now();
    const timer = setTimeout(() => dismiss(item.id), Math.max(0, remaining.current));
    return () => {
      clearTimeout(timer);
      remaining.current -= Date.now() - startedAt.current;
    };
  }, [paused, item.id, item.duration, item.version, dismiss]);

  const style = toneStyles[item.tone];
  return (
    <li
      role={item.tone === 'error' ? 'alert' : 'status'}
      aria-atomic="true"
      onMouseEnter={() => setPaused(true)}
      onMouseLeave={() => setPaused(false)}
      onFocus={() => setPaused(true)}
      onBlur={() => setPaused(false)}
      className={cn(
        'pointer-events-auto relative flex w-full animate-toast-in items-start gap-3 overflow-hidden rounded-lg border border-border bg-surface py-3 pl-4 pr-2 shadow-lg',
        "before:absolute before:inset-y-0 before:left-0 before:w-1 before:content-['']",
        style.accent,
      )}
    >
      <span className="mt-0.5 shrink-0">{style.icon}</span>
      <div className="min-w-0 flex-1 text-sm">
        {item.title && <p className="font-semibold text-fg">{item.title}</p>}
        <p className="break-words text-fg-muted">{item.message}</p>
        {item.reference && <ErrorReference reference={item.reference} className="text-fg-subtle" />}
        {item.action && (
          <button
            type="button"
            className="mt-1.5 text-sm font-semibold text-accent-800 hover:underline"
            onClick={() => {
              item.action?.onClick();
              dismiss(item.id);
            }}
          >
            {item.action.label}
          </button>
        )}
      </div>
      <button
        type="button"
        onClick={() => dismiss(item.id)}
        aria-label={t('toast.close')}
        className="inline-flex size-8 shrink-0 items-center justify-center rounded-md text-fg-subtle hover:bg-surface-muted hover:text-fg"
      >
        <X className="size-4" aria-hidden="true" />
      </button>
    </li>
  );
}

/** Renders the toast stack (top on phones, bottom-right on larger screens). */
export function Toaster() {
  const { t } = useTranslation('common');
  const toasts = useToastStore((s) => s.toasts);
  return (
    <Portal>
      <section
        aria-label={t('toast.region')}
        data-overlay-root=""
        className="pointer-events-none fixed inset-x-0 top-0 z-[60] flex justify-center p-3 pt-safe sm:inset-x-auto sm:bottom-0 sm:right-0 sm:top-auto sm:p-5"
      >
        <ol className="flex w-full max-w-sm flex-col gap-2">
          {toasts.map((item) => (
            <ToastView key={item.id} item={item} />
          ))}
        </ol>
      </section>
    </Portal>
  );
}
