/**
 * Type-level contract of `@/api/schema` (checked by `npm run typecheck`; the runtime part is trivial):
 * names exported in docs/openapi.json are typed exactly, names not exported yet resolve to `any`.
 */
import { describe, expect, expectTypeOf, it } from 'vitest';
import type { components, operations, paths, Schema } from './schema';

describe('@/api/schema', () => {
  it('types exported schemas exactly', () => {
    expectTypeOf<Schema<'JobOut'>>().toEqualTypeOf<components['schemas']['JobOut']>();
    expectTypeOf<Schema<'JobOut'>['status']>().toEqualTypeOf<components['schemas']['JobStatus']>();
    expectTypeOf<Schema<'JobOut'>['progress']>().toEqualTypeOf<number>();
    expectTypeOf<Schema<'AuthOut'>['memberships']>().toEqualTypeOf<Array<components['schemas']['MembershipOut']>>();
    expectTypeOf<Schema<'JobStatus'>>().toEqualTypeOf<'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'>();
    expectTypeOf<paths['/api/v1/jobs/{job_id}']['get']>().toEqualTypeOf<operations['get_job_status']>();
    expect(true).toBe(true);
  });

  it('falls back to any for names the backend has not exported yet', () => {
    expectTypeOf<Schema<'NotExportedYetOut'>>().toBeAny();
    expectTypeOf<components['schemas']['NotExportedYetOut']>().toBeAny();
    expectTypeOf<paths['/api/v1/not-yet']>().toBeAny();
    expect(true).toBe(true);
  });
});
