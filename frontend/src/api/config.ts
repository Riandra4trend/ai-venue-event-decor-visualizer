/** Base path of the versioned REST API as seen by the browser (proxied to the backend in dev). */
export const API_BASE: string = (import.meta.env.VITE_API_BASE || '/api/v1').replace(/\/+$/, '');

/** Default timeout for JSON requests (uploads have none unless requested). */
export const DEFAULT_TIMEOUT_MS = 60_000;
