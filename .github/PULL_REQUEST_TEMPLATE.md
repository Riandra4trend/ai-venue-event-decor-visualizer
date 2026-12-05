## Type

<!-- one: new feat | refactor | fix | chore -->

- [ ] New feature / Refactor / Bug fix / Chore

## Summary

<!-- One short paragraph: what this PR does and why. Keep it concise; this is what appears in reports. -->

## Changelog

<!-- Human-readable, one verb-leading bullet per line. No implementation detail. For reporting. -->

- Added ...
- Refactored ...
- Fixed ...

## Migration / Env

<!-- Schema, env vars, or infra changes required. Write "None" if not applicable. -->

- [ ] Database schema change
  - [ ] It only adds new tables, because `init_db` creates missing tables and never alters an existing one (see [the database section of the deployment guide](../docs/DEPLOYMENT.md#database))
- [ ] New or renamed env vars (documented in `backend/.env.example` and `docs/DEPLOYMENT.md`)
- [ ] Infra / config change
- [ ] None

Notes: ...

## Breaking Changes / Feature Impact

<!-- Behavior that changes for existing users/callers, or a new capability unlocked. Write "None" if not applicable. -->

- None

## Version

<!-- Every PR bumps the root package.json version: patch for fix/chore/docs, minor for feature/refactor, major for breaking. It is the version /api/health reports. -->

- [ ] Root `package.json` version bumped: `0.0.0` -> `0.0.0`

## Verification

- [ ] Backend tests pass: `make test-backend`
- [ ] Frontend typecheck passes: `make typecheck`
- [ ] Frontend tests pass: `make test-web`
- [ ] Frontend production build passes: `make build`
- [ ] No em dashes: `make dashes`

## Follow-up

<!-- Anything intentionally out of scope. Write "None" if not applicable. -->
