/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Base path of the REST API as seen by the browser. Defaults to `/api/v1`. */
  readonly VITE_API_BASE?: string;
  /** `1` serves the dev server over HTTPS (self-signed). Read by vite.config.ts only. */
  readonly VITE_HTTPS?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
