import { type ReactNode } from 'react';
import { createPortal } from 'react-dom';

/** Renders children into `document.body` (outside the inert app root used by modals). */
export function Portal({ children }: { children: ReactNode }) {
  if (typeof document === 'undefined') return null;
  return createPortal(children, document.body);
}
