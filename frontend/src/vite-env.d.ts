/// <reference types="vite/client" />

interface ImportMetaEnv {
  /** Base path of the REST API as seen by the browser. Defaults to `/api/v1`. */
  readonly VITE_API_BASE?: string;
  /** `1` serves the dev server over HTTPS (self-signed). Read by vite.config.ts only. */
  readonly VITE_HTTPS?: string;
  /** Lowest browser log level: `debug`, `info`, `warn` or `error` (default `info` in production builds, `debug` otherwise). */
  readonly VITE_LOG_LEVEL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}

/** Root package version, injected at build time by vite.config.ts. */
declare const __APP_VERSION__: string;
