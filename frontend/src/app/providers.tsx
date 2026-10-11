/**
 * App-wide providers: React Query (shared client), i18n, auth session, confirmation dialogs and toasts.
 * Order matters: AuthProvider uses the query client (cache is cleared on logout / org switch).
 */
import { type ReactNode } from 'react';
import { I18nextProvider } from 'react-i18next';
import { QueryClientProvider, type QueryClient } from '@tanstack/react-query';
import { ConfirmProvider } from '@/components/ui/ConfirmDialog';
import { Toaster } from '@/components/ui/Toast';
import i18n from '@/i18n';
import { AuthProvider } from '@/lib/auth/AuthProvider';
import { createQueryClient } from './queryClient';

export const queryClient: QueryClient = createQueryClient();

export function AppProviders({ children, client = queryClient }: { children: ReactNode; client?: QueryClient }) {
  return (
    <QueryClientProvider client={client}>
      <I18nextProvider i18n={i18n}>
        <AuthProvider>
          <ConfirmProvider>
            {children}
            <Toaster />
          </ConfirmProvider>
        </AuthProvider>
      </I18nextProvider>
    </QueryClientProvider>
  );
}
