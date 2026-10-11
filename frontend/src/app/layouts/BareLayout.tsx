/**
 * Full-screen shell for immersive pages (AR camera, 3D viewer, live recolor): no chrome, dynamic viewport
 * height, and a floating connectivity notice. Auth is applied per route by the router (`/s/*` is public).
 */
import { type ReactNode } from 'react';
import { Outlet } from 'react-router';
import { OfflineBanner } from '../OfflineBanner';

export function BareLayout({ children }: { children?: ReactNode }) {
  return (
    <div className="relative h-dvh w-full overflow-hidden bg-surface-inverse text-fg-inverse">
      <OfflineBanner floating />
      <main id="main" className="h-full w-full">
        {children ?? <Outlet />}
      </main>
    </div>
  );
}

export default BareLayout;
