/**
 * Blocking prompt shown while `user.must_change_password` is set (accounts created by an owner with a
 * temporary password). The user must set a new password or log out; it cannot be dismissed.
 */
import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { getErrorMessage, isApiError } from '@/api/errors';
import { Alert } from '@/components/ui/Alert';
import { Button } from '@/components/ui/Button';
import { Field } from '@/components/ui/Field';
import { Input } from '@/components/ui/Input';
import { Modal } from '@/components/ui/Modal';
import { toast } from '@/components/ui/Toast';
import { useAuth } from './hooks';

export const MIN_PASSWORD_LENGTH = 8;

export function MustChangePasswordDialog() {
  const { user, changePassword, logout } = useAuth();
  const { t } = useTranslation('common');
  const [current, setCurrent] = useState('');
  const [next, setNext] = useState('');
  const [confirm, setConfirm] = useState('');
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!user?.must_change_password) return null;

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const errs: Record<string, string> = {};
    if (!current) errs.current = t('validation.required');
    if (next.length < MIN_PASSWORD_LENGTH) errs.next = t('validation.minLength', { count: MIN_PASSWORD_LENGTH });
    if (confirm !== next) errs.confirm = t('validation.passwordMismatch');
    setErrors(errs);
    setFormError(null);
    if (Object.keys(errs).length) return;
    setBusy(true);
    try {
      await changePassword(current, next);
      toast.success(t('password.change.success'));
    } catch (err) {
      if (isApiError(err)) {
        const fields = err.fieldErrors();
        if (err.code === 'auth.invalid_current_password') setErrors({ current: err.message });
        else if (fields.new_password) setErrors({ next: fields.new_password });
        else setFormError(err.message);
      } else setFormError(getErrorMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open
      onClose={() => undefined}
      dismissible={false}
      hideCloseButton
      role="alertdialog"
      title={t('password.change.title')}
      description={t('password.change.message')}
      footer={
        <>
          <Button variant="ghost" onClick={() => void logout()} disabled={busy}>
            {t('actions.logout')}
          </Button>
          <Button type="submit" form="must-change-password" loading={busy}>
            {t('password.change.submit')}
          </Button>
        </>
      }
    >
      <form id="must-change-password" className="flex flex-col gap-4" onSubmit={submit} noValidate>
        {formError && <Alert tone="danger">{formError}</Alert>}
        <input type="text" name="username" autoComplete="username" value={user.email} readOnly hidden />
        <Field label={t('password.change.current')} error={errors.current} required>
          <Input type="password" autoComplete="current-password" value={current} onChange={(e) => setCurrent(e.target.value)} />
        </Field>
        <Field label={t('password.change.new')} error={errors.next} hint={t('password.hint')} required>
          <Input type="password" autoComplete="new-password" value={next} onChange={(e) => setNext(e.target.value)} minLength={MIN_PASSWORD_LENGTH} />
        </Field>
        <Field label={t('password.change.confirm')} error={errors.confirm} required>
          <Input type="password" autoComplete="new-password" value={confirm} onChange={(e) => setConfirm(e.target.value)} />
        </Field>
      </form>
    </Modal>
  );
}
