/** Client-side validation for the auth forms (the server validates again and wins). */
import type { TFunction } from 'i18next';
import { isEnumValue } from '@/lib/enums';

export const MIN_PASSWORD_LENGTH = 8;
export const MAX_NAME_LENGTH = 200;
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]{2,}$/;

export function isValidEmail(value: string): boolean {
  return EMAIL_RE.test(value.trim()) && value.trim().length <= 320;
}

export type FieldErrors<K extends string> = Partial<Record<K, string>>;

export interface LoginValues {
  email: string;
  password: string;
}

export function validateLogin(values: LoginValues, t: TFunction): FieldErrors<keyof LoginValues> {
  const errors: FieldErrors<keyof LoginValues> = {};
  if (!values.email.trim()) errors.email = t('common:validation.required');
  else if (!isValidEmail(values.email)) errors.email = t('common:validation.email');
  if (!values.password) errors.password = t('common:validation.required');
  return errors;
}

export interface RegisterValues {
  fullName: string;
  email: string;
  password: string;
  confirmPassword: string;
  orgName: string;
  orgKind: string;
}

export function validateRegister(values: RegisterValues, t: TFunction): FieldErrors<keyof RegisterValues> {
  const errors: FieldErrors<keyof RegisterValues> = {};
  const required = t('common:validation.required');
  const tooLong = t('common:validation.maxLength', { count: MAX_NAME_LENGTH });
  if (!values.fullName.trim()) errors.fullName = required;
  else if (values.fullName.trim().length > MAX_NAME_LENGTH) errors.fullName = tooLong;
  if (!values.email.trim()) errors.email = required;
  else if (!isValidEmail(values.email)) errors.email = t('common:validation.email');
  if (!values.password) errors.password = required;
  else if (values.password.length < MIN_PASSWORD_LENGTH) {
    errors.password = t('common:validation.minLength', { count: MIN_PASSWORD_LENGTH });
  }
  if (!values.confirmPassword) errors.confirmPassword = required;
  else if (values.confirmPassword !== values.password) errors.confirmPassword = t('common:validation.passwordMismatch');
  if (!values.orgName.trim()) errors.orgName = required;
  else if (values.orgName.trim().length > MAX_NAME_LENGTH) errors.orgName = tooLong;
  if (!isEnumValue('OrgKind', values.orgKind)) errors.orgKind = required;
  return errors;
}

/** Maps server field names (snake_case) to form fields. */
export const REGISTER_SERVER_FIELDS: Record<string, keyof RegisterValues> = {
  full_name: 'fullName',
  email: 'email',
  password: 'password',
  org_name: 'orgName',
  org_kind: 'orgKind',
};
