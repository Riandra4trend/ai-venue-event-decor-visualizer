/**
 * Confirmation dialogs.
 *
 * Declarative:  <ConfirmDialog open={open} onCancel={…} onConfirm={…} title=… tone="danger" />
 * Imperative:   const confirm = useConfirm();
 *               if (await confirm({ title: t('deleteTitle'), message: …, tone: 'danger',
 *                                   onConfirm: () => api.delete(`/venues/${id}`) })) navigate('/venues');
 *
 * With `onConfirm` returning a promise, the dialog shows a spinner, stays open on failure (showing the
 * error) and resolves `true` only after success. `requireText` asks the user to type a phrase first
 * (irreversible actions such as erasing client data).
 */
import { createContext, useCallback, useContext, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useTranslation } from 'react-i18next';
import { TriangleAlert } from 'lucide-react';
import { getErrorMessage, isAbortError } from '@/api/errors';
import { cn } from '@/lib/cn';
import { Alert } from './Alert';
import { Button } from './Button';
import { Input } from './Input';
import { DialogShell } from './internal/DialogShell';

export interface ConfirmOptions {
  title?: ReactNode;
  message?: ReactNode;
  confirmLabel?: string;
  cancelLabel?: string;
  tone?: 'danger' | 'primary';
  /** Runs before closing; errors keep the dialog open and are shown inside it. */
  onConfirm?: () => unknown;
  /** The user must type this text to enable the confirm button. */
  requireText?: string;
}

export interface ConfirmDialogProps extends ConfirmOptions {
  open: boolean;
  onCancel: () => void;
  /** Called after a successful confirmation. */
  onConfirmed?: () => void;
}

export function ConfirmDialog(props: ConfirmDialogProps) {
  if (!props.open) return null;
  return <ConfirmDialogContent {...props} />;
}

function ConfirmDialogContent({
  title,
  message,
  confirmLabel,
  cancelLabel,
  tone = 'primary',
  onConfirm,
  requireText,
  onCancel,
  onConfirmed,
}: ConfirmDialogProps) {
  const { t } = useTranslation('common');
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [typed, setTyped] = useState('');
  const cancelRef = useRef<HTMLButtonElement>(null);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);

  const run = async () => {
    setError(null);
    if (onConfirm) {
      setBusy(true);
      try {
        await onConfirm();
      } catch (err) {
        if (mounted.current) {
          setBusy(false);
          if (!isAbortError(err)) setError(getErrorMessage(err));
        }
        return;
      }
    }
    mounted.current = false;
    onConfirmed?.();
  };

  const textOk = !requireText || typed.trim() === requireText;

  return (
    <DialogShell
      onClose={() => !busy && onCancel()}
      dismissible={!busy}
      role="alertdialog"
      labelledBy={`${id}-title`}
      describedBy={message ? `${id}-desc` : undefined}
      initialFocusRef={tone === 'danger' ? cancelRef : undefined}
      containerClassName="items-end justify-center sm:items-center sm:p-4"
      panelClassName="w-full animate-slide-in-bottom rounded-t-2xl sm:max-w-md sm:animate-scale-in sm:rounded-xl"
    >
      <div className="flex gap-4 px-5 pb-2 pt-5">
        {tone === 'danger' && (
          <div className="flex size-10 shrink-0 items-center justify-center rounded-full bg-danger-50 text-danger-700" aria-hidden="true">
            <TriangleAlert className="size-5" />
          </div>
        )}
        <div className="min-w-0 flex-1">
          <h2 id={`${id}-title`} className="text-lg font-semibold text-fg">
            {title ?? t('confirm.title')}
          </h2>
          {message && (
            <div id={`${id}-desc`} className="mt-1.5 text-sm text-fg-muted">
              {message}
            </div>
          )}
          {requireText && (
            <div className="mt-4">
              <label htmlFor={`${id}-typed`} className="text-sm text-fg">
                {t('confirm.typeToConfirm', { text: requireText })}
              </label>
              <Input
                id={`${id}-typed`}
                className="mt-1.5"
                value={typed}
                onChange={(e) => setTyped(e.target.value)}
                autoComplete="off"
                spellCheck={false}
              />
            </div>
          )}
          {error && (
            <Alert tone="danger" className="mt-4">
              {error}
            </Alert>
          )}
        </div>
      </div>
      <div className={cn('flex flex-col-reverse gap-2 px-5 pb-5 pt-3 pb-safe sm:flex-row sm:justify-end')}>
        <Button ref={cancelRef} variant="secondary" onClick={onCancel} disabled={busy}>
          {cancelLabel ?? t('actions.cancel')}
        </Button>
        <Button variant={tone === 'danger' ? 'danger' : 'primary'} onClick={run} loading={busy} disabled={!textOk} data-autofocus={tone !== 'danger' ? '' : undefined}>
          {confirmLabel ?? t('actions.confirm')}
        </Button>
      </div>
    </DialogShell>
  );
}

type ConfirmFn = (options: ConfirmOptions) => Promise<boolean>;

const ConfirmContext = createContext<ConfirmFn | null>(null);

interface Pending extends ConfirmOptions {
  key: number;
  resolve: (ok: boolean) => void;
}

let confirmSeq = 0;

/** Provides `useConfirm()`; mounted once in the app providers. */
export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState<Pending | null>(null);
  const pendingRef = useRef<Pending | null>(null);

  const confirm = useCallback<ConfirmFn>((options) => {
    // A new request supersedes an unanswered one (treated as cancelled).
    pendingRef.current?.resolve(false);
    return new Promise<boolean>((resolve) => {
      confirmSeq += 1;
      const next = { ...options, key: confirmSeq, resolve };
      pendingRef.current = next;
      setPending(next);
    });
  }, []);

  const close = (ok: boolean) => {
    pendingRef.current?.resolve(ok);
    pendingRef.current = null;
    setPending(null);
  };

  let dialog: ReactNode = null;
  if (pending) {
    const { key, resolve: _resolve, ...options } = pending;
    void _resolve;
    dialog = <ConfirmDialog key={key} open {...options} onCancel={() => close(false)} onConfirmed={() => close(true)} />;
  }

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      {dialog}
    </ConfirmContext.Provider>
  );
}

/** Promise-based confirmation: resolves true when confirmed (after `onConfirm` succeeded), else false. */
export function useConfirm(): ConfirmFn {
  const ctx = useContext(ConfirmContext);
  if (!ctx) throw new Error('useConfirm() must be used inside <ConfirmProvider>');
  return ctx;
}
