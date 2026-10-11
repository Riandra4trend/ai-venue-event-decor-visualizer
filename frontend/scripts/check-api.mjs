/**
 * Lists API type references the OpenAPI document does not define (yet).
 *
 * `src/api/schema.d.ts` resolves unknown schema / path / operation names to `any`, so feature code can be
 * written while the backend is still in progress. Run this before integration (after the backend has
 * re-exported docs/openapi.json and `npm run gen:api` refreshed the types) to find stale or misspelled names:
 *
 *   npm run check:api            → report; exit code 1 when a referenced name is missing
 *   npm run check:api -- --json  → machine-readable report
 *
 * Recognised references (single or double quotes):
 *   components['schemas']['X']   Schema<'X'>   Schemas['X']   paths['/api/v1/…']   operations['opId']
 */
import { readdirSync, readFileSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const frontendDir = fileURLToPath(new URL('..', import.meta.url));
const srcDir = join(frontendDir, 'src');
const specPath = join(frontendDir, '..', 'docs', 'openapi.json');
const asJson = process.argv.includes('--json');

let spec;
try {
  spec = JSON.parse(readFileSync(specPath, 'utf8'));
} catch (err) {
  console.error(`check:api: cannot read ${specPath}: ${err instanceof Error ? err.message : err}`);
  console.error('Export it first: cd backend && .venv/Scripts/python -m app.scripts.export_openapi');
  process.exit(2);
}

const known = {
  schema: new Set(Object.keys(spec.components?.schemas ?? {})),
  path: new Set(Object.keys(spec.paths ?? {})),
  operation: new Set(
    Object.values(spec.paths ?? {}).flatMap((item) =>
      Object.values(item ?? {})
        .map((op) => (op && typeof op === 'object' ? op.operationId : undefined))
        .filter((id) => typeof id === 'string'),
    ),
  ),
};

const q = `['"]([^'"]+)['"]`;
const patterns = [
  { kind: 'schema', re: new RegExp(String.raw`components\[\s*['"]schemas['"]\s*\]\[\s*${q}\s*\]`, 'g') },
  { kind: 'schema', re: new RegExp(String.raw`\bSchemas\[\s*${q}\s*\]`, 'g') },
  { kind: 'schema', re: new RegExp(String.raw`\bSchema<\s*${q}\s*>`, 'g') },
  { kind: 'path', re: new RegExp(String.raw`\bpaths\[\s*${q}\s*\]`, 'g') },
  { kind: 'operation', re: new RegExp(String.raw`\boperations\[\s*${q}\s*\]`, 'g') },
];

/** Generated/wrapper type files and the wrapper's own type test (which uses unknown names on purpose). */
const SKIP = new Set([
  join(srcDir, 'api', 'openapi.gen.d.ts'),
  join(srcDir, 'api', 'schema.d.ts'),
  join(srcDir, 'api', 'schema.test.ts'),
]);

function* walk(dir) {
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) yield* walk(full);
    else if (/\.(ts|tsx)$/.test(name) && !SKIP.has(full)) yield full;
  }
}

const missing = [];
let references = 0;
for (const file of walk(srcDir)) {
  const lines = readFileSync(file, 'utf8').split(/\r?\n/);
  lines.forEach((line, i) => {
    if (/^\s*(\/\/|\/\*|\*)/.test(line)) return; // documentation examples in comments
    for (const { kind, re } of patterns) {
      re.lastIndex = 0;
      for (const m of line.matchAll(re)) {
        references += 1;
        if (!known[kind].has(m[1])) {
          missing.push({ kind, name: m[1], file: relative(frontendDir, file).split(sep).join('/'), line: i + 1 });
        }
      }
    }
  });
}

if (asJson) {
  console.log(JSON.stringify({ spec: relative(frontendDir, specPath), references, missing }, null, 2));
} else if (!missing.length) {
  console.log(`check:api: all ${references} API type reference(s) exist in docs/openapi.json.`);
} else {
  console.log(`check:api: ${missing.length} of ${references} API type reference(s) are not in docs/openapi.json (they are typed as \`any\`):`);
  for (const m of missing) console.log(`  ${m.file}:${m.line}  ${m.kind} "${m.name}"`);
  console.log('Fix the name, or re-export the backend OpenAPI document and run `npm run gen:api`.');
}
process.exit(missing.length ? 1 : 0);
