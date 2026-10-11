/**
 * Shared overlay mechanics for Modal/Drawer/ConfirmDialog:
 * - a layer stack so only the top-most overlay reacts to Escape/Tab,
 * - focus trap with initial focus + focus restore,
 * - reference-counted body scroll lock and `inert` app background.
 */
import { useCallback, useEffect, useLayoutEffect, useRef, type RefObject } from 'react';

const FOCUSABLE = [
  'a[href]',
  'area[href]',
  'button:not([disabled])',
  'input:not([disabled]):not([type="hidden"])',
  'select:not([disabled])',
  'textarea:not([disabled])',
  'iframe',
  'audio[controls]',
  'video[controls]',
  '[contenteditable]:not([contenteditable="false"])',
  '[tabindex]:not([tabindex="-1"])',
].join(',');

function isJsdom(): boolean {
  return typeof navigator !== 'undefined' && /jsdom/i.test(navigator.userAgent);
}

function isVisible(el: HTMLElement): boolean {
  const check = (el as HTMLElement & { checkVisibility?: () => boolean }).checkVisibility;
  if (typeof check === 'function') return check.call(el);
  if (isJsdom()) return true; // no layout engine in tests
  return el.offsetParent !== null || el.getClientRects().length > 0;
}

export function getFocusableElements(root: HTMLElement): HTMLElement[] {
  return Array.from(root.querySelectorAll<HTMLElement>(FOCUSABLE)).filter(
    (el) => !el.closest('[inert]') && el.getAttribute('aria-hidden') !== 'true' && isVisible(el),
  );
}

/* ------------------------------------------------------------------------------------------------ */
/* Layer stack                                                                                       */
/* ------------------------------------------------------------------------------------------------ */

const layers: symbol[] = [];

/** Registers an open overlay; returns a function telling whether it is currently the top layer. */
export function useLayer(open: boolean): () => boolean {
  const id = useRef<symbol>(Symbol('layer'));
  const isTop = useCallback(() => layers[layers.length - 1] === id.current, []);
  useLayoutEffect(() => {
    if (!open) return;
    const me = id.current;
    layers.push(me);
    return () => {
      const i = layers.lastIndexOf(me);
      if (i >= 0) layers.splice(i, 1);
    };
  }, [open]);
  return isTop;
}

export function openLayerCount(): number {
  return layers.length;
}

/* ------------------------------------------------------------------------------------------------ */
/* Scroll lock + inert background                                                                    */
/* ------------------------------------------------------------------------------------------------ */

let lockCount = 0;
let savedOverflow = '';
let savedPaddingRight = '';

function lockBody(): void {
  if (typeof document === 'undefined') return;
  if (lockCount === 0) {
    const body = document.body;
    const scrollbar = window.innerWidth - document.documentElement.clientWidth;
    savedOverflow = body.style.overflow;
    savedPaddingRight = body.style.paddingRight;
    body.style.overflow = 'hidden';
    if (scrollbar > 0) body.style.paddingRight = `${scrollbar}px`;
    document.getElementById('root')?.setAttribute('inert', '');
  }
  lockCount += 1;
}

function unlockBody(): void {
  if (typeof document === 'undefined' || lockCount === 0) return;
  lockCount -= 1;
  if (lockCount === 0) {
    document.body.style.overflow = savedOverflow;
    document.body.style.paddingRight = savedPaddingRight;
    document.getElementById('root')?.removeAttribute('inert');
  }
}

/** Locks page scroll and makes the app root inert while `active` (reference-counted). */
export function useModalBackground(active: boolean): void {
  useEffect(() => {
    if (!active) return;
    lockBody();
    return unlockBody;
  }, [active]);
}

/* ------------------------------------------------------------------------------------------------ */
/* Focus trap                                                                                        */
/* ------------------------------------------------------------------------------------------------ */

export interface FocusTrapOptions {
  initialFocusRef?: RefObject<HTMLElement | null>;
  /** Return focus to the previously focused element on close (default true). */
  restoreFocus?: boolean;
  isTop: () => boolean;
}

export function useFocusTrap(containerRef: RefObject<HTMLElement | null>, active: boolean, options: FocusTrapOptions): void {
  const optionsRef = useRef(options);
  useEffect(() => {
    optionsRef.current = options;
  });

  useEffect(() => {
    if (!active) return;
    const container = containerRef.current;
    if (!container) return;
    const previouslyFocused = document.activeElement as HTMLElement | null;

    const focusInitial = () => {
      const target =
        optionsRef.current.initialFocusRef?.current ??
        container.querySelector<HTMLElement>('[data-autofocus]') ??
        getFocusableElements(container)[0] ??
        container;
      if (target === container && !container.hasAttribute('tabindex')) container.setAttribute('tabindex', '-1');
      target.focus({ preventScroll: true });
    };
    const raf = typeof requestAnimationFrame !== 'undefined' ? requestAnimationFrame(focusInitial) : null;
    if (raf === null) focusInitial();

    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key !== 'Tab' || !optionsRef.current.isTop()) return;
      const items = getFocusableElements(container);
      if (!items.length) {
        e.preventDefault();
        container.focus();
        return;
      }
      const first = items[0]!;
      const last = items[items.length - 1]!;
      const current = document.activeElement as HTMLElement | null;
      if (e.shiftKey && (current === first || !container.contains(current))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (current === last || !container.contains(current))) {
        e.preventDefault();
        first.focus();
      }
    };
    const onFocusIn = (e: FocusEvent) => {
      if (!optionsRef.current.isTop()) return;
      const target = e.target as Node | null;
      if (target && !container.contains(target) && !(target instanceof Element && target.closest('[data-overlay-root]'))) {
        (getFocusableElements(container)[0] ?? container).focus({ preventScroll: true });
      }
    };
    document.addEventListener('keydown', onKeyDown, true);
    document.addEventListener('focusin', onFocusIn);
    return () => {
      if (raf !== null) cancelAnimationFrame(raf);
      document.removeEventListener('keydown', onKeyDown, true);
      document.removeEventListener('focusin', onFocusIn);
      if (optionsRef.current.restoreFocus !== false && previouslyFocused && document.contains(previouslyFocused)) {
        previouslyFocused.focus({ preventScroll: true });
      }
    };
  }, [active, containerRef]);
}

/** Calls `onEscape` when Escape is pressed and this overlay is the top layer. */
export function useEscape(active: boolean, isTop: () => boolean, onEscape: () => void): void {
  const handler = useRef(onEscape);
  useEffect(() => {
    handler.current = onEscape;
  });
  useEffect(() => {
    if (!active) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !e.defaultPrevented && isTop()) {
        e.preventDefault();
        handler.current();
      }
    };
    document.addEventListener('keydown', onKeyDown);
    return () => document.removeEventListener('keydown', onKeyDown);
  }, [active, isTop]);
}

/** Closes non-modal popups (menus, popovers) on outside pointer-down. */
export function useOutsideClick(
  refs: Array<RefObject<HTMLElement | null>>,
  active: boolean,
  onOutside: (event: PointerEvent) => void,
): void {
  const handler = useRef(onOutside);
  useEffect(() => {
    handler.current = onOutside;
  });
  useEffect(() => {
    if (!active) return;
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as Node | null;
      if (!target) return;
      if (refs.some((r) => r.current?.contains(target))) return;
      handler.current(e);
    };
    document.addEventListener('pointerdown', onPointerDown, true);
    return () => document.removeEventListener('pointerdown', onPointerDown, true);
    // `refs` is intentionally not a dependency: callers pass a new array literal every render.
  }, [active]);
}
