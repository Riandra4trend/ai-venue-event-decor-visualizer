/// <reference types="vitest/config" />
/**
 * Vite configuration for the Decor Visualizer web app.
 *
 * - `@` resolves to `src/`.
 * - Dev server: port 5173 on all interfaces (phones on the LAN can reach it). `/api` (incl. WebSockets)
 *   and `/files` are proxied to the FastAPI backend (default http://localhost:8100, override with
 *   VITE_API_PROXY_TARGET).
 * - HTTPS (self-signed, needed for camera/WebXR on phones) only when VITE_HTTPS=1.
 * - Heavy 3D libraries (three, model-viewer + lit) are split into their own chunks so the shell
 *   never downloads them unless a 3D/AR page is opened. Vite 8 bundles with Rolldown, where
 *   `output.codeSplitting.groups` is the successor of Rollup's `manualChunks`.
 * - The version comes from the repository root (`package.json`, else `VERSION`, else this package) and is
 *   injected as `__APP_VERSION__`; builds also write it to `dist/health.json`.
 * - Source maps are generated but not referenced from the bundles (`hidden`), and `.assetsignore` keeps
 *   them out of the Cloudflare upload.
 */
import { readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath, URL } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import basicSsl from '@vitejs/plugin-basic-ssl';
import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv, type Plugin, type ProxyOptions } from 'vite';

const VERSION_SOURCES = ['../package.json', '../VERSION', './package.json'] as const;
const FALLBACK_VERSION = '0.0.0';
const HEALTH_FILE = 'health.json';
const HEALTH_STATUS_OK = 'ok';
const WEB_SERVICE = 'decor-web';

const readVersion = (relativePath: string): string | null => {
  try {
    const text = readFileSync(fileURLToPath(new URL(relativePath, import.meta.url)), 'utf8');
    const version = relativePath.endsWith('.json') ? (JSON.parse(text) as { version?: unknown }).version : text;
    return typeof version === 'string' && version.trim() ? version.trim() : null;
  } catch {
    return null;
  }
};

const resolveAppVersion = (): string =>
  VERSION_SOURCES.map(readVersion).find((version): version is string => version !== null) ?? FALLBACK_VERSION;

const healthFile = (version: string): Plugin => ({
  name: 'decor-health-file',
  apply: 'build',
  writeBundle: (options): void => {
    const body = { status: HEALTH_STATUS_OK, service: WEB_SERVICE, version };
    writeFileSync(join(options.dir ?? 'dist', HEALTH_FILE), `${JSON.stringify(body)}\n`);
  },
});

export default defineConfig(({ mode }) => {
  const rootDir = fileURLToPath(new URL('.', import.meta.url));
  const env = loadEnv(mode, rootDir, '');
  const useHttps = env.VITE_HTTPS === '1' || env.VITE_HTTPS === 'true';
  const target = env.VITE_API_PROXY_TARGET || 'http://localhost:8100';
  const appVersion = resolveAppVersion();

  const proxy: Record<string, ProxyOptions> = {
    '/api': { target, changeOrigin: true, ws: true },
    '/files': { target, changeOrigin: true },
  };

  return {
    plugins: [react(), tailwindcss(), healthFile(appVersion), ...(useHttps ? [basicSsl()] : [])],
    define: {
      __APP_VERSION__: JSON.stringify(appVersion),
    },
    resolve: {
      alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
    },
    server: {
      port: 5173,
      strictPort: true,
      host: true,
      proxy,
    },
    preview: {
      port: 4173,
      host: true,
      proxy,
    },
    build: {
      target: 'es2022',
      sourcemap: 'hidden',
      chunkSizeWarningLimit: 1200,
      rolldownOptions: {
        output: {
          codeSplitting: {
            groups: [
              { name: 'three', test: /[\\/]node_modules[\\/]three[\\/]/, priority: 30 },
              {
                name: 'model-viewer',
                test: /[\\/]node_modules[\\/](@google[\\/]model-viewer|@monogrid[\\/]gainmap-js|lit|lit-html|lit-element|@lit|@lit-labs)[\\/]/,
                priority: 30,
              },
              {
                name: 'react-vendor',
                test: /[\\/]node_modules[\\/](react|react-dom|scheduler|react-router|@tanstack[\\/]react-query|@tanstack[\\/]query-core)[\\/]/,
                priority: 20,
              },
            ],
          },
        },
      },
    },
    test: {
      environment: 'jsdom',
      setupFiles: ['./src/test/setup.ts'],
      include: ['src/**/*.test.{ts,tsx}', 'worker/**/*.test.ts'],
      css: false,
      restoreMocks: true,
      unstubGlobals: true,
      // Component tests drive real React renders in jsdom; leave headroom on slow / busy machines.
      testTimeout: 15_000,
    },
  };
});
