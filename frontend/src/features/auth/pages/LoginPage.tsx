import { useRef, useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router';
import { LogIn, Mail } from 'lucide-react';
import { getErrorMessage, isApiError, serverErrorReference } from '@/api/errors';
import { Alert } from '@/components/ui/Alert';
import { Button } from '@/components/ui/Button';
import { ErrorReference } from '@/components/ui/ErrorReference';
import { Field } from '@/components/ui/Field';
import { Input } from '@/components/ui/Input';
import { LoadingBlock } from '@/components/ui/Spinner';
import { safeNextPath } from '@/app/guards';
import { useAuth } from '@/lib/auth/hooks';
import { useDocumentTitle } from '@/lib/hooks';
import { AuthShell } from '../components/AuthShell';
import { PasswordInput } from '../components/PasswordInput';
import { validateLogin, type FieldErrors, type LoginValues } from '../validation';

export default function LoginPage() {
  const { t } = useTranslation('auth');
  const { status, login } = useAuth();
  const [params] = useSearchParams();
  const navigate = useNavigate();
  const next = safeNextPath(params.get('next')) ?? '/';
  const expired = params.get('reason') === 'expired';
  useDocumentTitle(t('login.title'));

  const [values, setValues] = useState<LoginValues>({ email: '', password: '' });
  const [errors, setErrors] = useState<FieldErrors<keyof LoginValues>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [formReference, setFormReference] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const emailRef = useRef<HTMLInputElement>(null);
  const passwordRef = useRef<HTMLInputElement>(null);

  if (status === 'authenticated' && !submitting) return <Navigate to={next} replace />;
  if (status === 'loading') return <LoadingBlock className="flex-1" />;

  const set = (key: keyof LoginValues) => (e: { target: { value: string } }) => {
    setValues((v) => ({ ...v, [key]: e.target.value }));
    if (errors[key]) setErrors((x) => ({ ...x, [key]: undefined }));
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    const errs = validateLogin(values, t);
    setErrors(errs);
    setFormError(null);
    setFormReference(null);
    if (errs.email) return emailRef.current?.focus();
    if (errs.password) return passwordRef.current?.focus();
    setSubmitting(true);
    try {
      await login(values.email, values.password);
      navigate(next, { replace: true });
    } catch (err) {
      setSubmitting(false);
      setFormReference(serverErrorReference(err));
      if (isApiError(err)) {
        const fields = err.fieldErrors();
        if (err.isValidation && (fields.email || fields.password)) {
          setErrors({ email: fields.email, password: fields.password });
        } else if (err.status === 401 && err.code === 'auth.invalid_credentials') {
          setFormError(err.message || t('login.invalidCredentials'));
          setValues((v) => ({ ...v, password: '' }));
          passwordRef.current?.focus();
        } else {
          setFormError(err.message);
        }
      } else {
        setFormError(getErrorMessage(err));
      }
    }
  };

  return (
    <AuthShell
      title={t('login.title')}
      subtitle={t('login.subtitle')}
      footer={
        <>
          {t('login.noAccount')}{' '}
          <Link to={next !== '/' ? `/register?next=${encodeURIComponent(next)}` : '/register'} className="font-semibold text-accent-800 hover:underline">
            {t('login.registerLink')}
          </Link>
        </>
      }
    >
      <form className="flex flex-col gap-4" onSubmit={submit} noValidate aria-busy={submitting || undefined}>
        {expired && !formError && <Alert tone="warning">{t('login.sessionExpired')}</Alert>}
        {formError && (
          <Alert tone="danger">
            {formError}
            {formReference && <ErrorReference reference={formReference} />}
          </Alert>
        )}
        <Field label={t('fields.email')} error={errors.email} required>
          <Input
            ref={emailRef}
            type="email"
            name="email"
            inputMode="email"
            autoComplete="username"
            autoCapitalize="none"
            spellCheck={false}
            placeholder={t('fields.emailPlaceholder')}
            leading={<Mail />}
            value={values.email}
            onChange={set('email')}
            maxLength={320}
            autoFocus
          />
        </Field>
        <Field label={t('fields.password')} error={errors.password} required>
          <PasswordInput ref={passwordRef} name="password" autoComplete="current-password" value={values.password} onChange={set('password')} />
        </Field>
        <Button type="submit" size="lg" fullWidth loading={submitting} leftIcon={<LogIn className="size-4" aria-hidden="true" />} className="mt-2">
          {submitting ? t('login.submitting') : t('login.submit')}
        </Button>
      </form>
    </AuthShell>
  );
}
