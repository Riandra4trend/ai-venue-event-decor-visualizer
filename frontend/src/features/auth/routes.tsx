import { lazy } from 'react';
import type { FeatureRoute } from '@/app/types';

export const routes: FeatureRoute[] = [
  { path: '/login', Component: lazy(() => import('./pages/LoginPage')), layout: 'public' },
  { path: '/register', Component: lazy(() => import('./pages/RegisterPage')), layout: 'public' },
];
