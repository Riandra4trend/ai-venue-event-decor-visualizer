# Foundation notes for feature work

Practical facts about the finished foundation (backend core, AI & imaging core, frontend shell) that every
feature package must know. `docs/ARCHITECTURE.md` remains the contract; this file records the exact helper
signatures, test fixtures and pitfalls found while building and auditing the foundation.

State at hand-off: backend 828 tests passing, frontend 345 tests passing, typecheck clean, build OK.

## Local environment
- The development backend port is **8100** (port 8000 is used by another project on this machine — never
  stop it). `PUBLIC_BASE_URL` defaults to `http://localhost:8100`; the Vite proxy targets it (override with
  `VITE_API_PROXY_TARGET`).
- When you start a server for a smoke test, use your own port (e.g. 8791+) and an isolated `DATA_DIR` in
  the session scratchpad, and stop it afterwards.
- Optional model files: `python -m app.scripts.download_models` (from `backend/`; `--from-dir` for offline)
  installs YuNet (face detection) and FSRCNN (×2 super-resolution) into `MODELS_DIR`. Tests never need them;
  without YuNet the privacy provider is `haar`.

## Test fixtures (`backend/tests/conftest.py`)
- `app` is created once per test session; `client` is a `TestClient` with the app's startup running;
  dependency overrides are cleared after each test.
- `db` is a separate session: call `db.commit()` before calling the API, and `db.expire_all()` to see changes
  the API made.
- `owner` and `other_org` are `Actor` objects with `.user_id`, `.org_id`, `.headers` (Authorization +
  `X-Org-Id`, a fresh dict each time) and `.with_org(id)`.
- `make_member(role="designer", *, email=None, full_name=None, org=None)` returns a signed-in `Actor`.
- Images: `jpeg_bytes(img=None, quality=90)`, `png_bytes(img=None)`;
  `synth_venue(width=1280, height=960, seed=0, variant="ballroom", return_camera=False, *, roll_deg=0.0)`
  → `(rgb, gt_masks[, info])`; `synth_item(kind="arch", size=768, seed=0, background="plain", *, return_info=False)`
  → `(rgb, alpha[, info])` (kinds: arch, flower_stand, centerpiece, backdrop_panel, chair; backgrounds: plain,
  gradient, cluttered; `return_info=True` adds real size, colours, materials, bbox). Results are cached per
  process and returned as copies. The default `synth_venue()` passes through `mask_people` unchanged.
- B1-dependent fixtures: `create_venue(actor, **fields)` → JSON of `POST /api/v1/venues`;
  `upload_photo(actor, venue_id, rgb=None, *, shot_type="general", area_label=None)` → JSON of
  `POST /api/v1/venues/{id}/photos` (multipart `file`, `shot_type`, `area_label`).
- Importable helpers: `from conftest import API, DEFAULT_PASSWORD, register_actor, login_actor, orm_venue,
  orm_photo, orm_event, orm_scene, orm_item`.
- Isolation: every test gets its own database copy and storage folder. Change settings with
  `monkeypatch.setenv(...)` + `reset_settings()`. Never call `monkeypatch.undo()` (it also undoes the isolation).

## Jobs
- `enqueue(db, type, payload, *, org_id, created_by=None, priority=100, max_attempts=None, entity=None,
  dedupe_key=None, run_after=None)` commits the caller's session. In tests (`JOBS_EAGER`) the job runs
  immediately, the job is returned refreshed, and every object in `db` is expired.
- Handlers: `app/jobs/handlers/<feature>.py`, `@job_handler("x.y") def h(ctx) -> dict`. `ctx` has `job_id`,
  `type`, `payload` (a copy), `org_id`, `attempt` (starts at 1), `max_attempts`, `is_last_attempt`, `log`,
  `with ctx.session() as db:`, `progress(f, msg=None)`, `is_cancelled()` / `check_cancelled()`.
- `JobFailure(code, message=None, details=None, *, params=None)` = permanent failure;
  `RetryableJobError(message, *, code=..., params=None)` = retry. A 4xx `AppError` raised in a handler fails
  the job permanently with its own code; 429/5xx `AppError`s are retried.
- Catch `LLMUnavailable` yourself and fall back to rules.

## Access helpers & versioning
- `get_venue_or_404(ctx, id, need="view"|"use"|"edit"|"owner")`, `get_photo_or_404(ctx, id, need)`: 404 for
  other organisations' rows, 403 `venue.access_denied` when the level is too low.
- `get_event_or_404`, `get_scene_or_404`, `get_item_or_404`, `get_asset_or_404` take `(ctx, id)` (also
  `(db, ctx, id)`).
- `create_version(db, scene, *, message, source, user_id=None, voter_id=None, comment_id=None)`,
  `restore_version(db, scene, number, *, user_id)`, `bump_revision(scene)`; the caller commits. Snapshots
  store the brief as `{id, structured}`.

## Storage
- `get_storage().url(key, ttl=None, download_name=None)`; API responses expose URLs, never raw keys.
- Build keys with `join_key(...)`; use `.absolute_url(...)` for PDFs and QR codes.

## Privacy
- `mask_people(rgb, *, provider=None)` → `(masked, report)`; store `report` as `VenuePhoto.privacy`. A
  `ProviderUnavailable` error means the image must NOT be stored.
- `make_safe_image(masked, report)` is the only way to get a `SafeImage` (its constructor always raises).
  On the Gemini free tier, images with detected people raise `LLMUnavailable("free_tier_people")`.
- Region edits must call both `check_instruction(text)` (raises `safety.people_edit`; also rejects removing
  people) and `ensure_region_allowed(mask, photo.privacy)`. Build negative prompts with
  `with_people_negative(neg)`.
- Tests always use the Haar detector, which finds false faces on petal patterns in synthetic venue seed 4.

## AI providers & Gemini
- `get_provider(kind)`; read `provider.result_meta()` (degraded flag etc.) in the same thread that called
  `get_provider`. Never define a class attribute named `degraded` on a provider.
- Call `enforce_commercial_license(model_id)` before loading/using a model. Wrap OpenCV model loading in
  `quiet_opencv()`.
- `get_gemini().generate_json(*, model="flash"|"lite"|<id>, system, prompt, schema=Model, images=(), tools=(),
  org=ctx.org, temperature=None)` raises `LLMUnavailable`; `generate_text(...)` similar.

## Imaging
- `recolor(rgb, mask, hex, strength=1.0, detail=1.0)`, `recolor_many(rgb, [(mask, hex, strength)], detail=1.0)`.
  If `imaging/recolor.py` changes, re-run `python -m app.scripts.export_recolor_vectors` (frontend parity).
- `apply_label(rgb, text="AI preview")`, `embed_provenance(bytes, fmt, meta)`.
- `load_upload(data, *, max_side)` — enforce the per-file `MAX_UPLOAD_MB` limit yourself.
- Geometry takes **pixel** coordinates (multiply normalized API points by width/height):
  `ground_point(u, v, cam)`, `object_pixel_height(height_m, v_base, cam)`,
  `zone_size(mask, label, cam, *, elevation_m=None, floor_mask=None, venue_dimensions=None)` (pass
  `elevation_m` for a backdrop standing on a stage; otherwise a 0.6 m stage is assumed with lower confidence),
  `calibrate_from_floor_distance` / `calibrate_from_vertical` raise `ValueError` (map to 422). Build cameras
  with `CameraModel.from_dict(photo.camera, w, h)`.

## Surprises
- Editing a JSON column in place raises `JsonMutationError` in tests (warning in development). Assign a new
  object (`obj.data = {**obj.data, "k": v}`) or call `flag_modified(obj, "data")`.
- FastAPI 0.142: `app.routes` holds lazily composed `_IncludedRouter` objects; inspect routes via `app.openapi()`.
- In endpoints that need login use `ctx.locale` (`Depends(get_locale)` declared before `ctx` ignores user/org
  preferences).
- Datetimes come back from the database timezone-aware (UTC); compare with `utcnow()`.
- `t(key, locale, /, **params)` — `key` and `locale` are positional-only.
- Enum values, labels and the permission matrix belong to the backend. After changing them run
  `python -m app.scripts.export_contract`; both test suites fail when they drift.
- Register every error code you raise in `app/i18n/<feature>.py` in **both** languages with the same
  `{placeholders}`; a contract test enforces this.
- `scene.revision_conflict` is already registered — raise `Conflict("scene.revision_conflict", details={"scene": ...})`.
- Share package (B7): use error codes containing `voter`, `session` or `pin` for stale share credentials; the
  frontend relies on this to clear them.
- Data model naming: the `Twin.metadata` column is reached through the attribute `Twin.meta`;
  `RefreshToken` has an extra `family_id`; there is an extra `Gone` (410) error class.
