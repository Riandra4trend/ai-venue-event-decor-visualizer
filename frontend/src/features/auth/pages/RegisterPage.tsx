import { useState, type FormEvent } from 'react';
import { useTranslation } from 'react-i18next';
import { Link, Navigate, useNavigate, useSearchParams } from 'react-router';
import { Building2, Mail, UserRound } from 'lucide-react';
import { getErrorMessage, isApiError, serverErrorReference } from '@/api/errors';
import { Alert } from '@/components/ui/Alert';
import { Button } from '@/components/ui/Button';
import { ErrorReference } from '@/components/ui/ErrorReference';
import { Field, FieldGroup } from '@/components/ui/Field';
import { Input } from '@/components/ui/Input';
import { Select } from '@/components/ui/Select';
import { LoadingBlock } from '@/components/ui/Spinner';
import { toast } from '@/components/ui/Toast';
import { safeNextPath } from '@/app/guards';
import { getLocale } from '@/i18n';
import { useAuth } from '@/lib/auth/hooks';
import { enumOptions, type OrgKind } from '@/lib/enums';
import { useDocumentTitle } from '@/lib/hooks';
import { AuthShell } from '../components/AuthShell';
import { PasswordInput } from '../components/PasswordInput';
import {
  MAX_NAME_LENGTH,
  MIN_PASSWORD_LENGTH,
  REGISTER_SERVER_FIELDS,
  validateRegister,
  type FieldErrors,
  type RegisterValues,
} from '../validation';

const ORDER: Array<keyof RegisterValues> = ['fullName', 'email', 'password', 'confirmPassword', 'orgName', 'orgKind'];

export default function RegisterPage() {
  const { t } = useTranslation('auth');
  const { status, register } = useAuth();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const next = safeNextPath(params.get('next')) ?? '/';
  useDocumentTitle(t('register.title'));

  const [values, setValues] = useState<RegisterValues>({
    fullName: '',
    email: '',
    password: '',
    confirmPassword: '',
    orgName: '',
    orgKind: 'decorator',
  });
  const [errors, setErrors] = useState<FieldErrors<keyof RegisterValues>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [formReference, setFormReference] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (status === 'authenticated' && !submitting) return <Navigate to={next} replace />;
  if (status === 'loading') return <LoadingBlock className="flex-1" />;

  const set = (key: keyof RegisterValues) => (e: { target: { value: string } }) => {
    setValues((v) => ({ ...v, [key]: e.target.value }));
    if (errors[key]) setErrors((x) => ({ ...x, [key]: undefined }));
  };

  const focusFirstError = (errs: FieldErrors<keyof RegisterValues>) => {
    const first = ORDER.find((k) => errs[k]);
    if (first) document.getElementById(`register-${first}`)?.focus();
  };

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    if (submitting) return;
    const errs = validateRegister(values, t);
    setErrors(errs);
    setFormError(null);
    setFormReference(null);
    if (Object.values(errs).some(Boolean)) {
      focusFirstError(errs);
      return;
    }
    setSubmitting(true);
    try {
      await register({
        email: values.email,
        password: values.password,
        full_name: values.fullName,
        org_name: values.orgName,
        org_kind: values.orgKind as OrgKind,
        locale: getLocale(),
      });
      toast.success(t('register.success'));
      navigate(next, { replace: true });
    } catch (err) {
      setSubmitting(false);
      setFormReference(serverErrorReference(err));
      if (!isApiError(err)) {
        setFormError(getErrorMessage(err));
        return;
      }
      if (err.code === 'auth.email_taken' || err.status === 409) {
        const fieldErrs = { email: err.message || t('register.emailTaken') };
        setErrors(fieldErrs);
        focusFirstError(fieldErrs);
        return;
      }
      const server = err.fieldErrors();
      const mapped: FieldErrors<keyof RegisterValues> = {};
      for (const [key, msg] of Object.entries(server)) {
        const field = REGISTER_SERVER_FIELDS[key.split('.')[0] ?? key];
        if (field) mapped[field] = msg;
      }
      if (!Object.keys(mapped).length && err.code.startsWith('auth.password')) mapped.password = err.message;
      if (Object.keys(mapped).length) {
        setErrors(mapped);
        focusFirstError(mapped);
      } else {
        setFormError(err.message);
      }
    }
  };

  const kinds = enumOptions('OrgKind');
  const kindHelp = values.orgKind ? t(`orgKindHelp.${values.orgKind}`, { defaultValue: '' }) : '';

  return (
    <AuthShell
      title={t('register.title')}
      subtitle={t('register.subtitle')}
      footer={
        <>
          {t('register.haveAccount')}{' '}
          <Link to={next !== '/' ? `/login?next=${encodeURIComponent(next)}` : '/login'} className="font-semibold text-accent-800 hover:underline">
            {t('register.loginLink')}
          </Link>
        </>
      }
    >
      <form className="flex flex-col gap-6" onSubmit={submit} noValidate aria-busy={submitting || undefined}>
        {formError && (
          <Alert tone="danger">
            {formError}
            {formReference && <ErrorReference reference={formReference} />}
          </Alert>
        )}
        <FieldGroup legend={t('register.sectionAccount')}>
          <Field id="register-fullName" label={t('fields.fullName')} error={errors.fullName} required>
            <Input
              name="name"
              autoComplete="name"
              placeholder={t('fields.fullNamePlaceholder')}
              leading={<UserRound />}
              value={values.fullName}
              onChange={set('fullName')}
              maxLength={MAX_NAME_LENGTH}
              autoFocus
            />
          </Field>
          <Field id="register-email" label={t('fields.email')} error={errors.email} required>
            <Input
              type="email"
              name="email"
              inputMode="email"
              autoComplete="email"
              autoCapitalize="none"
              spellCheck={false}
              placeholder={t('fields.emailPlaceholder')}
              leading={<Mail />}
              value={values.email}
              onChange={set('email')}
              maxLength={320}
            />
          </Field>
          <Field id="register-password" label={t('fields.password')} error={errors.password} hint={t('common:password.hint')} required>
            <PasswordInput name="new-password" autoComplete="new-password" value={values.password} onChange={set('password')} minLength={MIN_PASSWORD_LENGTH} />
          </Field>
          <Field id="register-confirmPassword" label={t('fields.confirmPassword')} error={errors.confirmPassword} required>
            <PasswordInput name="confirm-password" autoComplete="new-password" value={values.confirmPassword} onChange={set('confirmPassword')} />
          </Field>
        </FieldGroup>

        <FieldGroup legend={t('register.sectionOrg')}>
          <Field id="register-orgName" label={t('fields.orgName')} error={errors.orgName} hint={t('fields.orgNameHint')} required>
            <Input
              name="organization"
              autoComplete="organization"
              placeholder={t('fields.orgNamePlaceholder')}
              leading={<Building2 />}
              value={values.orgName}
              onChange={set('orgName')}
              maxLength={MAX_NAME_LENGTH}
            />
          </Field>
          <Field id="register-orgKind" label={t('fields.orgKind')} error={errors.orgKind} hint={kindHelp || undefined} required>
            <Select name="org_kind" value={values.orgKind} onChange={set('orgKind')} placeholder={t('fields.orgKindPlaceholder')} options={kinds} />
          </Field>
        </FieldGroup>

        <Button type="submit" size="lg" fullWidth loading={submitting}>
          {submitting ? t('register.submitting') : t('register.submit')}
        </Button>
      </form>
    </AuthShell>
  );
}
