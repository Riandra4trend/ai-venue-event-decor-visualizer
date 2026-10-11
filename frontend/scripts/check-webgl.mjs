/**
 * Verifies the WebGL2 recolor renderer against the CPU reference in a real (headless) Chromium.
 *
 *   npm run check:webgl            → exit 0 when every case is within ±2/255 (ARCHITECTURE §2.12)
 *   CHROME_PATH=/path/to/chrome npm run check:webgl
 *
 * Starts a Vite dev server on a free port (5190+), loads scripts/webgl-recolor-check.html in headless
 * Chrome/Edge (SwiftShader when no GPU is available) and prints the comparison. jsdom has no WebGL, so this
 * is the only automated check of the GLSL path; run it after touching src/lib/recolor.
 */
import { spawn } from 'node:child_process';
import { existsSync, mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';

const root = fileURLToPath(new URL('..', import.meta.url));

const candidates = [
  process.env.CHROME_PATH,
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
  'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
].filter(Boolean);
const browser = candidates.find((p) => existsSync(p));
if (!browser) {
  console.error('check:webgl: no Chrome/Edge found — set CHROME_PATH.');
  process.exit(2);
}

const server = await createServer({
  root,
  configFile: join(root, 'vite.config.ts'),
  logLevel: 'error',
  server: { port: 5190, strictPort: false, host: '127.0.0.1', hmr: false },
});
await server.listen();
const base = server.resolvedUrls?.local?.[0] ?? 'http://127.0.0.1:5190/';
const url = new URL('scripts/webgl-recolor-check.html', base).href;
const profile = mkdtempSync(join(tmpdir(), 'dv-webgl-'));

function run(args) {
  return new Promise((resolve) => {
    const child = spawn(browser, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    child.stdout.on('data', (d) => (stdout += d));
    child.stderr.on('data', () => undefined);
    const timer = setTimeout(() => child.kill(), 60_000);
    child.on('close', () => {
      clearTimeout(timer);
      resolve(stdout);
    });
  });
}

let exitCode = 1;
try {
  const dom = await run([
    '--headless=new',
    '--no-first-run',
    '--no-default-browser-check',
    '--use-angle=swiftshader',
    '--enable-unsafe-swiftshader',
    '--ignore-gpu-blocklist',
    `--user-data-dir=${profile}`,
    '--virtual-time-budget=20000',
    '--dump-dom',
    url,
  ]);
  const match = /<pre id="result">([\s\S]*?)<\/pre>/.exec(dom);
  const text = match ? match[1].replace(/&quot;/g, '"').replace(/&amp;/g, '&').replace(/&lt;/g, '<').replace(/&gt;/g, '>') : '';
  let result = null;
  try {
    result = JSON.parse(text);
  } catch {
    console.error(`check:webgl: no result from ${url}\n${dom.slice(0, 2000)}`);
  }
  if (result) {
    console.log(JSON.stringify(result, null, 2));
    console.log(result.ok ? 'check:webgl: PASS — WebGL2 output matches the CPU reference.' : 'check:webgl: FAIL');
    exitCode = result.ok ? 0 : 1;
  }
} finally {
  await server.close();
  try {
    rmSync(profile, { recursive: true, force: true });
  } catch {
    /* the browser may still hold files for a moment */
  }
}
process.exit(exitCode);
