/** Path helpers shared by the shell (layouts, status pages, error boundary). */

/** `/s/<token>/…` → `/s/<token>`; null outside client share links. */
export function shareRootPath(pathname: string): string | null {
  return /^\/s\/[^/]+/.exec(pathname)?.[0] ?? null;
}

/**
 * Where "home" is for the page at `pathname`: the share page itself for client share links (clients have
 * no account, so `/` would send them to the vendor login), otherwise the app home.
 */
export function homePathFor(pathname: string): string {
  return shareRootPath(pathname) ?? '/';
}
