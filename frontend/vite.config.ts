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
 */
import { fileURLToPath, URL } from 'node:url';
import tailwindcss from '@tailwindcss/vite';
import basicSsl from '@vitejs/plugin-basic-ssl';
import react from '@vitejs/plugin-react';
import { defineConfig, loadEnv, type ProxyOptions } from 'vite';

export default defineConfig(({ mode }) => {
  const rootDir = fileURLToPath(new URL('.', import.meta.url));
  const env = loadEnv(mode, rootDir, '');
  const useHttps = env.VITE_HTTPS === '1' || env.VITE_HTTPS === 'true';
  const target = env.VITE_API_PROXY_TARGET || 'http://localhost:8100';

  const proxy: Record<string, ProxyOptions> = {
    '/api': { target, changeOrigin: true, ws: true },
    '/files': { target, changeOrigin: true },
  };

  return {
    plugins: [react(), tailwindcss(), ...(useHttps ? [basicSsl()] : [])],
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
      sourcemap: true,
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
      include: ['src/**/*.test.{ts,tsx}'],
      css: false,
      restoreMocks: true,
      unstubGlobals: true,
      // Component tests drive real React renders in jsdom; leave headroom on slow / busy machines.
      testTimeout: 15_000,
    },
  };
});
