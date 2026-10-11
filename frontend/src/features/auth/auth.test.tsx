import { screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { ApiError } from '@/api/errors';
import i18n from '@/i18n';
import { mockAuth, renderWithProviders } from '@/test/utils';
import LoginPage from './pages/LoginPage';
import RegisterPage from './pages/RegisterPage';
import { isValidEmail, validateLogin, validateRegister } from './validation';

const t = i18n.getFixedT('en');

const home = { path: '/', element: <p>HOME</p> };
const venues = { path: '/venues', element: <p>VENUES</p> };

describe('validation', () => {
  it('validates emails', () => {
    expect(isValidEmail(' rina@melati.co.id ')).toBe(true);
    expect(isValidEmail('rina@melati')).toBe(false);
    expect(isValidEmail('rina melati@x.id')).toBe(false);
  });

  it('validates the login form', () => {
    expect(validateLogin({ email: '', password: '' }, t)).toEqual({ email: 'This field is required.', password: 'This field is required.' });
    expect(validateLogin({ email: 'x', password: 'p' }, t)).toEqual({ email: 'Enter a valid email address.' });
    expect(validateLogin({ email: 'a@b.co', password: 'p' }, t)).toEqual({});
  });

  it('validates the registration form', () => {
    const ok = { fullName: 'Rina', email: 'a@b.co', password: 'longenough', confirmPassword: 'longenough', orgName: 'Melati', orgKind: 'decorator' };
    expect(validateRegister(ok, t)).toEqual({});
    expect(validateRegister({ ...ok, password: 'short', confirmPassword: 'short' }, t)).toEqual({ password: 'Use at least 8 characters.' });
    expect(validateRegister({ ...ok, confirmPassword: 'different!' }, t)).toEqual({ confirmPassword: 'Passwords do not match.' });
    expect(validateRegister({ ...ok, orgKind: 'spaceship', fullName: ' ' }, t)).toEqual({ orgKind: 'This field is required.', fullName: 'This field is required.' });
  });
});

/** Click + paste: one input event per field (typing char by char is slow in jsdom). */
async function enter(user: ReturnType<typeof renderWithProviders>['user'], field: HTMLElement, text: string) {
  await user.click(field);
  await user.paste(text);
}

describe('LoginPage', () => {
  it('validates, signs in and returns to the requested page', async () => {
    const auth = mockAuth({ user: null });
    const { user, router } = renderWithProviders(<LoginPage />, { route: '/login?next=%2Fvenues', path: '/login', routes: [venues, home], auth });
    await user.click(screen.getByRole('button', { name: 'Masuk' }));
    expect(await screen.findAllByText('Isian ini wajib diisi.')).toHaveLength(2);
    expect(auth.login).not.toHaveBeenCalled();

    await enter(user, screen.getByLabelText(/Email/), 'rina@melati.test');
    await enter(user, screen.getByLabelText(/Kata sandi/, { selector: 'input' }), 'rahasia123');
    await user.click(screen.getByRole('button', { name: 'Masuk' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/venues'));
    expect(auth.login).toHaveBeenCalledWith('rina@melati.test', 'rahasia123');
  });

  it('shows invalid credentials and clears the password', async () => {
    const auth = mockAuth({ user: null });
    vi.mocked(auth.login).mockRejectedValueOnce(new ApiError({ status: 401, code: 'auth.invalid_credentials', message: 'Email atau kata sandi salah.' }));
    const { user } = renderWithProviders(<LoginPage />, { route: '/login', path: '/login', routes: [home], auth });
    await enter(user, screen.getByLabelText(/Email/), 'rina@melati.test');
    const password = screen.getByLabelText(/Kata sandi/, { selector: 'input' });
    await enter(user, password, 'wrong-pass');
    await user.click(screen.getByRole('button', { name: 'Masuk' }));
    expect(await screen.findByRole('alert')).toHaveTextContent('Email atau kata sandi salah.');
    expect(password).toHaveValue('');
  });

  it('explains an expired session and ignores unsafe return paths', async () => {
    const auth = mockAuth({ user: null });
    const { user, router } = renderWithProviders(<LoginPage />, { route: '/login?reason=expired&next=%2F%2Fevil.example', path: '/login', routes: [home], auth });
    expect(screen.getByText('Sesi Anda telah berakhir. Silakan masuk kembali.')).toBeInTheDocument();
    await enter(user, screen.getByLabelText(/Email/), 'rina@melati.test');
    await enter(user, screen.getByLabelText(/Kata sandi/, { selector: 'input' }), 'rahasia123');
    await user.click(screen.getByRole('button', { name: 'Masuk' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/'));
  });

  it('redirects signed-in users away', async () => {
    const { router } = renderWithProviders(<LoginPage />, { route: '/login?next=%2Fvenues', path: '/login', routes: [venues] });
    await waitFor(() => expect(router.state.location.pathname).toBe('/venues'));
  });

  it('toggles password visibility accessibly', async () => {
    const { user } = renderWithProviders(<LoginPage />, { route: '/login', path: '/login', auth: { user: null } });
    const toggle = screen.getByRole('button', { name: 'Tampilkan kata sandi' });
    await user.click(toggle);
    expect(screen.getByLabelText(/Kata sandi/, { selector: 'input' })).toHaveAttribute('type', 'text');
    expect(screen.getByRole('button', { name: 'Sembunyikan kata sandi' })).toHaveAttribute('aria-pressed', 'true');
  });
});

describe('RegisterPage', () => {
  async function fill(user: ReturnType<typeof renderWithProviders>['user']) {
    await enter(user, screen.getByLabelText(/Nama lengkap/), 'Rina Kartika');
    await enter(user, screen.getByLabelText(/^Email/), 'rina@melati.test');
    await enter(user, screen.getByLabelText(/^Kata sandi/, { selector: 'input' }), 'rahasia123');
    await enter(user, screen.getByLabelText(/Ulangi kata sandi/, { selector: 'input' }), 'rahasia123');
    await enter(user, screen.getByLabelText(/Nama organisasi/), 'Melati Dekorasi');
    await user.selectOptions(screen.getByLabelText(/Jenis usaha/), 'venue_owner');
  }

  it('creates the workspace with the current UI language', async () => {
    const auth = mockAuth({ user: null });
    const { user, router } = renderWithProviders(<RegisterPage />, { route: '/register', path: '/register', routes: [home], auth });
    await fill(user);
    await user.click(screen.getByRole('button', { name: 'Buat akun' }));
    await waitFor(() => expect(router.state.location.pathname).toBe('/'));
    expect(auth.register).toHaveBeenCalledWith({
      email: 'rina@melati.test',
      password: 'rahasia123',
      full_name: 'Rina Kartika',
      org_name: 'Melati Dekorasi',
      org_kind: 'venue_owner',
      locale: 'id',
    });
  });

  it('maps a taken email and server field errors to the form', async () => {
    const auth = mockAuth({ user: null });
    vi.mocked(auth.register)
      .mockRejectedValueOnce(new ApiError({ status: 409, code: 'auth.email_taken', message: 'Email sudah terdaftar.' }))
      .mockRejectedValueOnce(
        new ApiError({ status: 422, code: 'validation_error', message: 'x', details: [{ loc: ['body', 'org_name'], msg: 'Nama terlalu panjang' }] }),
      );
    const { user } = renderWithProviders(<RegisterPage />, { route: '/register', path: '/register', routes: [home], auth });
    await fill(user);
    await user.click(screen.getByRole('button', { name: 'Buat akun' }));
    expect(await screen.findByText('Email sudah terdaftar.')).toBeInTheDocument();
    expect(screen.getByLabelText(/^Email/)).toHaveAttribute('aria-invalid', 'true');

    await user.click(screen.getByRole('button', { name: 'Buat akun' }));
    expect(await screen.findByText('Nama terlalu panjang')).toBeInTheDocument();
  });
});
