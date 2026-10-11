/**
 * API types generated from `docs/openapi.json` (ARCHITECTURE §6):
 *
 *   import type { components, Schema } from '@/api/schema';
 *   type VenueOut = components['schemas']['VenueOut'];   // or: Schema<'VenueOut'>
 *
 * `openapi.gen.d.ts` is the raw openapi-typescript output — refresh it with `npm run gen:api` whenever the
 * backend re-exports `docs/openapi.json`; never edit it by hand. This wrapper keeps the import path stable
 * and makes the types *progressive*: every schema, path and operation present in the document is typed
 * exactly, while names the document does not define yet resolve to `any`. Feature code can therefore be
 * written against endpoints whose backend is still being built, and tightens automatically after the next
 * `gen:api`. `npm run check:api` lists every referenced name the document does not define (run it before
 * integration to catch stale or misspelled names).
 */
/* eslint-disable @typescript-eslint/no-explicit-any */
import type * as generated from './openapi.gen';

type GeneratedSchemas = generated.components['schemas'];
type GeneratedPaths = generated.paths;
type GeneratedOperations = generated.operations;

/** Every DTO of the API (exact when exported in docs/openapi.json, else `any`). */
export interface Schemas extends GeneratedSchemas {
  [name: string]: any;
}

/** Shorthand: `Schema<'JobOut'>` ≡ `components['schemas']['JobOut']`. */
export type Schema<Name extends string> = Schemas[Name];

export interface paths extends GeneratedPaths {
  [path: string]: any;
}

export interface operations extends GeneratedOperations {
  [operationId: string]: any;
}

export interface components {
  schemas: Schemas;
  responses: { [name: string]: any };
  parameters: { [name: string]: any };
  requestBodies: { [name: string]: any };
  headers: { [name: string]: any };
  pathItems: { [name: string]: any };
}

export type webhooks = generated.webhooks;
export type $defs = generated.$defs;
