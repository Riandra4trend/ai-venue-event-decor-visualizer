import { useRef, type ReactNode, type RefObject } from 'react';
import { cn } from '@/lib/cn';
import { Portal } from '../Portal';
import { useEscape, useFocusTrap, useLayer, useModalBackground } from './overlay';

export interface DialogShellProps {
  onClose: () => void;
  /** Escape / overlay click close the dialog (default true). */
  dismissible?: boolean;
  initialFocusRef?: RefObject<HTMLElement | null>;
  role?: 'dialog' | 'alertdialog';
  labelledBy?: string;
  describedBy?: string;
  ariaLabel?: string;
  containerClassName?: string;
  panelClassName?: string;
  children: ReactNode;
}

/**
 * Modal mechanics shared by Modal, Drawer and ConfirmDialog: portal, overlay, focus trap + restore,
 * Escape (top-most layer only), scroll lock and inert background. Mount it only while open.
 */
export function DialogShell({
  onClose,
  dismissible = true,
  initialFocusRef,
  role = 'dialog',
  labelledBy,
  describedBy,
  ariaLabel,
  containerClassName,
  panelClassName,
  children,
}: DialogShellProps) {
  const panelRef = useRef<HTMLDivElement>(null);
  const isTop = useLayer(true);
  useModalBackground(true);
  useFocusTrap(panelRef, true, { initialFocusRef, isTop });
  useEscape(dismissible, isTop, onClose);
  const downOnOverlay = useRef(false);

  return (
    <Portal>
      <div
        data-overlay-root=""
        className={cn('fixed inset-0 z-50 flex', containerClassName)}
        onPointerDown={(e) => {
          downOnOverlay.current = e.target === e.currentTarget;
        }}
        onClick={(e) => {
          // Close only when both press and release happen on the backdrop (not after a text-selection drag).
          if (dismissible && downOnOverlay.current && e.target === e.currentTarget) onClose();
          downOnOverlay.current = false;
        }}
      >
        <div className="pointer-events-none fixed inset-0 animate-fade-in bg-overlay" aria-hidden="true" />
        <div
          ref={panelRef}
          role={role}
          aria-modal="true"
          aria-labelledby={labelledBy}
          aria-describedby={describedBy}
          aria-label={ariaLabel}
          className={cn('relative flex flex-col bg-surface shadow-xl outline-none', panelClassName)}
        >
          {children}
        </div>
      </div>
    </Portal>
  );
}
