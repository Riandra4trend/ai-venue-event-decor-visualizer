/**
 * Device & capability detection (SSR/test safe: every check returns false when APIs are missing).
 *
 * Prefer capability checks (`supportsWebXR`, `hasWebGL2`, `supportsCameraAccess`) over UA sniffing; the
 * UA helpers exist for platform-specific UX such as the iPhone AR path (no handheld WebXR in Safari →
 * marker tracking + AR Quick Look, PRD §K).
 */

function userAgent(): string {
  return typeof navigator !== 'undefined' ? navigator.userAgent || '' : '';
}

/** iPhone, iPod or iPad (incl. iPadOS 13+, which reports a Mac user agent). */
export function isIOS(): boolean {
  if (typeof navigator === 'undefined') return false;
  const ua = userAgent();
  if (/iPad|iPhone|iPod/.test(ua)) return true;
  return /Macintosh/.test(ua) && (navigator.maxTouchPoints ?? 0) > 1;
}

export function isAndroid(): boolean {
  return /Android/i.test(userAgent());
}

export function isMobile(): boolean {
  return isIOS() || isAndroid() || /Mobi/i.test(userAgent());
}

/** Apple Safari (desktop or iOS), excluding other browsers that embed "Safari" in their UA. */
export function isSafari(): boolean {
  const ua = userAgent();
  return /Safari\//.test(ua) && !/(Chrome|Chromium|CriOS|FxiOS|EdgiOS|EdgA|Edg\/|OPR|OPiOS|SamsungBrowser|Android)/.test(ua);
}

/** All iOS browsers use WebKit and share Safari's WebXR/camera limitations. */
export function isWebKitMobile(): boolean {
  return isIOS();
}

export function isTouchDevice(): boolean {
  if (typeof window === 'undefined') return false;
  return 'ontouchstart' in window || (typeof navigator !== 'undefined' && (navigator.maxTouchPoints ?? 0) > 0);
}

export function isSecureContext(): boolean {
  return typeof window !== 'undefined' && window.isSecureContext === true;
}

let webgl2Cache: boolean | null = null;

/** Whether a WebGL2 context can be created (cached after the first call). */
export function hasWebGL2(): boolean {
  if (webgl2Cache !== null) return webgl2Cache;
  if (typeof document === 'undefined') return false;
  try {
    const canvas = document.createElement('canvas');
    const gl = canvas.getContext('webgl2');
    webgl2Cache = !!gl;
    gl?.getExtension('WEBGL_lose_context')?.loseContext();
  } catch {
    webgl2Cache = false;
  }
  return webgl2Cache;
}

/** Camera access needs `getUserMedia` and a secure context (HTTPS or localhost). */
export function supportsCameraAccess(): boolean {
  if (typeof navigator === 'undefined') return false;
  return !!navigator.mediaDevices?.getUserMedia && isSecureContext();
}

export type XRSessionModeName = 'immersive-ar' | 'immersive-vr' | 'inline';

interface MinimalXRSystem {
  isSessionSupported(mode: XRSessionModeName): Promise<boolean>;
}

/**
 * Asks the browser whether a WebXR session mode is supported (Android Chrome → `immersive-ar`; Quest /
 * Vision Pro → `immersive-vr`). Resolves false on errors, insecure contexts or after `timeoutMs`.
 */
export async function supportsWebXR(mode: XRSessionModeName = 'immersive-ar', timeoutMs = 3000): Promise<boolean> {
  if (typeof navigator === 'undefined' || !isSecureContext()) return false;
  const xr = (navigator as Navigator & { xr?: MinimalXRSystem }).xr;
  if (!xr || typeof xr.isSessionSupported !== 'function') return false;
  let timer: ReturnType<typeof setTimeout> | undefined;
  try {
    const timeout = new Promise<boolean>((resolve) => {
      timer = setTimeout(() => resolve(false), timeoutMs);
    });
    return await Promise.race([xr.isSessionSupported(mode).then(Boolean), timeout]);
  } catch {
    return false;
  } finally {
    if (timer) clearTimeout(timer);
  }
}

/** iOS AR Quick Look (`<a rel="ar" href="model.usdz">`). */
export function supportsARQuickLook(): boolean {
  if (typeof document === 'undefined') return false;
  try {
    const a = document.createElement('a');
    return !!a.relList?.supports?.('ar');
  } catch {
    return false;
  }
}

export function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  return window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

/** Launched as an installed PWA / home-screen app. */
export function isStandalone(): boolean {
  if (typeof window === 'undefined') return false;
  const iosStandalone = (navigator as Navigator & { standalone?: boolean }).standalone === true;
  return iosStandalone || (typeof window.matchMedia === 'function' && window.matchMedia('(display-mode: standalone)').matches);
}

export function devicePixelRatio(): number {
  return typeof window !== 'undefined' && window.devicePixelRatio > 0 ? window.devicePixelRatio : 1;
}
