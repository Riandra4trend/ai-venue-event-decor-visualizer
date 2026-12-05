# Decor Visualizer: Architecture & Contracts (source of truth)

This document is the binding contract for everyone (human or agent) building this repository.
Requirement IDs (DV-FR-xx) refer to `docs/PRD.md`. When this document and your intuition disagree,
follow this document; when it is silent, follow the nearest existing code.

---------------------------------------------------------------------------------------------------

## 0. Ground rules (read first)

1. **Platform**: Windows 11. The project path contains spaces and an ampersand:
   `C:\Users\riand\Project\AI\AI Venue & Event Decor Visualizer`. Always quote paths.
   Prefer the Bash tool (Git Bash, POSIX syntax): `cd "/c/Users/riand/Project/AI/AI Venue & Event Decor Visualizer"`.
2. **Python**: 3.14, virtualenv at `backend/.venv`. Run Python as `backend/.venv/Scripts/python` (from repo root)
   or `.venv/Scripts/python` (from `backend/`). Tests: `cd backend && .venv/Scripts/python -m pytest tests/test_x.py -q`.
   Installed: fastapi 0.142 (Starlette 1.7: use `lifespan`, never `@app.on_event`), SQLAlchemy 2.1, pydantic 2.13,
   pydantic-settings, numpy 2.5, opencv-contrib-python-headless 5.0 (cv2: aruco, ximgproc, dnn_superres, FaceDetectorYN),
   scikit-image 0.26, scipy, pillow 12, pillow-heif, reportlab 5, qrcode, httpx, google-genai 2.x, websockets,
   trimesh, onnxruntime, c2pa-python, psycopg 3, diffusers 0.40 (no torch installed), pytest 9, PyJWT, argon2-cffi,
   python-multipart, email-validator, alembic.
3. **Node**: v24, npm 11. **npm `.bin` shims are BROKEN in this path** (cmd splits on `&`). In `package.json`
   scripts always call the JS entry with node, e.g. `node node_modules/vite/bin/vite.js`,
   `node node_modules/typescript/bin/tsc`, `node node_modules/vitest/vitest.mjs`. Never use `npx`.
   Typecheck from `frontend/`: `node node_modules/typescript/bin/tsc --noEmit -p tsconfig.app.json`.
4. **No package installs during parallel feature phases.** Foundation installs everything listed here. If you truly need a
   new dependency, implement without it (stdlib / existing libs) and report it in your final summary.
5. **File ownership**: create/modify only files you own (see §11). Foundation-owned files are read-only for feature
   work, except a *minimal, surgical* fix of a genuine bug; report every such edit in your summary.
6. **Completeness**: P0 requirements must be fully implemented: no TODO stubs, no fake data, no "coming soon" for P0.
   Assigned P1 items must work. P2 items are optional unless assigned. Every AI capability must have a deterministic
   CPU fallback so the whole app works with no GPU and no Gemini key.
7. **Bilingual**: every user-facing string exists in English (`en`) and Indonesian (`id`). Default locale `id`.
8. **Money** is integer IDR (`int`), never float. Format `Rp 12.500.000` (dot thousands separator).
9. **Privacy**: never persist or send to any external service an image that has not passed people/face masking
   (§5.10). Prices/quantities/availability are computed by code, never by an LLM.

---------------------------------------------------------------------------------------------------

## 1. Repository layout

```
README.md
docs/            PRD.md, ARCHITECTURE.md, FOUNDATION_NOTES.md, openapi.json (generated), DEPLOYMENT.md, operations/
backend/
  pyproject.toml            # pytest config (testpaths=tests), tool config
  requirements.txt          # runtime deps (CPU)
  requirements-dev.txt      # pytest etc.
  requirements-gpu.txt      # torch, diffusers, transformers, accelerate (optional, for in-process GPU)
  .env.example
  Dockerfile, .dockerignore # one image for the API, the job worker and init-db (docs/DEPLOYMENT.md)
  alembic.ini, alembic/     # migrations (planned, not present yet: docs/DEPLOYMENT.md, "Database")
  app/
    main.py                 # create_app(); app = create_app()
    core/                   # config, errors, security, deps, permissions, enums, i18n, ratelimit, audit, ids, timeutil, hooks, logging
    db/                     # base.py, session.py, models/{core,venue,theme,catalog,event,preview,share,quote}.py
    schemas/                # pydantic models; common.py (foundation) + one module per feature
    api/routers/            # one module per feature, each exports `router`; auto-included
    services/               # business logic; foundation: access.py, versioning.py, catalog_query.py, privacy.py
    storage/                # base.py, local.py, s3.py, __init__.py (get_storage)
    jobs/                   # queue.py, worker.py, registry.py, handlers/ (auto-discovered)
    ai/                     # base.py, registry.py, licenses.py, gpu_client.py, gemini/, privacy/, + feature subpackages
    imaging/                # io.py, color.py, recolor.py, label.py, geometry.py, masks.py
    i18n/                   # python message modules (auto-registered)
    scripts/                # export_openapi.py, seed_demo.py, create_user.py
  tests/                    # conftest.py + synth.py (foundation), test_<feature>.py
gpu_server/                 # optional FastAPI GPU inference service (diffusers, SAM3, TRELLIS.2, Real-ESRGAN, SigLIP2), not in this repository yet
frontend/
  package.json, vite.config.ts, tsconfig*.json, index.html, public/
  src/
    main.tsx
    app/                    # App.tsx, router.tsx, layouts/, providers.tsx, types.ts, featureRegistry.ts
    api/                    # client.ts, errors.ts, schema.d.ts (generated from docs/openapi.json)
    components/ui/          # design-system components
    components/media/       # AIImage, BeforeAfter, ImagePins, ZoomableImage, MaskCanvas primitives
    lib/                    # color.ts, recolor/, format.ts, permissions.ts, jobs.ts, upload.ts, image.ts, device.ts
    i18n/                   # index.ts, locales/{en,id}/<namespace>.json
    features/<feature>/     # routes.tsx, pages/, components/, api.ts, hooks.ts
  wrangler.jsonc, worker/   # Cloudflare Worker: serves dist/, forwards /api and /files (docs/DEPLOYMENT.md)
docker-compose.yml          # production-like local stack: postgres, init-db, api, worker
docker-compose.prod.yml     # DigitalOcean host: init-db, api, worker, cloudflared
Makefile                    # every command, listed by `make help`
package.json                # the version, the single source of truth
AGENTS.md, CLAUDE.md        # rules for contributors and agents
```

---------------------------------------------------------------------------------------------------

## 2. Backend conventions

### 2.1 Settings: `app/core/config.py`
`pydantic_settings.BaseSettings` (env file `backend/.env`, case-insensitive, no prefix). `get_settings()` is cached;
`reset_settings()` clears the cache (tests). Fields (name: type = default):

| Field | Default | Notes |
|---|---|---|
| ENV | `development` | `development` \| `test` \| `production` |
| DATABASE_URL | `sqlite:///./data/app.db` | relative to `backend/`; Postgres: `postgresql+psycopg://...` |
| DATA_DIR | `./data` | |
| STORAGE_BACKEND | `local` | `local` \| `s3` |
| STORAGE_DIR | `./data/storage` | |
| S3_BUCKET, S3_REGION, S3_ENDPOINT_URL, S3_ACCESS_KEY, S3_SECRET_KEY | none | optional (boto3 not installed → s3 backend raises clear error) |
| SECRET_KEY | none | required in production; in dev/test auto-generated and persisted to `DATA_DIR/secret.key` |
| ACCESS_TOKEN_TTL_MIN | 720 | |
| REFRESH_TOKEN_TTL_DAYS | 30 | |
| SIGNED_URL_TTL_SEC | 3600 | |
| FILES_URL_PREFIX | `/files` | signed file URLs are relative: `/files/<key>?exp=..&sig=..` |
| PUBLIC_BASE_URL | `http://localhost:8100` | absolute backend URL (PDFs, QR) |
| FRONTEND_BASE_URL | `http://localhost:5173` | share links, QR codes |
| CORS_ORIGINS | `["http://localhost:5173","https://localhost:5173"]` | |
| TRUSTED_PROXY_IPS | `[]` | IPs or CIDR ranges (`*` for any) whose `CF-Connecting-IP` header names the client; the image trusts the private ranges |
| JOBS_EAGER | false | true in tests: `enqueue` executes inline |
| WORKER_IN_PROCESS | true | dev: start worker threads inside the API process |
| WORKER_CONCURRENCY | 2 | |
| JOB_STALE_SEC | 120 | running jobs without heartbeat are requeued |
| JOB_MAX_ATTEMPTS | 3 | |
| MAX_UPLOAD_MB | 25 | |
| MAX_IMAGE_SIDE | 2048 | stored venue photos are resized to this max side |
| PREVIEW_SIZE | 1024 | long side of generated previews (1024–2048) |
| GEMINI_API_KEY | "" | empty → all Gemini features use rule-based fallbacks |
| GEMINI_MODEL_FLASH | `gemini-3.8-flash` | |
| GEMINI_MODEL_LITE | `gemini-3.5-flash-lite` | |
| GEMINI_TIER | `free` | `free` \| `paid` (free tier: content may be used by Google → privacy rules §5.10) |
| GEMINI_TIMEOUT_SEC | 30 | |
| AI_SEGMENTATION, AI_DEPTH, AI_EDIT, AI_UPSCALE, AI_PRIVACY, AI_CUTOUT, AI_MODEL3D, AI_QUALITY | `auto` | provider name or `auto` |
| GPU_SERVER_URL | "" | e.g. `http://gpu-host:9000`; empty → no remote GPU |
| GPU_SERVER_TOKEN | "" | |
| GPU_TIMEOUT_SEC | 120 | |
| MODELS_DIR | `./data/models` | optional local model files (YuNet onnx, FSRCNN, depth onnx) |
| ALLOW_NONCOMMERCIAL_MODELS | false | license register enforcement (§2.9) |
| STRUCTURE_SSIM_MIN | 0.80 | structure check (§5.7) |
| STRUCTURE_EDGE_F1_MIN | 0.55 | |
| STRUCTURE_MAX_RETRIES | 2 | |
| PRIVACY_BLUR_PERSONS | true | blur whole detected persons, not only faces |
| RATE_LIMIT_PUBLIC_PER_MIN | 120 | per IP per share token |
| RATE_LIMIT_LOGIN_PER_MIN | 10 | per IP |
| DEFAULT_LOCALE | `id` | |
| DEFAULT_TIMEZONE | `Asia/Jakarta` | |
| DEFAULT_TAX_RATE_BP | 1100 | 11.00 % PPN (basis points) |
| C2PA_CERT_PATH, C2PA_KEY_PATH | "" | optional; when set, exports are C2PA-signed |
| LOG_LEVEL | `""` | empty: `INFO` in production, `DEBUG` elsewhere |
| LOG_FORMAT | `""` | `json` \| `text`; empty: `json` in production, `text` elsewhere (docs/operations/logging.md) |

### 2.2 Database
* SQLAlchemy 2.x typed ORM (`DeclarativeBase`, `Mapped`, `mapped_column`). Engine from `DATABASE_URL`.
  SQLite: `check_same_thread=False`, pragmas `journal_mode=WAL`, `foreign_keys=ON`, `busy_timeout=30000`.
* `SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)`.
  FastAPI dependency `get_db()` yields a session, rolls back on exception, always closes. Routers/services call
  `db.commit()` explicitly. Background code uses `with session_scope() as db:` (commit on success, rollback on error).
* `init_db()` → `Base.metadata.create_all()` (dev/test). Production uses Alembic (`alembic upgrade head`).
* Primary keys: `id: Mapped[str] = mapped_column(String(32), primary_key=True, default=new_id)`; `new_id()` = `uuid4().hex`.
* Timestamps: `DateTime(timezone=True)`, UTC (`app.core.timeutil.utcnow()`); `created_at` default, `updated_at` onupdate.
  SQLite drops tzinfo on read, so helpers must treat naive datetimes from the DB as UTC (`ensure_utc(dt)`).
* JSON columns: `sqlalchemy.JSON`. **Never mutate a JSON value in place**; always assign a new object
  (`obj.data = {**obj.data, "k": v}`), otherwise the change is not persisted (even `obj.data = obj.data` after an
  in-place edit is dropped). `app/db/json_guard.py` enforces this: with `ENV=test` a flush/commit that would lose an
  in-place edit raises `JsonMutationError` naming `Model.column`; `ENV=development` logs a warning; production is off.
  `sqlalchemy.orm.attributes.flag_modified(obj, "data")` after an in-place edit is also accepted.
* Money: `BigInteger` IDR. Quantities: `Float` (rounded to 2 decimals in services).
* Soft delete: models with `deleted_at` are filtered (`deleted_at IS NULL`) in every list/get query.
* `app/db/models/__init__.py` imports every module in the package (pkgutil) so `Base.metadata` is complete.
  A feature needing a new table adds a new module `app/db/models/<feature>_extra.py` (never edit another domain's file).

### 2.3 Data model (all tables; foundation implements every one)
Common columns omitted: `id`, `created_at`, `updated_at` (unless noted). `FK` = foreign key (ondelete CASCADE for
children). JSON shapes are in §4. `backend/tests/test_contract_foundation.py` asserts every table/column/FK/unique
constraint listed here. Implementation notes: `RefreshToken` has the extension column `family_id` (all rotations of one
sign-in share it; access tokens stay valid while their family has a live token); the `Twin.metadata` column is mapped to
the ORM attribute **`Twin.meta`** (`metadata` is reserved by SQLAlchemy).

**core.py**
* `Organization`: name, slug (unique), kind (OrgKind), default_locale='id', timezone='Asia/Jakarta', currency='IDR',
  tax_rate_bp=1100, is_pkp=True, brand_colors JSON list[hex]=[], settings JSON (OrgSettings §4.1), address, phone, email, logo_key.
* `User`: email (unique, lower-case), password_hash, full_name, locale='id', is_active=True, is_superadmin=False,
  must_change_password=False, last_login_at.
* `Membership`: org_id FK, user_id FK, role (Role). Unique (org_id, user_id).
* `RefreshToken`: user_id FK, token_hash (unique), expires_at, revoked_at, user_agent, replaced_by_id.
* `AuditLog`: org_id?, user_id?, actor ('user'|'voter'|'system'), action, entity_type, entity_id, data JSON, ip. (no updated_at)
* `Job`: org_id?, type, status (JobStatus), priority int=100 (lower runs first), payload JSON, result JSON?, error JSON?,
  progress float=0, progress_message, attempts int=0, max_attempts int, run_after, locked_by, locked_at, heartbeat_at,
  entity_type, entity_id, dedupe_key, created_by, started_at, finished_at. Indexes (status, priority, created_at), (entity_type, entity_id).
* `OrgCounter`: org_id FK, name, year, value. Unique (org_id, name, year). Used for quote numbers.

**venue.py**
* `Venue`: owner_org_id FK, name, address, city, venue_type (VenueType), capacity int?, dimensions JSON (§4.2),
  notes JSON {load_in, ceiling_hooks, power_points, other}, photo_rights JSON (§4.3), frame_source (FrameSource)='none',
  frame_meta JSON, is_official bool=False, visibility ('private'|'shared')='private', created_by, deleted_at.
* `VenueShare`: venue_id FK, org_id FK (grantee), permission (VenueSharePermission), granted_by, revoked_at.
* `VenuePhoto`: venue_id FK, org_id FK (uploader org), uploaded_by FK user, shot_type (ShotType), area_label, image_key,
  thumb_key, width, height, exif JSON, privacy JSON (§4.4), camera JSON (§4.5), depth_key?, analysis_status
  ('pending'|'running'|'done'|'failed')='pending', analysis_error?, sort_order int=0, deleted_at.
* `Zone`: photo_id FK, label (ZoneLabel), display_name, mask_key, bbox JSON [x,y,w,h] normalized, area_px int,
  coverage float, size JSON (§4.6), source ('auto'|'manual'|'edited'|'gemini'), confidence float, dominant_hex,
  suggestions JSON list (§4.7), is_protected bool, version int=1.
* `Twin`: venue_id FK, glb_key, metadata JSON {units, up_axis, to_venue: 4x4 row-major list[16], bounds}, source
  ('prd2_import'|'upload'), status ('ready'|'processing'|'failed'), created_by.
* `VenueMarker`: venue_id FK, code int, kind (MarkerKind), dictionary='DICT_4X4_50', size_m float=0.2, position JSON [x,y,z],
  rotation JSON [x,y,z,w], mount (MarkerMount), label, is_primary bool, image_key, pdf_key. Unique (venue_id, code).
* `AlignmentPoint`: venue_id FK, label, position JSON [x,y,z], description.

**theme.py**
* `Theme`: org_id? (NULL = global preset), key (slug), name JSON {en,id}, description JSON {en,id}, palette JSON
  list[{hex, role, name}], elements JSON (zone → list[Element]), mood ('day'|'evening'), materials JSON, flowers JSON,
  style_tags JSON, adat str?, cover_image_key?, reference_image_keys JSON, review_status ('approved'|'needs_review'),
  is_preset bool, sort_order int. Unique (org_id, key).
* `DesignBrief`: org_id FK, event_id?, scene_id?, theme_id?, source_text, locale, structured JSON (DesignBrief §4.8),
  source ('gemini'|'rules'|'preset'|'manual'), model str, created_by.
* `ReferenceImage`: org_id FK, image_key, thumb_key, palette JSON, cues JSON, source, created_by.

**catalog.py**
* `CatalogItem`: org_id FK, sku?, name, category (ItemCategory), description, dimensions JSON {width_m, depth_m, height_m},
  colors JSON list[{hex, name}], materials JSON, flower_types JSON, style_tags JSON, suitable_zones JSON list[ZoneLabel|area],
  pricing_mode (PricingMode), unit (Unit), unit_price BigInteger, stock_qty int? (NULL = unlimited), quantity_rule
  (QuantityRule), quantity_params JSON, status ('active'|'archived'), is_concept bool, asset_id FK?, cover_image_key?,
  created_by, deleted_at.
* `CatalogVariant`: item_id FK, name, color_hex, attributes JSON, unit_price BigInteger? (override), stock_qty int?,
  image_key? (variant cut-out), sku_suffix.
* `DesignAsset`: org_id FK, item_id FK?, kind (AssetKind), photos JSON list[{key, thumb_key, angle, width, height}],
  cutout_key?, cutout_status (none|queued|processing|ready|failed), cutout_bbox JSON?, real_size JSON (§4.9),
  attributes JSON (§4.10), glb_key?, usdz_key?, model3d_status (Model3DStatus), model3d_source?, model3d_meta JSON,
  rights JSON (§4.11), created_by, deleted_at.
* `Package`: org_id FK, name, description, guest_count int?, price BigInteger? , discount_pct float?, active bool.
* `PackageItem`: package_id FK, item_id FK, variant_id?, quantity float, quantity_rule?.

**event.py**
* `Client`: org_id FK, name, partner_name, phone, email, notes, locale, consent_pdp_at?, erased_at?, deleted_at.
* `Event`: org_id FK, client_id FK, venue_id FK, name, event_type (EventType), event_date Date, start_time str?,
  guest_count int, seats_per_table int=10, table_count_override int?, layout JSON? (§4.12), status (EventStatus)='lead',
  approved_scene_id str? (plain column, no FK), locale, notes, created_by, deleted_at.
* `Scene` (= option A/B/C): event_id FK, label (A..F), name, theme_id?, brief_id?, status (SceneStatus)='draft',
  revision int=0 (optimistic concurrency), data JSON (SceneData §4.13), current_version_number int=0, created_by, deleted_at.
* `SceneVersion`: scene_id FK, number int, snapshot JSON (§4.14), message, source (VersionSource), comment_id?,
  created_by_user_id?, created_by_voter_id?. Unique (scene_id, number). (no updated_at)
* `PlacedItem`: scene_id FK, catalog_item_id FK, variant_id?, space ('venue3d'|'photo'), photo_id?, zone_id?,
  position JSON, rotation JSON, scale JSON, anchor str?, quantity int=1, locked bool, notes, sort_order int, updated_by.
* `Template`: org_id FK, name, description, source_scene_id?, source_venue_id?, data JSON (§4.15), thumbnail_key?,
  tags JSON, created_by.
* `SceneCapture`: scene_id FK, org_id FK, kind ('ar_screenshot'|'3d_screenshot'), image_key, created_by.

**preview.py**
* `Generation`: org_id FK, photo_id FK, scene_id?, brief_id?, mode (GenerationMode), request JSON, provider, model,
  status (JobStatus), job_id?, error JSON?, timing JSON, created_by.
* `GeneratedImage`: generation_id FK?, org_id, photo_id FK, scene_id?, variation_index int, seed int, kind
  ('preview'|'recolor'|'region_edit'), image_key (LABELED, public), clean_key (unlabeled; internal only, never returned
  by any API), thumb_key, width, height, structure JSON (§5.7), fidelity JSON, provenance JSON, label_applied bool, deleted_at.
* `PreviewRating`: image_id FK, user_id FK, venue_fidelity bool?, buildable bool?, comment. Unique (image_id, user_id).
* `DetailCrop`: image_id FK, rect JSON [x,y,w,h], scale int, image_key.

**share.py**
* `ShareLink`: event_id FK, org_id FK, token (unique, ≥32 url-safe chars), label, expires_at?, revoked_at?, pin_hash?,
  permissions JSON {vote, comment, favorite, view_proposal, view_ar} (all default true), scene_ids JSON? (NULL = all
  client-visible), default_locale, created_by, last_accessed_at?, access_count int, failed_pin_attempts int, pin_locked_until?.
* `Voter`: share_link_id FK, event_id, name, role (VoterRole), token_hash (unique), last_seen_at.
* `Vote`: event_id, voter_id FK, scene_id FK, preferred bool, rating int? (1–5). Unique (voter_id, scene_id).
* `Comment`: event_id FK, scene_id?, image_id?, photo_id?, version_number?, x float?, y float? (normalized 0..1), body
  (≤2000 chars), author_type ('voter'|'user'), voter_id?, user_id?, parent_id?, is_change_request bool, status
  (CommentStatus), resolved_by_user_id?, created_version_id?.
* `Favorite`: voter_id FK, event_id, image_id FK, scene_id, note. Unique (voter_id, image_id).

**quote.py**
* `BillOfMaterials`: event_id FK, org_id, scene_id FK, scene_version_number int, status ('draft'|'final'), inputs JSON
  (§5.4), warnings JSON list, created_by.
* `BomLine`: bom_id FK, catalog_item_id?, variant_id?, description, area_label, unit, quantity float, computed_quantity float,
  quantity_rule, basis JSON, unit_price BigInteger, pricing_mode, line_total BigInteger, override_reason?, is_manual bool,
  stock_qty_snapshot int?, stock_warning bool, sort_order int.
* `Quote`: event_id FK, org_id, bom_id FK, number (unique per org, `Q-YYYY-NNNN`), status (QuoteStatus), currency='IDR',
  package_id?, subtotal, package_discount, discounts JSON, discount_total, fees JSON, fees_total, taxable_base,
  tax_rate_bp, tax_amount, total, deposit_pct float, deposit_amount, valid_until Date, notes, proposal JSON (§4.16),
  share_with_client bool, created_by. (all money BigInteger)
* `SetupGuide`: event_id FK, scene_id FK, bom_id?, data JSON, created_by.
* `ChecklistItem`: guide_id FK, area_label, title, description, placed_item_id?, bom_line_id?, catalog_item_id?,
  quantity_planned float, quantity_actual float?, status (ChecklistStatus), photo_key?, checked_by_user_id?, checked_at?,
  notes, sort_order int.

### 2.4 Enums: `app/core/enums.py` (StrEnum; mirrored in frontend `src/lib/enums.ts`)
Bilingual labels live in `ENUM_LABELS` (served by `/meta/enums`) and are the single source of truth: frontend
`locales/{en,id}/enums.json` must be identical. `python -m app.scripts.export_contract` (from `backend/`) writes values,
labels and the §2.6 matrix to `frontend/src/lib/__fixtures__/contract.json`; the backend suite fails when that file is
stale and `frontend/src/lib/contract.test.ts` fails when `enums.ts` / `permissions.ts` / `enums.json` differ from it.
* Role: owner, designer, sales, crew
* OrgKind: decorator, venue_owner, organizer, interior_designer, retail, booth_builder
* VenueType: ballroom, garden, hall, restaurant, home, store, exhibition_hall, outdoor, other
* VenueSharePermission: view, use, edit
* FrameSource: none, marker, twin, manual
* MarkerKind: aruco, qr, image ; MarkerMount: wall, floor, stand
* ShotType: entrance, aisle, pelaminan, stage, ceiling, guest_tables, photo_booth, backdrop, seating, registration,
  booth_area, window_display, room, general
* ZoneLabel: wall, ceiling, floor, carpet, stage, pelaminan, backdrop, aisle, entrance, table, chair, pillar, window, door, other
  (structure-protected by default: wall, ceiling, window, door, pillar)
* ItemCategory: arch, backdrop, flower_stand, centerpiece, ceiling_drape, chandelier, lighting, aisle_runner, table_linen,
  chair, chair_cover, gate, signage, carpet, stage, pelaminan, florals, props, furniture, table, other
* PricingMode: rental, sale ; Unit: pcs, set, m, m2, stem
* QuantityRule: per_placement, per_event, per_table, per_chair, per_guest, per_meter_aisle, per_m2_ceiling, per_arrangement_stems
* EventType: wedding, engagement, sangjit, corporate, product_launch, birthday, exhibition, retail, interior, other
* EventStatus: lead, concept, proposal_sent, approved, booked, completed, cancelled, lost
* SceneStatus: draft, internal_review, client_visible, client_selected, approved, archived
* VersionSource: manual, auto, change_request, restore, template, ai, ar_session
* JobStatus: queued, running, succeeded, failed, cancelled
* GenerationMode: catalog, inspiration, recolor, region_edit
* AssetKind: item, concept ; Model3DStatus: none, queued, processing, ready, accepted, rejected, failed
* VoterRole: couple, parent, family, organizer, other
* CommentStatus: open, resolved, converted
* QuoteStatus: draft, sent, accepted, rejected, expired
* ChecklistStatus: todo, done, issue
* FlowerType: rose, peony, hydrangea, orchid, jasmine, baby_breath, carnation, lily, tulip, chrysanthemum, frangipani,
  sunflower, eucalyptus, pampas, gerbera, calla_lily, lisianthus, ranunculus, dried, mixed_greenery
* ElementType: flowers, ceiling_drapery, lighting, backdrop, aisle_runner, table_linen, centerpiece, chair, entrance_gate,
  signage, pillar_wrap, carpet, photo_booth, wall_drape
* Locale: id, en

### 2.5 Errors: `app/core/errors.py`
`AppError(code, message_key=None, status=400, params=None, details=None)`; subclasses: `BadRequest`(400),
`Unauthorized`(401), `Forbidden`(403), `NotFound`(404), `Conflict`(409), `ValidationFailed`(422),
`PayloadTooLarge`(413), `UnsupportedMedia`(415), `RateLimited`(429), `ProviderUnavailable`(503), `Gone`(410, e.g.
`share.expired`). The message is `t(message_key or code, locale, **params)`; register every code in **both** locales
(`backend/tests/test_contract_foundation.py` fails for unregistered foundation codes and for en/id messages whose
`{placeholders}` differ). Shared codes registered by the foundation: `scene.revision_conflict` (§3), `*.not_found` of the
access helpers, `share.*` of `get_share_ctx`, `safety.*`, `image.*`, `files.*`, `job.*`.
Every error response body: `{"error": {"code": "venue.not_found", "message": "<localized>", "details": <any|null>, "request_id": "<X-Request-ID>"}}`.
`RequestValidationError` → 422 `{"error": {"code": "validation_error", "message": ..., "details": [{loc, msg, type}], "request_id": ...}}`,
with `msg` localized from the Pydantic error `type`.
Unhandled → 500 `internal_error` (logged with traceback, never leaked). A 5xx `AppError` returns only the detail keys that are
safe for clients and logs the rest. Messages localized via the request locale.
Cross-org access returns **404** (never reveal existence).

### 2.6 Auth, org context, permissions
* Passwords: argon2 (`argon2-cffi`). Min length 8.
* Access token: JWT HS256 `{sub: user_id, sid: refresh_token_id, typ: "access", iat, exp}`.
* Refresh token: opaque `new_token(32)`, stored as sha256 hash; rotated on every refresh; presenting an already
  rotated/revoked token revokes all of the user's refresh tokens (reuse detection).
* Dependencies (`app/core/deps.py`):
  * `get_db`, `get_locale` (`?lang` > `Accept-Language` > user.locale > org.default_locale > `id`),
  * `get_current_user` (Bearer; 401 if missing/invalid/inactive),
  * `get_ctx` → `OrgContext(user, org, membership, role, locale)` using header `X-Org-Id` or the user's first membership,
  * `require(*perms)` → dependency returning `OrgContext` after checking role permissions (403 `auth.forbidden`),
  * `get_share_ctx` (public) → `ShareContext(link, event, org, voter|None, locale)`; token from path, voter from
    header `X-Voter-Token`, PIN session from header `X-Share-Session` (when link has a PIN; B7 helpers:
    `get_share_ctx_locked` for `POST …/unlock`, `issue_share_session(link) -> token` after a correct PIN (12 h, invalidated
    when the PIN changes), `verify_share_session(link, token)`; unknown/revoked → 404 `share.not_found`, expired → 410
    `share.expired`, PIN missing/stale → 401 `share.pin_required`/`share.session_invalid`, rate limit per IP + token),
  * `pagination(limit=50 ≤200, offset=0)`.
* Permission matrix (`app/core/permissions.py`, mirrored in `frontend/src/lib/permissions.ts`):

| Permission | owner | designer | sales | crew |
|---|---|---|---|---|
| org.manage | ✔ | | | |
| venue.read | ✔ | ✔ | ✔ | ✔ |
| venue.write | ✔ | ✔ | | |
| venue.share | ✔ | | | |
| catalog.read | ✔ | ✔ | ✔ | ✔ |
| catalog.write | ✔ | ✔ | | |
| catalog.price | ✔ | | ✔ | |
| client.read | ✔ | ✔ | ✔ | |
| client.write | ✔ | | ✔ | |
| client.erase | ✔ | | | |
| event.read | ✔ | ✔ | ✔ | ✔ |
| event.write | ✔ | ✔ | ✔ | |
| scene.write | ✔ | ✔ | | |
| scene.approve | ✔ | ✔ | | |
| ai.generate | ✔ | ✔ | | |
| share.manage | ✔ | ✔ | ✔ | |
| comment.respond | ✔ | ✔ | ✔ | |
| quote.read | ✔ | ✔ | ✔ | |
| quote.write | ✔ | | ✔ | |
| setup.read | ✔ | ✔ | ✔ | ✔ |
| setup.check | ✔ | ✔ | ✔ | ✔ |
| ar.edit | ✔ | ✔ | | |
| metrics.read | ✔ | | ✔ | |

* Venue access (`app/services/access.py`): `venue_access_level(db, org_id, venue) -> 'owner'|'edit'|'use'|'view'|None`;
  `get_venue_or_404(db, ctx, venue_id, need='view'|'use'|'edit'|'owner')`. Owner org has all levels. Grantee orgs get the
  level of their active `VenueShare`. `view` = read venue/photos/zones/markers; `use` = view + use in events + upload own
  photos + generate previews; `edit` = use + edit zones/markers/notes. Deleting a venue / managing shares / rights needs `owner`.
  Similar helpers: `get_event_or_404(ctx, id)`, `get_scene_or_404(ctx, id)` (via event.org_id),
  `get_photo_or_404(ctx, id, need)`, `get_item_or_404(ctx, id)`, `get_asset_or_404(ctx, id)`.
  Every helper accepts both `(db, ctx, id, …)` and `(ctx, id, …)` (`ctx.db` is the request session); `need` may be
  positional or keyword; `include_deleted=True` exists on the event/scene/item/asset/venue helpers. Missing, deleted and
  other organizations' rows → 404 (`venue.not_found`, `photo.not_found`, `event.not_found`, `scene.not_found`,
  `catalog.item_not_found`, `asset.not_found`); a visible venue below `need` → 403 `venue.access_denied`.
  Grantees see the owner's photos and their own uploads, never another grantee's.

### 2.7 Storage: `app/storage`
```python
class Storage(Protocol):
    def put(self, key: str, data: bytes, content_type: str) -> None
    def get(self, key: str) -> bytes            # NotFound if missing
    def exists(self, key: str) -> bool
    def delete(self, key: str) -> None          # idempotent
    def local_path(self, key: str) -> Path | None
    def url(self, key: str, ttl: int | None = None, download_name: str | None = None) -> str   # signed, relative
def get_storage() -> Storage
```
Keys match `^[A-Za-z0-9][A-Za-z0-9/_\-.]*$`, no `..`, no `//`. Key layout:
`orgs/{org_id}/venues/{venue_id}/photos/{photo_id}/{name}`, `.../zones/{zone_id}.png`, `orgs/{org_id}/assets/{asset_id}/...`,
`orgs/{org_id}/previews/{image_id}/...`, `orgs/{org_id}/events/{event_id}/...`, `orgs/{org_id}/quotes/{quote_id}/...`.
Signed URL: `/files/{key}?exp={unix}&sig={b64url(hmac_sha256(SECRET_KEY, f"{key}|{exp}|{download_name or ''}"))}`
(+`&dl=<name>` → Content-Disposition attachment). Router `GET /files/{key:path}` verifies and serves with correct
content type and `Cache-Control: private, max-age=<remaining>`. API responses expose **URLs, never raw keys**.
Files share the API origin (usually the app origin in production), so every response except PDFs carries a sandboxing
`Content-Security-Policy` and active formats (HTML, SVG, XML, JS) are always served as attachments.

### 2.8 Jobs: `app/jobs`
```python
enqueue(db, type: str, payload: dict, *, org_id: str|None, created_by: str|None = None, priority: int = 100,
        max_attempts: int|None = None, entity: tuple[str, str]|None = None, dedupe_key: str|None = None,
        run_after: datetime|None = None) -> Job          # commits; JOBS_EAGER → executes inline, returns refreshed job
@job_handler("preview.generate")                         # registry; modules under app/jobs/handlers/ auto-imported
def handle(ctx: JobContext) -> dict: ...                 # return value stored in job.result
class JobContext: job_id, type, payload, org_id, attempt, session() (context manager), progress(f, msg=None),
                  is_cancelled() -> bool, log    # + max_attempts, is_last_attempt, entity_type, entity_id,
                                                 #   created_by, check_cancelled() (raises JobCancelled)
class RetryableJobError(Exception)   # (message, *, code="job.retry", details=None, params=None): retry with backoff
class JobFailure(Exception): code, message   # (code, message=None, details=None, *, params=None): permanent failure
```
* `job.error` = `{code, message, details, attempt, params?}`; `message` defaults to the English text of `code` (with
  `params`) and `GET /jobs/{id}` re-localizes it into the request locale.
* A handler raising an `AppError` (e.g. `get_photo_or_404` → `NotFound`) fails the job with **that error's code**:
  4xx permanently, 429/5xx (`ProviderUnavailable`) retried like `RetryableJobError`. Any other exception is retried and
  finally fails with `job.failed` (details never leak). `LLMUnavailable` must be caught by the handler (rules fallback).
* Unknown job type → job fails with code `job.no_handler` (never raises from `enqueue`).
* If `dedupe_key` matches a queued/running job, that job is returned instead of creating a new one.
* Worker: threads (`WORKER_CONCURRENCY`), atomic claim (Postgres `FOR UPDATE SKIP LOCKED`; SQLite conditional UPDATE with
  rowcount check), heartbeat every 10 s, `recover_stale()` on startup and every minute (queued requests survive restarts).
  Cancelled jobs: handlers poll `ctx.is_cancelled()`.
* Standalone worker: `python -m app.jobs.worker`. In dev (`WORKER_IN_PROCESS=true`) the API lifespan starts it.
* API: `GET /api/v1/jobs/{id}` → `JobOut{id,type,status,progress,progress_message,result,error,attempts,created_at,started_at,finished_at,entity_type,entity_id}`;
  `POST /api/v1/jobs/{id}/cancel`.
* Job types (owner): `photo.analyze` (B2: segmentation + depth/scale; enqueued by B1 after upload), `photo.suggest` (B2),
  `asset.cutout`, `asset.attributes`, `asset.model3d` (B4), `preview.generate` (B5), `quote.proposal` (B8).

### 2.9 AI provider layer: `app/ai`
* `app/ai/base.py` (foundation):
```python
@dataclass class ZoneMask:     label: str; mask: np.ndarray  # uint8 HxW 0/255; confidence: float; source: str; display_name: str|None = None
@dataclass class CameraModel:  width: int; height: int; f35_mm: float = 26.0; horizon_v: float = 0.5; camera_height_m: float = 1.5
                               roll_deg: float = 0.0; calibrated: bool = False; source: str = "default"
                               # focal_px = max(width,height) * f35_mm / 36
@dataclass class DepthResult:  depth: np.ndarray  # float32 HxW (meters if metric else relative, larger = farther); metric: bool; camera: CameraModel
@dataclass class Detection:    kind: str  # 'face'|'person'; box: tuple[int,int,int,int]  # x,y,w,h; score: float
@dataclass class RefImage:     name: str; rgba: np.ndarray; category: str; real_size: dict|None; item_id: str|None; variant_id: str|None
                               target_zone: str|None; placement: dict|None   # {u,v,scale,rotation_deg} if placed on the photo
@dataclass class EditRequest:  image: np.ndarray (RGB uint8); edit_mask: np.ndarray (uint8 0/255, union of editable regions)
                               zone_masks: dict[str, np.ndarray]  # zone_id -> mask; zone_labels: dict[str, str]  # zone_id -> label
                               prompt: str; negative_prompt: str; zone_prompts: dict[str, str]  # zone_id -> prompt
                               references: list[RefImage]; brief: dict; palette: list[str]; seed: int; num_variations: int
                               mode: str; quality: str ('draft'|'final'); camera: CameraModel|None; strength: float = 0.85
                               region_instruction: str|None = None
@dataclass class EditResult:   image: np.ndarray (RGB uint8, same size as input); seed: int; provider: str; model: str; meta: dict
class Provider(ABC):           kind: ClassVar[str]; name: ClassVar[str]; priority: ClassVar[int]; models: ClassVar[list[str]] = []
                               def is_available(self) -> tuple[bool, str]   # (ok, reason)
```
  Provider kinds & methods: `segmentation.segment(image, classes: list[str], hints: dict) -> list[ZoneMask]`;
  `depth.estimate(image, camera: CameraModel) -> DepthResult`; `edit.edit(req: EditRequest) -> list[EditResult]`;
  `upscale.upscale(image, scale: int = 2) -> np.ndarray`; `privacy.detect(image) -> list[Detection]`;
  `cutout.cutout(image, hint_box=None) -> np.ndarray (RGBA)`; `model3d.generate(images: list[np.ndarray RGBA], real_size: dict, category: str) -> bytes (GLB)`;
  `quality.structure(original, generated, protected_mask) -> dict` and `quality.similarity(a_rgba, b_rgba) -> float`.
* `app/ai/registry.py`: `@register_provider` class decorator; `get_provider(kind) -> Provider`, driven by the setting `AI_<KIND>`:
  `auto` → highest-priority available provider; a named provider that is unavailable falls back to the best available one
  and logs a warning (result metadata gets `degraded: true`). `providers_status() -> list[dict]` for `/api/v1/ai/status`.
  Modules in `app/ai/**` are auto-imported on first registry use (thread-safe: concurrent callers wait for discovery;
  never call `get_provider` at import time). Provider instances are shared singletons: `provider.degraded` /
  `provider.result_meta()` (`{"provider", "degraded"}`) reflect the selection **of the calling thread/context**, so read them
  in the thread that called `get_provider`, and never define a class attribute named `degraded`.
* Priorities: remote GPU (`gpu_http`) 100 > local heavy (diffusers/onnx) 50 > CPU classical 10.
* `app/ai/licenses.py`: `MODEL_LICENSES: dict[model_id, ModelLicense(license, commercial_ok: bool|None, notes)]` covering
  every model named in the PRD (Qwen-Image-Edit-2511 Apache-2.0 ✔; FLUX.2 [klein] 4B Apache-2.0 ✔; Z-Image Turbo
  Apache-2.0 ✔; FLUX.1 Kontext [dev] ✘; FLUX.2 [dev] ✘; FLUX.2 [klein] 9B ✘; Qwen-Image-2.1 ✘; TRELLIS.2 MIT ✔;
  Pixal3D MIT ✔; Hunyuan3D-2.1 ✘ (territory/user caps); SAM 3D Objects ✘; SAM 3 None (verify terms); RF-DETR-Seg Apache-2.0 ✔;
  Depth Anything 3 None (verify checkpoint); MapAnything Apache-2.0 checkpoint ✔; Real-ESRGAN BSD-3 ✔; SigLIP 2 Apache-2.0 ✔;
  LPIPS BSD-2 ✔; Wan 2.2 Apache-2.0 ✔; YuNet MIT ✔; OpenCV built-ins Apache-2.0 ✔; SuperPoint ✘; ALIKED/DISK None).
  `enforce_commercial_license(model_id)` raises `ProviderUnavailable` when `ENV=production` and `commercial_ok` is not
  True, unless `ALLOW_NONCOMMERCIAL_MODELS`. Every heavy provider calls it before loading/using a model.
* `app/ai/gpu_client.py`: `GpuClient` for the GPU server contract (§2.10): `available()`, `health()`,
  `post(path, files: dict, data: dict) -> dict`, timeouts/retries, bearer auth. `gpu_http` providers use it.

### 2.10 GPU server contract (`gpu_server/`, optional, Bearer `GPU_SERVER_TOKEN`)
All responses JSON; images base64 PNG.
* `GET /v1/health` → `{ok, models: {kind: [model_ids]}, gpu: {name, vram_gb}}`
* `POST /v1/segment` multipart `image`, form `classes` (JSON list of text prompts), `threshold` → `{masks: [{label, score, mask_png_b64}]}`
* `POST /v1/depth` multipart `image` → `{depth_png16_b64, metric: bool, max_depth_m: float|null, f35_mm: float|null}`
* `POST /v1/edit` multipart `image`, `mask`?, `refs[]` (RGBA PNG), form `params` JSON `{prompt, negative_prompt, seed,
  num_variations, steps, guidance, strength, model: "qwen-image-edit-2511"|"flux2-klein-4b", width, height}` →
  `{images: [{png_b64, seed}], model, timing_ms}`
* `POST /v1/upscale` multipart `image`, form `scale` → `{png_b64}`
* `POST /v1/similarity` multipart `image_a`, `image_b` → `{score}` (SigLIP 2 cosine, 0..1)
* `POST /v1/cutout` multipart `image` → `{rgba_png_b64}`
* `POST /v1/image-to-3d` multipart `images[]`, form `params` JSON `{target_height_m, ...}` → `{glb_b64, tris}`

### 2.11 Gemini: `app/ai/gemini/client.py`
```python
class LLMUnavailable(Exception)   # callers catch → deterministic fallback
class GeminiClient:
    def available(self, org=None, *, with_images: bool = False) -> bool
        # False if no key, org.settings.gemini_mode == 'off', or (with_images and GEMINI_TIER == 'free'
        # and not org.settings.allow_free_tier_photo_use)
    def generate_json(self, *, model: str, system: str, prompt: str, images: list[SafeImage] = (),
                      schema: type[BaseModel], tools: list[ToolSpec] = (), max_tool_rounds: int = 3,
                      timeout: float | None = None, org=None, temperature: float | None = None) -> BaseModel
                      # validated; raises LLMUnavailable
    def generate_text(self, *, model, system, prompt, timeout=None, org=None, images=(), temperature=None) -> str
@dataclass(frozen=True) class ToolSpec: name: str; description: str; parameters: dict (JSON schema); fn: Callable[[dict], Any]
class SafeImage: data: bytes; mime: str; people_detected: bool   # immutable; the constructor always raises TypeError;
                                                                  # only app.services.privacy.make_safe_image() creates one
def get_gemini() -> GeminiClient
```
* `model` may be an id or the aliases `"flash"` / `"lite"` (→ `GEMINI_MODEL_FLASH` / `GEMINI_MODEL_LITE`). Pass `org` so
  `gemini_mode="off"` and the free-tier photo consent are honoured on every call (not only in `available()`).
* On the free tier an image in which people were detected (even masked) is never sent: `LLMUnavailable("free_tier_people")`.
  `LLMUnavailable.reason` is a short code (`no_api_key`, `disabled`, `timeout`, `rate_limited`, `invalid_json`, …).
Uses `google.genai` (`genai.Client(api_key=...)`, `client.models.generate_content(...)`), manual function-calling loop,
JSON response mode, 2 retries on 429/5xx with backoff, timeout, never logs image bytes or personal data.
Model IDs come from settings (PRD defaults). Model-not-found or quota errors → `LLMUnavailable`.

### 2.12 Imaging utilities: `app/imaging` (foundation)
* `io.py`: `load_upload(data: bytes, *, max_side: int) -> LoadedImage(rgb: np.ndarray, meta: dict)` (validates
  JPEG/PNG/WebP/HEIC via Pillow + pillow-heif, rejects others with `UnsupportedMedia`, guards decompression bombs
  (≤ 80 MP), applies EXIF orientation, converts to RGB (alpha composited on white), resizes to `max_side` (INTER_AREA),
  extracts EXIF FocalLength / FocalLengthIn35mmFilm / Make / Model, strips all other metadata incl. GPS);
  `decode_image(bytes) -> np.ndarray RGB`, `decode_rgba(bytes)`, `encode_jpeg(rgb, quality=90)`, `encode_png(arr)`,
  `encode_webp(rgb, quality=85)`, `make_thumbnail(rgb, max_side=384) -> np.ndarray`.
* `masks.py`: `load_mask(bytes, size: (w,h)) -> uint8 0/255` (grayscale; >127 → 255; resized NEAREST if needed),
  `encode_mask(mask) -> png bytes`, `feather(mask, radius_px) -> float32 0..1`, `bbox_norm(mask) -> [x,y,w,h]`,
  `polygon_to_mask(points_norm, size)` (≥ 3 finite points; outline pixels may be included, ≤ 1 px wider), `dilate(mask, px)`,
  `mask_union(masks, shape=None)` (`shape` required for an empty list), `coverage(mask)`.
* `color.py`: `hex_to_rgb`, `rgb_to_hex`, `srgb_to_linear`, `linear_to_srgb`, `rgb_to_oklab(arr)`, `oklab_to_rgb(arr)`
  (vectorized numpy, arrays in 0..1), `extract_palette(rgb, k=5, mask=None) -> list[{hex, fraction}]` (k-means in OKLab),
  `color_name(hex_color, locale) -> str` (nearest of a named list incl. Indonesian names: merah, putih, emas, hijau, …), `is_hex(s)`,
  `hex_to_oklab(hex)`, `normalize_hex(s) -> '#RRGGBB'` (ValueError for invalid input).
* `recolor.py`: **canonical instant-recolor formula** (frontend `src/lib/recolor` must match within ±2/255):
  ```
  inputs: rgb uint8 HxWx3, alpha m ∈ [0,1] (mask/255 · strength; feathered allowed), target hex, detail k = 1.0
  lab = oklab(linear(rgb/255))
  Lmean = mean of lab.L over pixels with mask ≥ 0.5   (if none → return input unchanged)
  (Lt, at, bt) = oklab(linear(target))
  L' = clamp(Lt + (lab.L − Lmean) · k, 0, 1);  a' = at;  b' = bt
  rec = srgb(clamp(linear_from_oklab(L', a', b'), 0, 1))
  out = rgb·(1 − m) + rec·m        (rounded to uint8)
  ```
  OKLab constants (Björn Ottosson):
  `l=0.4122214708r+0.5363325363g+0.0514459929b; m=0.2119034982r+0.6806995451g+0.1073969566b; s=0.0883024619r+0.2817188376g+0.6299787005b;`
  `L=0.2104542553l'+0.7936177850m'−0.0040720468s'; a=1.9779984951l'−2.4285922050m'+0.4505937099s'; b=0.0259040371l'+0.7827717662m'−0.8086757660s'` (l'=∛l …);
  inverse `l'=L+0.3963377774a+0.2158037573b; m'=L−0.1055613458a−0.0638541728b; s'=L−0.0894841775a−1.2914855480b;`
  `r=4.0767416621l−3.3077115913m+0.2309699292s; g=−1.2684380046l+2.6097574011m−0.3413193965s; b=−0.0041960863l−0.7034186147m+1.7076147010s` (l=l'^3 …).
  sRGB: `c≤0.04045 ? c/12.92 : ((c+0.055)/1.055)^2.4`; inverse `c≤0.0031308 ? 12.92c : 1.055c^(1/2.4)−0.055`.
  API: `recolor(rgb, mask, hex, strength=1.0, detail=1.0) -> rgb`, `recolor_many(rgb, [(mask, hex, strength)], detail=1.0)`.
  Layers are composited in order, each taking its shading (`lab.L`, `Lmean`) from the **original** image; strength is
  clamped to 0..1; HxWx4 input keeps its alpha. Cross-language check: `python -m app.scripts.export_recolor_vectors`
  writes `frontend/src/lib/recolor/__fixtures__/vectors.json` (22 vectors incl. black/white/saturated targets, feathered,
  sub-threshold and empty masks, multi-layer, RGBA); `frontend/src/lib/recolor/vectors.test.ts` requires ≤ 2/255 and the
  backend suite fails when the file is stale.
* `label.py`: `apply_label(rgb, text="AI preview") -> rgb` burns a semi-transparent dark rounded badge with white text in the
  bottom-right corner (badge height ≈ 3.2% of the short side, min 18 px, margin 1.5%); `text="AR preview"` for AR
  captures. `embed_provenance(image_bytes, fmt, meta: dict) -> bytes` writes XMP (IPTC DigitalSourceType
  `http://cv.iptc.org/newscodes/digitalsourcetype/trainedAlgorithmicMedia`, generator, model, mode, created) into PNG
  (iTXt `XML:com.adobe.xmp`) / JPEG (APP1).
* `geometry.py`: single-view ground-plane camera model (pinhole, principal point at image center, level camera rotated
  only by `roll_deg`, y down in image, camera height `h` above floor, horizon row `v_h = horizon_v·H`,
  `f = max(W,H)·f35_mm/36`, `cx = W/2`):
  * `ground_point(u, v, cam) -> (X, Z) | None`: `Z = f·h/(v − v_h)`, `X = (u − cx)·Z/f` (None if `v ≤ v_h + 0.01·H`).
  * `pixels_per_meter_at(v, cam) = (v − v_h)/h` (size in px of 1 m at the depth of ground row v).
  * `object_pixel_height(height_m, v_base, cam) = height_m·(v_base − v_h)/h`.
  * All image points are **pixel** coordinates of the camera's image (API payloads with normalized `[u, v]` must be
    multiplied by W/H first); masks of another size with the same aspect are handled by scaling the camera.
  * `ground_area_m2(mask, cam)` = Σ over mask pixels below the horizon (excluding the 2% band nearest the horizon) of `Z³/(f²·h)`.
  * `calibrate_from_floor_distance(p1, p2, length_m, cam) -> cam'` (ground coords scale linearly with h:
    `h' = length_m / |G(p1;h=1) − G(p2;h=1)|`); `calibrate_from_vertical(base_uv, top_uv, height_m, cam) -> cam'`
    (`h' = height_m·(v_b − v_h)/(v_b − v_t)`).
  * `zone_size(mask, label, cam, *, elevation_m=None, floor_mask=None, venue_dimensions=None) -> ZoneSize` (§4.6): floor-like labels (floor, carpet, aisle, stage top) → width/depth/area from
    ground projection; vertical labels (wall, backdrop, pelaminan, entrance, window, door, pillar) → width from the bottom contact
    row's ppm, height = pixel height / ppm; tables/chairs → footprint width; ceiling → area estimated from the floor footprint
    (if a floor zone exists) else from venue dimensions; `confidence` lower when uncalibrated.
  * `camera_from_exif(exif, W, H) -> CameraModel`.

### 2.13 i18n: `app/core/i18n.py`
`register_messages({"venue.not_found": {"en": "Venue not found", "id": "Venue tidak ditemukan"}})`,
`t(key, locale, /, **params)` (`str.format` params; falls back to `en`, then to the key; `key`/`locale` are positional-only
so placeholders may use any name), `normalize_locale(s) -> 'id'|'en'`.
Message modules live in `app/i18n/<feature>.py` and are auto-imported at startup.

### 2.14 Rate limiting, audit, hooks
* `app/core/ratelimit.py`: in-memory sliding window `RateLimiter`; dependency factory `rate_limit(bucket: str, per_min: int, key: Callable[[Request], str])`
  → 429 `rate_limited` with `Retry-After`. Single-process: production runs one API process (docs/DEPLOYMENT.md, "One API
  instance"). The default key is the client address from `app/core/proxy.py`: `CF-Connecting-IP` when the peer is in
  `TRUSTED_PROXY_IPS`, otherwise the peer.
* `app/core/audit.py`: `audit(db, *, action, entity_type, entity_id, org_id=None, user_id=None, actor='user', data=None, ip=None)`
  (adds row; caller commits). Must be called for: share link create/revoke, venue share grant/revoke, rights changes,
  member role changes, client erase/export, price changes, quote status changes.
* `app/core/hooks.py`: `@on_startup` registry, run after `init_db()` in the lifespan, each in its own session; failures logged,
  never fatal. Used e.g. by themes to seed presets (idempotent upsert).

### 2.15 App factory: `app/main.py`
`create_app()`: settings, logging, CORS, error handlers, request-id middleware, GZip, auto-include every module in
`app/api/routers/` that exposes `router` (sorted by module name), `/files` router, lifespan (init_db, startup hooks,
in-process worker start/stop). `app = create_app()`.
* CORS: `CORS_ORIGINS` exactly; auth uses bearer headers (no cookies), credentials are allowed only for an explicit
  origin list (a `*` entry disables them).
* FastAPI 0.142 composes included routers lazily: `app.routes` holds `_IncludedRouter` objects, not a flat list of
  `APIRoute`s. Inspect routes through `app.openapi()` (or `app.url_path_for(name)`), never by walking `app.routes`.
* `python -m app.scripts.export_openapi ../docs/openapi.json` refuses to export when a router failed to import or
  operation ids collide; `make openapi` runs it, then `gen:api` and `check:api`, from the repository root.
* `/api/docs` and `/api/openapi.json` are served outside production only; the export script works in every environment.

---------------------------------------------------------------------------------------------------

## 3. API catalog (`/api/v1`; owner in brackets)
All endpoints use Pydantic response models (accurate OpenAPI), `operation_id` = function name, tags = feature.
Lists return `{"items": [...], "total": n, "limit": l, "offset": o}`. Mutations that change a scene require
`base_revision` and return 409 `scene.revision_conflict` with the current scene on mismatch.

**Foundation [BE0]**
- `GET /api/health` (readiness, with a database round trip) and `GET /api/healthz` (liveness), both reporting only the status
  and the version; `GET /api/v1/meta/enums` (all enums + localized labels); `GET /api/v1/ai/status` (`org.manage`; providers
  with reason codes, availability, license register)
- `POST /auth/register` {email, password, full_name, org_name, org_kind, locale} → `TokenPair` + user + memberships
- `POST /auth/login`, `POST /auth/refresh` {refresh_token}, `POST /auth/logout` {refresh_token}, `GET /auth/me`, `PATCH /auth/me` (full_name, locale, current_password+new_password)
- `GET|PATCH /org` (settings incl. tax_rate_bp, is_pkp, default_locale, timezone, brand_colors, settings{...}) ; `GET /orgs/directory?q=` (name/slug/kind only)
- `GET|POST /org/members`, `PATCH|DELETE /org/members/{membership_id}` (never remove/demote the last owner)
- `GET /jobs/{id}`, `POST /jobs/{id}/cancel`; `GET /files/{key}` (signed, outside /api/v1)

**B1 Venues & capture**
- `GET /shot-lists/{event_type}` → ordered shots {shot_type, title{en,id}, tips{en,id}, required}
- `GET|POST /venues` (filters: q, city, venue_type, scope=mine|shared|all), `GET|PATCH|DELETE /venues/{id}`
- `PATCH /venues/{id}/rights` (photo ownership & reuse permission; owner only; audited)
- `GET|POST /venues/{id}/shares`, `DELETE /venues/{id}/shares/{share_id}`; `GET /venues/shared-with-me`
- `GET|POST /venues/{id}/photos` (multipart `file`, `shot_type`, `area_label`), `GET|PATCH|DELETE /photos/{id}`, `POST /photos/{id}/reanalyze`
- `GET|POST /venues/{id}/markers`, `PATCH|DELETE /venues/{id}/markers/{marker_id}`, `GET /venues/{id}/markers/{marker_id}/print` (PDF), `GET .../image` (PNG)
- `GET|POST /venues/{id}/alignment-points`, `PATCH|DELETE /venues/{id}/alignment-points/{point_id}`
- `PUT /venues/{id}/frame` {frame_source, frame_meta}; `POST|GET|DELETE /venues/{id}/twin` (multipart GLB + metadata JSON) (P1)

**B2 Space understanding**
- `GET /photos/{id}/zones`, `POST /photos/{id}/zones` (manual: label, display_name, mask PNG multipart **or** polygon JSON)
- `PATCH /zones/{id}` (label, display_name, is_protected), `PUT /zones/{id}/mask` (PNG), `DELETE /zones/{id}`
- `POST /photos/{id}/segment` (→ job `photo.analyze`), `POST /photos/{id}/select-similar` {x, y, tolerance, contiguous} → mask PNG (base64) + bbox
- `GET|PATCH /photos/{id}/camera` (f35_mm, horizon_v, camera_height_m, roll_deg), `POST /photos/{id}/calibrate`
  {type: floor_distance|vertical_height, points:[[u,v],[u,v]] (normalized), length_m} → updated camera + recomputed zone sizes
- `GET /photos/{id}/depth` → {depth_url, camera}; `POST /photos/{id}/suggest` (→ job `photo.suggest`: Gemini zone naming + decor suggestions, rules fallback)

**B3 Themes & briefs**
- `GET /themes` (presets + org themes, `?adat=`), `GET /themes/{id}`, `POST /themes`, `PATCH|DELETE /themes/{id}` (org themes only)
- `GET /elements/schema` → element control definitions per element type & zone (labels en/id, param types, options, defaults)
- `POST /briefs/parse` {text, locale?, theme_id?, event_id?, scene_id?, reference_image_id?} → DesignBrief (Gemini + catalog-search function calling; rules fallback)
- `GET|PATCH /briefs/{id}` (edit structured brief; validated); `POST /briefs/from-theme` {theme_id, event_id?} → DesignBrief
- `POST /references` (multipart image) → ReferenceImage {palette, cues} (P1; privacy-masked first); `GET /references/{id}`

**B4 Catalog & design assets**
- `GET|POST /catalog/items` (filters: q, category, color, zone, status, include_concepts), `GET|PATCH|DELETE /catalog/items/{id}`
  (price/stock fields require catalog.price; audited)
- `POST /catalog/items/{id}/variants`, `PATCH|DELETE /catalog/variants/{id}`
- `POST /assets` (multipart `photos[]` 1–8, `angles[]`, kind=item|concept, item_id?) → asset (+ jobs `asset.cutout`, `asset.attributes`)
- `GET|PATCH|DELETE /assets/{id}`, `POST /assets/{id}/photos`, `DELETE /assets/{id}/photos/{index}`
- `POST /assets/{id}/cutout` (job), `PUT /assets/{id}/cutout` (corrected RGBA PNG)
- `PATCH /assets/{id}/size` {dimension: width|height|depth, value_m, method: manual|ar} → others scaled from cut-out aspect/defaults
- `POST /assets/{id}/attributes/propose` (job), `PATCH /assets/{id}/attributes` (confirm/edit)
- `POST /assets/{id}/model3d` (job), `PUT /assets/{id}/model3d` (upload GLB ≤ 25 MB), `POST /assets/{id}/model3d/accept|reject`,
  `PUT /assets/{id}/usdz` (client-exported USDZ)
- `POST /assets/{id}/promote` → CatalogItem from confirmed attributes; `POST /assets/{id}/variants/recolor` {target_hex, name, unit_price?, stock_qty?} (P1)
- `POST /concepts` (multipart inspiration photo) → concept asset + concept item (P1); `GET /portfolio` (never includes concepts)
- `GET|POST /packages`, `GET|PATCH|DELETE /packages/{id}` (P1)

**B5 Previews**
- `POST /previews` {photo_id, scene_id?, brief_id?, mode: catalog|inspiration|region_edit, zone_ids?, elements?,
  palette?, region: {mask_png_b64 | zone_id, instruction}?, variations 1–4, seed?, quality: draft|final} → {generation, job}
- `GET /previews/{generation_id}`, `GET /photos/{id}/previews?scene_id=`
- `GET /images/{id}`, `DELETE /images/{id}`, `POST /images/{id}/zoom` {rect:[x,y,w,h] normalized} → 2× crop (labeled)
- `POST /images/{id}/ratings` {venue_fidelity?, buildable?, comment?}
- `POST /photos/{id}/recolor` {recolors:[{zone_id, hex, strength}], scene_id?} → labeled GeneratedImage(kind=recolor) (sync, < 1 s)
- `GET /images/{id}/export` → labeled image with provenance metadata (+C2PA when configured)

**B6 Events, clients, options, versions, templates**
- `GET|POST /clients`, `GET|PATCH|DELETE /clients/{id}`, `POST /clients/{id}/erase` (UU PDP anonymize; audited), `GET /clients/{id}/export`
- `GET|POST /events` (q, status, venue_id, client_id, date_from, date_to), `GET|PATCH|DELETE /events/{id}`
- `GET /calendar?from=&to=&venue_id=` (P1), `GET /search?q=` (venues, clients, events) (P1)
- `GET|POST /events/{id}/scenes` (from: blank|theme_id|template_id|duplicate_of), `GET|PATCH|DELETE /scenes/{id}`,
  `POST /scenes/{id}/duplicate`, `POST /scenes/{id}/status` {status}
- `GET|POST /scenes/{id}/versions`, `GET /scenes/{id}/versions/{number}`, `POST /scenes/{id}/versions/{number}/restore`
- `GET|POST /scenes/{id}/items`, `PATCH|DELETE /scenes/{id}/items/{item_id}`, `POST /scenes/{id}/items/batch` {base_revision, ops[]}
- `GET /events/{id}/compare?scene_ids=&photo_id=` → per-area aligned images; `POST /events/{id}/approve` {scene_id}
- `GET|POST /templates`, `GET|PATCH|DELETE /templates/{id}`, `POST /scenes/{id}/save-as-template`, `POST /templates/{id}/apply` {event_id, label?} → {scene, fit_report}

**B7 Share & collaboration**
- `GET|POST /events/{id}/share-links`, `PATCH|DELETE /share-links/{id}`, `GET /share-links/{id}/qr.png`
- Public (`/api/v1/public/share/{token}` …, rate-limited): `GET ` (event, visible options, areas, images, labels),
  `POST /unlock` {pin} → {share_session}, `POST /voters` {name, role} → {voter, voter_token}, `GET /me`,
  `PUT /votes` {scene_id, preferred?, rating?}, `DELETE /votes/{scene_id}`, `GET /votes/summary`,
  `GET|POST /comments` {scene_id?, image_id?, photo_id?, x?, y?, body, is_change_request, parent_id?},
  `GET|POST /favorites`, `DELETE /favorites/{image_id}`, `GET /proposal` (when shared)
- Vendor: `GET /events/{id}/comments`, `POST /comments/{id}/replies`, `PATCH /comments/{id}` {status},
  `POST /comments/{id}/convert` (change request → new scene version), `GET /events/{id}/votes/summary`, `GET /inbox`

**B8 BOM, quote, proposal, setup**
- `POST /events/{id}/bom` {scene_id?} (default: approved scene), `GET /events/{id}/boms`, `GET /boms/{id}`,
  `PATCH /boms/{id}/lines/{line_id}` {quantity, override_reason}, `POST /boms/{id}/lines` (manual), `DELETE /boms/{id}/lines/{line_id}` (manual only),
  `POST /boms/{id}/finalize`
- `GET /catalog/items/{id}/availability?date=`, `GET /events/{id}/availability` (P2)
- `POST /quotes` {bom_id, package_id?, discounts[], fees[], tax_rate_bp?, deposit_pct?, valid_days?, notes?}, `GET /events/{id}/quotes`,
  `GET|PATCH /quotes/{id}`, `POST /quotes/{id}/status` {status}, `POST /quotes/{id}/proposal` {locale, scene_ids?, share_with_client} (job),
  `GET /quotes/{id}/proposal` → {status, text, pdf_url}
- `POST /events/{id}/setup-guide`, `GET /events/{id}/setup-guide`, `GET /events/{id}/setup-guide/pdf`,
  `PATCH /checklist-items/{id}` {status, quantity_actual, notes}, `POST /checklist-items/{id}/photo` (multipart, privacy-masked)

**B9 AR, live sync, assist, metrics**
- `GET /scenes/{id}/ar` → AR package (§4.17); `GET /public/share/{token}/scenes/{scene_id}/ar` (view-only)
- `WS /api/v1/ws/scenes/{scene_id}?access_token=&org_id=` or `?share_token=&voter_token=` (protocol §5.9)
- `POST /scenes/{id}/assist` {text, locale} → proposed ops (Gemini function calling; rules fallback) (P1)
- `GET /scenes/{id}/offline-manifest` → URLs to pre-cache (P1); `POST /scenes/{id}/captures` (multipart; "AR preview" watermark) (P1)
- `GET /metrics/pilot?from=&to=` → PRD goal metrics

---------------------------------------------------------------------------------------------------

## 4. JSON shapes

4.1 **OrgSettings**: `{gemini_mode: "auto"|"off", allow_free_tier_photo_use: false, seats_per_table_default: 10,
chair_buffer_pct: 5, deposit_pct_default: 30, quote_valid_days: 14, proposal_terms: {en, id}, preview_default_mode: "catalog"}`

4.2 **Venue.dimensions**: `{width_m, length_m, ceiling_height_m, floor_area_m2}` (all optional floats)

4.3 **Venue.photo_rights** (DV-FR-74): `{owner_name, owner_type: "venue"|"vendor"|"other", license: "own"|"permission"|"unknown",
reuse_allowed: bool, permission_note, permission_doc_key?, recorded_by_user_id, recorded_at}`

4.4 **VenuePhoto.privacy**: `{faces: int, persons: int, masked: bool, method: "yunet"|"haar"|"hog"|"gpu"|..., version: 1, checked_at}`

4.5 **VenuePhoto.camera**: `{f35_mm, horizon_v, camera_height_m, roll_deg, calibrated: bool, source: "exif"|"default"|"user"|"model", calibration?: {...}}`

4.6 **Zone.size**: `{width_m?, depth_m?, height_m?, area_m2?, length_m?, confidence: 0..1, method: "ground_plane"|"twin"|"manual"}`

4.7 **Zone.suggestions**: list of `{element: ElementType, title: {en,id}, reason: {en,id}, source: "gemini"|"rules"}`

4.8 **DesignBrief.structured** (producer B3; consumers B5, B6, B8, F2):
```json
{
  "version": 1, "title": "Red Romance: Jawa Modern", "locale": "id",
  "theme_key": "red_romance", "style_tags": ["modern", "javanese"], "adat": "jawa", "mood": "evening",
  "palette": [{"hex": "#B3001B", "role": "primary", "name": "Merah mawar"}],
  "flowers": [{"type": "rose", "color_hex": "#B3001B", "density": "high"}],
  "materials": ["velvet", "gold metal"],
  "lighting": {"temperature": "warm", "uplight_hex": "#FFB347", "chandeliers": true, "fairy_lights": false, "candles": true, "intensity": "medium"},
  "zones": {"pelaminan": {"elements": [{"element": "backdrop", "params": {"style": "carved_gebyok", "color_hex": "#8B5A2B"}, "catalog_item_ids": [], "notes": ""}], "notes": ""}},
  "catalog_matches": [{"item_id": "…", "variant_id": null, "reason": "red rose arch", "zone": "aisle", "quantity_hint": 1}],
  "notes": "", "source": "gemini", "warnings": []
}
```
Roles: primary|secondary|accent|neutral|metallic. Density: low|medium|high. Palette 2–7 colors. Zone keys are ZoneLabel
values or area names (`tables`, `photo_booth`). Element objects: `{element: ElementType, params: {...}, catalog_item_ids: [], notes}`;
params per element type are defined by `GET /elements/schema` (B3).

4.9 **DesignAsset.real_size**: `{width_m, height_m, depth_m, reference: {dimension, value_m}, method: "manual"|"ar"|"default"}`

4.10 **DesignAsset.attributes**: `{proposed: Attr, confirmed: Attr|null, proposed_by: "gemini"|"rules", confirmed_by, confirmed_at}`
with `Attr = {category, colors: [{hex, name, fraction}], flower_types: [], materials: [], style_tags: [], suitable_zones: [], estimated_materials?: []}`

4.11 **DesignAsset.rights** (DV-FR-87): `{captured_by_user_id, owner_org_id, usage_rights: "own"|"licensed"|"inspiration_only", source: "camera"|"upload"|"inspiration", source_url?, notes?}`
Concept assets always `usage_rights = "inspiration_only"` and are excluded from portfolio and from client-facing catalogs.

4.12 **Event.layout** (PRD 2 import, optional): `{source: "prd2", table_count, tables: [{id, seats, position: [x,y,z]}], stage?: {...}}`

4.13 **Scene.data** (owner B6):
```json
{"palette": ["#hex"], "elements": {"<zone>": [Element]}, "lighting_preset": "day"|"evening",
 "recolors": {"<photo_id>": [{"zone_id": "…", "hex": "#…", "strength": 1.0}]},
 "area_previews": {"<photo_id>": {"image_id": "…", "set_at": "iso", "set_by": "user_id"}},
 "measurements": {"aisle_length_m": null, "ceiling_area_m2": null, "density": "medium"},
 "notes": ""}
```

4.14 **SceneVersion.snapshot**: `{"schema": 1, "scene": {label, name, theme_id, brief_id, status, data}, "brief": {id, structured}|null, "items": [PlacedItem as dict]}`
(restore versions add `"meta": {"restored_from": n, "skipped_items": [ids whose catalog item no longer exists]}`).
Foundation helper `app/services/versioning.py`: `snapshot_scene(db, scene) -> dict`,
`create_version(db, scene, *, message=None, source='manual', user_id=None, voter_id=None, comment_id=None, snapshot=None) -> SceneVersion`
(increments `scene.current_version_number` atomically), `restore_version(db, scene, number, *, user_id, locale=None) -> SceneVersion`
(auto-saves the current state first when it differs from the latest version, rewrites scene name/theme/brief/data +
placed items from the snapshot (item ids kept), bumps revision, creates a new `restore` version (never destructive);
404 `scene.version_not_found`, 409 `scene.version_unsupported`), `bump_revision(scene) -> int`. The caller commits.

4.15 **Template.data**: `{"brief": {...}, "palette": [...], "elements": {...}, "lighting_preset": ..., "items": [{catalog_item_id,
variant_id, space, anchor, zone_label, rel_position: [fx, y, fz] (fractions of venue width/length for venue3d; normalized u,v
for photo), rotation, scale, quantity, shot_type}], "source_venue": {dimensions}}`

4.16 **Quote.proposal**: `{status: "none"|"queued"|"ready"|"failed", locale, text: {intro, concept, closing}, model, pdf_key, generated_at, job_id}`

4.17 **AR package** (B9 → F7):
```json
{"scene": {"id","label","name","status","revision","event_id"}, "options": [{"id","label","name"}],
 "venue": {"id","name","frame_source","dimensions": {}, "frame_meta": {}},
 "twin": {"glb_url": "…", "metadata": {}} | null,
 "markers": [{"id","code","kind","dictionary","size_m","position","rotation","label","is_primary","image_url"}],
 "alignment_points": [{"id","label","position"}],
 "items": [{"id","catalog_item_id","variant_id","name","category","position","rotation","scale",
            "real_size": {"width_m","height_m","depth_m"}, "glb_url": null, "usdz_url": null, "cutout_url": null, "color_hex": null, "locked": false}],
 "lighting_presets": {"day": {"ambient": 0.9, "sun": 1.0, "color": "#ffffff"}, "evening": {"ambient": 0.35, "sun": 0.2, "color": "#ffd8a8", "uplight_hex": "#…"}},
 "can_edit": true, "ws_path": "/api/v1/ws/scenes/<id>"}
```

---------------------------------------------------------------------------------------------------

## 5. Domain algorithms

5.1 **Venue coordinate frame** (DV-FR-100): right-handed, meters, **+Y up**, floor at y = 0. Origin: twin origin (if twin)
else the floor point directly below the primary marker's center. Marker pose = marker center; marker local axes: +X right
along the printed edge, +Y up along the printed edge, +Z out of the printed face. Item pose: `position` = base center on the
floor, `rotation` quaternion `[x,y,z,w]` (normally yaw about Y), `scale` multiplies the real size (1 = real size).
Item/GLB local axes: +Y up, front facing +Z, origin at base center, meters (glTF convention).

5.2 **Alignment** (DV-FR-102): T_xr←venue maps venue coordinates into the XR session's local-floor space.
* Marker: `T_xr←venue = T_xr←marker · inverse(T_venue←marker)`.
* Two points A, B (venue, on floor) tapped as a, b (XR hit-tests on floor): yaw θ = atan2 of (b−a) in XZ minus atan2 of (B−A) in XZ;
  translation `t = mid(a,b) − R_y(θ)·mid(A,B)`; quality error `e = | |b−a| − |B−A| |` → good < 0.05 m, fair < 0.15 m, else poor.
* Drift: warn when the viewer is > 5 m from the nearest marker/alignment point used.

5.3 **Photo placements** (catalog mode): `PlacedItem.space = "photo"`, `position = [u, v]` (normalized base contact point),
`scale = [s, s, s]` (multiplier on the geometry-derived pixel size from the item's real height via §2.12 geometry), `rotation = [deg]`;
draw order = ascending v.

5.4 **BOM quantities** (DV-FR-60/62; code only): inputs `guest_count`, `tables = table_count_override ?? layout.table_count ??
ceil(guest_count / seats_per_table)`, `chairs = ceil(guest_count · (1 + chair_buffer_pct/100))`, measurements from zones / scene.data.measurements.
* per_placement: count of the scene's PlacedItems for that item/variant (sum of `quantity`)
* per_event: `quantity_params.qty` (default 1)
* per_table: `tables · quantity_params.per_table` (default 1)
* per_chair: `chairs · (quantity_params.per_chair ?? 1)`
* per_guest: `guest_count · (quantity_params.per_guest ?? 1)`
* per_meter_aisle: `ceil_to_0.5(aisle_length_m + quantity_params.allowance_m (default 1.0))` (aisle length from the aisle zone `length_m`/`depth_m` or scene measurements)
* per_m2_ceiling: `ceiling_area_m2 · quantity_params.factor_m_per_m2 (default 1.6)` → meters of fabric, rounded up to 0.5
* per_arrangement_stems: `arrangements · stems_per_arrangement[size] · density_mult` with sizes S=15, M=30, L=60 (from quantity_params.size),
  density low 0.7 / medium 1.0 / high 1.4 (brief or scene measurements); arrangements = linked placed items/tables count
Every line stores `basis` (inputs + formula text) so the ±10 % accuracy goal can be audited against checklist actuals.
Stock: `stock_warning` when quantity > stock_qty (variant stock overrides item stock).

5.5 **Quote math** (DV-FR-61): integers, `round_half_up` via Decimal. `line_total = round(qty · unit_price)`;
`subtotal = Σ line_total`; package: `package.price` replaces the matched lines' total if lower (package_discount = matched − price)
or `discount_pct` on matched lines; `discounts[]` = `{label, type: pct|fixed, value}` applied sequentially on the running amount after the package discount;
`discount_total ≤ subtotal`; `fees[]` `{label, amount}` (not discountable); `taxable_base = subtotal − package_discount − discount_total + fees_total`;
`tax_amount = round(taxable_base · tax_rate_bp / 10000)` (0 if org not PKP); `total = taxable_base + tax_amount`;
`deposit_amount = round(total · deposit_pct / 100)`. Quote number `Q-{YYYY}-{NNNN}` per org via `OrgCounter`.

5.6 **Catalog vs inspiration mode** (DV-FR-31): catalog (default) → references = cut-outs of catalog items chosen from the brief's
`catalog_matches` and the scene's photo placements; prompts name only catalog items; providers must not invent other decor.
Inspiration → no references; every image and UI surface is marked "Inspiration, not from catalog".

5.7 **Structure check** (DV-FR-71): on 512-px grayscale copies, `protected = NOT dilate(edit_mask, 2% of width)`;
metrics over protected pixels: mean SSIM (skimage `structural_similarity(full=True)`) and edge F1 (Canny, 3-px tolerance).
`passed = ssim ≥ STRUCTURE_SSIM_MIN and edge_f1 ≥ STRUCTURE_EDGE_F1_MIN` (protected area < 5% → passed with note).
On failure regenerate with a new seed (and strength −0.1) up to `STRUCTURE_MAX_RETRIES`; still failing → paste-back
(generated pixels only inside the feathered edit mask over the original) and record `{pasted_back: true}`.
Stored as `GeneratedImage.structure = {ssim, edge_f1, passed, attempts, pasted_back, protected_fraction}`.

5.8 **Labels & provenance** (DV-FR-70/73): every GeneratedImage (`image_key`) and every export carries the burned-in
"AI preview" badge and XMP provenance; AR/3D captures carry "AR preview". UI additionally overlays the badge.

5.9 **Live sync protocol** (DV-FR-106) over WebSocket, as JSON messages:
* server → client on connect: `{"type":"hello","scene_id","revision","you":{"client_id","name","role","can_edit"},"presence":[...],"items":[...]}`
* client → server: `{"type":"op","op_id","op":"item.add"|"item.update"|"item.remove","item"?:{...},"item_id"?,"patch"?:{position?,rotation?,scale?,variant_id?,locked?}}`,
  `{"type":"presence","pose"?:{"position":[...],"rotation":[...]},"status":"viewing"|"editing"}`, `{"type":"ping"}`
* server → all: `{"type":"op_applied","op_id","by","revision","op","item"?,"item_id"?}`; to sender on failure
  `{"type":"op_rejected","op_id","error":{"code","message"}}`; `{"type":"presence","clients":[...]}`; `{"type":"pong"}`
* Ops require `ar.edit` (vendor); share viewers are read-only. Applied ops persist immediately (PlacedItem + revision bump);
  last-writer-wins per item; ≤ 64 KB per message; ≥ 10 concurrent clients per scene; broadcast latency target ≤ 1 s.

5.10 **Privacy** (DV-FR-03/72, UU PDP) in `app/services/privacy.py` (foundation):
`mask_people(rgb) -> (masked_rgb, report)` runs the privacy provider (YuNet ONNX from `MODELS_DIR` if present, else Haar
frontal + profile cascades; persons via HOG people detector on a ≤ 800 px copy), pixelates+blurs faces (box expanded 25%)
and, if `PRIVACY_BLUR_PERSONS`, blurs person boxes. Every uploaded image (venue photos, references, inspiration/concept photos,
checklist photos, captures) goes through it **before** it is stored; originals are never stored.
`make_safe_image(rgb, report) -> SafeImage` (only masked images can be sent to Gemini). Asset photos of decor items also pass through it.
Prompt safety: `check_instruction(text) -> None | raises BadRequest("safety.people_edit")` rejects requests to add/edit people or faces
(EN/ID patterns such as "add a bride", "change her face", "tambahkan orang", "ganti wajah") while allowing decor terms
("meja tamu", "kursi pengantin", "pelaminan"). Negative prompts always include "people, person, human, face, crowd".
Region edits overlapping detected face boxes are rejected.
Implementation notes: `report` = §4.4 plus `provider`, `degraded`, `persons_blurred`, `detections` (normalized boxes);
store it as `VenuePhoto.privacy`. No detector can run → `ProviderUnavailable("privacy.unavailable")` (never store the image).
`PRIVACY_BLUR_PERSONS` blurs only person detections that are confident or have a face in their head region (the HOG
detector fires on decor). `check_instruction` also rejects *removing* people. `make_safe_image(masked_rgb, report)` refuses
reports without `masked: true` (`UnmaskedImageError`, a `ValueError`), re-checks the downscaled JPEG for residual faces and
records `people_detected`. Region edits call `check_instruction(text)` **and** `ensure_region_allowed(mask, photo.privacy)`;
editors append `with_people_negative(negative_prompt)`.

---------------------------------------------------------------------------------------------------

## 6. Frontend conventions

* Stack: React 19 + TypeScript (strict) + Vite, react-router v7 (`createBrowserRouter`), @tanstack/react-query v5, zustand,
  i18next + react-i18next, Tailwind CSS v4 (`@tailwindcss/vite`), lucide-react icons, clsx, three (+ @types/three),
  @google/model-viewer, vitest + @testing-library/react + jsdom, openapi-typescript (dev), @vitejs/plugin-basic-ssl (HTTPS dev for phones).
* Path alias `@/` → `src/`. Vite dev proxy: `/api` (ws: true) and `/files` → `http://localhost:8100`.
* **Feature registry** (`src/app/featureRegistry.ts`): `import.meta.glob('../features/*/routes.tsx', { eager: true })`;
  each `src/features/<name>/routes.tsx` exports `routes: FeatureRoute[]`:
  ```ts
  interface FeatureRoute { path: string; Component: React.LazyExoticComponent<React.ComponentType> | React.ComponentType;
    layout: 'app' | 'public' | 'bare'; permission?: Permission;
    nav?: { labelKey: string; ns: string; icon: LucideIcon; order: number; permission?: Permission } }
  ```
  `app` = authenticated shell with sidebar/topbar (redirects to /login); `public` = no auth, minimal branded shell (share pages);
  `bare` = full-screen (AR/3D), auth required unless the path starts with `/s/`.
* Route map (owners): `/login`, `/register` [FE0]; `/` dashboard, `/settings`, `/settings/members`, `/settings/ai`, `/metrics`,
  `/profile` [F8]; `/venues`, `/venues/new`, `/venues/:venueId`, `/venues/:venueId/capture`, `/venues/:venueId/photos/:photoId` [F1];
  `/catalog`, `/catalog/items/new`, `/catalog/items/:itemId`, `/catalog/assets/new`, `/catalog/assets/:assetId`, `/catalog/packages`,
  `/catalog/concepts` [F3]; `/clients`, `/clients/:clientId`, `/events`, `/events/calendar`, `/events/new`, `/events/:eventId`,
  `/events/:eventId/options/:sceneId`, `/events/:eventId/compare`, `/events/:eventId/comments`, `/events/:eventId/share`, `/templates`,
  `/search` [F4]; `/events/:eventId/options/:sceneId/studio` (`?photo=`) [F2]; `/events/:eventId/bom`, `/events/:eventId/quotes/:quoteId`,
  `/events/:eventId/setup` [F6]; `/s/:token` [F5]; `/s/:token/ar/:sceneId`, `/events/:eventId/options/:sceneId/3d`,
  `/events/:eventId/options/:sceneId/ar`, `/ar/item/:itemId`, `/live-recolor` [F7].
* i18n: namespaces per feature in `src/i18n/locales/{en,id}/<ns>.json` (auto-loaded via `import.meta.glob`); `common` (FE0)
  holds shared words. Language persisted in localStorage, default `id`; API requests send `Accept-Language`.
* API client (`src/api/client.ts`): `api.get<T>(path, {query, signal})`, `api.post<T>(path, body)`, `api.patch`, `api.put`,
  `api.delete`, `api.upload<T>(path, formData, {onProgress, method})`; base `/api/v1`; attaches `Authorization`, `X-Org-Id`,
  `Accept-Language`; on 401 tries one refresh then logs out; throws `ApiError {status, code, message, details}`.
  `publicApi` variant for share pages (adds `X-Voter-Token` / `X-Share-Session`). Types: `import type { components } from '@/api/schema'`.
* Shared hooks/libs: `useAuth()` {user, org, role, memberships, switchOrg, logout}; `useCan(perm)`; `useJob(jobId)` (polls
  `/jobs/{id}` with backoff until terminal); `useToast()`; `formatIDR`, `formatDate`, `formatMeters`, `formatRelative`;
  `src/lib/recolor` (WebGL2 renderer + Canvas2D fallback implementing §2.12 exactly); `src/lib/color.ts` (hex/OKLab helpers);
  `src/lib/device.ts` (isIOS, isAndroid, supportsWebXR AR/VR, supportsCameraAccess).
* UI kit (`src/components/ui`): Button, IconButton, Input, Textarea, Select, Checkbox, Switch, Field, Card, Badge, Modal, Drawer,
  Tabs, Toast, Spinner, Skeleton, EmptyState, ErrorState (retry), PageHeader, ConfirmDialog, Pagination, ColorInput (hex + swatch),
  FileDrop (drag/drop + camera capture), ProgressBar, Stepper, DataTable, LanguageSwitcher.
  Media (`src/components/media`): `AIImage` (badge overlay "AI preview"/"Inspiration"), `BeforeAfter` (accessible slider),
  `ImagePins` (normalized x,y pins; click to add), `ZoomableImage`.
* Accessibility: keyboard reachable controls, labels, focus rings, `aria-*` on custom widgets, color contrast ≥ 4.5:1.
* Mobile-first for `/s/*`, capture wizards, setup checklist and AR pages.
* Every page handles loading, empty, error (with retry), forbidden (permission) and not-found states.

---------------------------------------------------------------------------------------------------

## 7. Testing & definition of done

* Backend: `tests/conftest.py` (foundation) sets `ENV=test`, temp `DATABASE_URL`/`STORAGE_DIR`, `JOBS_EAGER=true`,
  `WORKER_IN_PROCESS=false`, `GEMINI_API_KEY=""`, `GPU_SERVER_URL=""`. Fixtures: `app`, `client` (TestClient), `db`,
  `owner` (registered org owner → object with `.headers`, `.user_id`, `.org_id`), `make_member(role) -> actor`,
  `other_org` (second org owner), `jpeg_bytes(img)`, `png_bytes(img)`, `synth_venue()` → `(rgb, gt_masks)`,
  `synth_item(kind)` → `(rgb, alpha)`, `create_venue(actor)`, `upload_photo(actor, venue_id, rgb=None)`.
* `tests/synth.py`: deterministic one-point-perspective ballroom generator (ceiling, back wall, side walls, floor/carpet, aisle,
  stage/pelaminan platform, windows, pillars, round tables with white linen, doors) with ground-truth masks per ZoneLabel,
  plus decor items (arch, flower_stand, centerpiece, backdrop_panel, chair) on plain backgrounds with ground-truth alpha.
* Each feature ships `tests/test_<feature>.py`: happy paths, permission/role denials, cross-org 404s, validation errors,
  edge cases (empty, too large, wrong type, conflicts, idempotency), and algorithm unit tests.
* Isolation (conftest): every test gets its own SQLite copy of a template DB and its own storage dir; settings, engines,
  storage and rate limits are reset per test; jobs run inline (`JOBS_EAGER`). ORM factories without the API:
  `from conftest import orm_venue, orm_photo, orm_event, orm_scene, orm_item, register_actor, login_actor, API`.
  The `db` fixture is a separate session: `db.commit()` before calling the API, `db.expire_all()` to see API changes.
* Contract gate: `tests/test_contract_foundation.py` (tables/columns/constraints §2.3, enums §2.4, settings §2.1,
  permission matrix §2.6, documented signatures, foundation endpoints, bilingual error codes, fixture currency) and
  `tests/test_foundation_integration.py` (JSON guard, job error mapping, discovery races, /files headers, CORS).
* Frontend: `vitest` unit tests for libs (recolor CPU path vs fixture values, formatters, alignment math, BOM display helpers);
  typecheck must be clean; `npm run build` must succeed. Mirror checks: `src/lib/contract.test.ts` (enums, permissions,
  enum labels vs `src/lib/__fixtures__/contract.json`) and `src/lib/recolor/vectors.test.ts` (backend recolor vectors).
* Done = tests green, typecheck clean, no TODO/placeholder for P0, bilingual strings, errors handled, docs updated.

---------------------------------------------------------------------------------------------------

## 8. Work packages & ownership

| Pkg | Scope | Owns (create/modify) | PRD |
|---|---|---|---|
| BE0a | Backend core | `backend/{pyproject.toml,requirements*.txt,.env.example}`, `app/main.py`, `app/core/**`, `app/db/**`, `app/schemas/common.py`, `app/storage/**`, `app/jobs/{queue,worker,registry}.py`, `app/services/{access,versioning,catalog_query}.py`, `app/api/routers/{health,auth,org,jobs,meta}.py`, `app/files.py`, `app/scripts/**`, `tests/conftest.py`, `tests/test_foundation_*.py` | DV-FR-94 core |
| BE0b | AI & imaging core | `app/imaging/**`, `app/ai/{base,registry,licenses,gpu_client}.py`, `app/ai/gemini/**`, `app/ai/privacy/**`, `app/services/privacy.py`, `tests/synth.py`, `tests/test_imaging_*.py`, `tests/test_ai_core_*.py` | DV-FR-03/70/72 core |
| FE0 | Frontend shell | everything in `frontend/` except `src/features/**` (FE0 creates `src/features/auth/` only) | None |
| B1 | Venues & capture | `api/routers/venues.py`, `services/venues/**`, `schemas/venues.py`, `i18n/venues.py`, `tests/test_venues*.py` | 01,02,03,04,74,90,94,95,100,102 (markers) |
| B2 | Space understanding | `api/routers/zones.py`, `services/space/**`, `schemas/space.py`, `ai/segmentation/**`, `ai/depth/**`, `jobs/handlers/photo.py`, `i18n/space.py`, `tests/test_space*.py` | 10,11,12,13 |
| B3 | Themes & briefs | `api/routers/themes.py`, `services/themes/**`, `schemas/themes.py`, `i18n/themes.py`, `tests/test_themes*.py` | 20,21,22,23,26,27 |
| B4 | Catalog & assets | `api/routers/catalog.py`, `services/catalog/**`, `schemas/catalog.py`, `ai/cutout/**`, `ai/model3d/**`, `jobs/handlers/assets.py`, `i18n/catalog.py`, `tests/test_catalog*.py` (+ may extend `services/catalog_query.py`) | 30,31,32,33,80–87 |
| B5 | Preview pipeline | `api/routers/previews.py`, `services/previews/**`, `schemas/previews.py`, `ai/edit/**`, `ai/upscale/**`, `ai/quality/**`, `jobs/handlers/previews.py`, `i18n/previews.py`, `gpu_server/**`, `tests/test_previews*.py` | 24,25,31,40,41,70,71,72,73 |
| B6 | Events & scenes | `api/routers/events.py`, `services/events/**`, `schemas/events.py`, `i18n/events.py`, `tests/test_events*.py` | 50,52,91,92,93,94,96 |
| B7 | Share & collaboration | `api/routers/share.py`, `services/share/**`, `schemas/share.py`, `i18n/share.py`, `tests/test_share*.py` | 51,52,53,54,94 |
| B8 | BOM, quote, setup | `api/routers/quotes.py`, `services/quotes/**`, `schemas/quotes.py`, `jobs/handlers/quotes.py`, `i18n/quotes.py`, `tests/test_quotes*.py` | 60,61,62,63,64 |
| B9 | AR & sync | `api/routers/ar.py`, `services/ar/**`, `schemas/ar.py`, `i18n/ar.py`, `tests/test_ar*.py` (+ metrics) | 100–112 (server side), goals metrics |
| F1 | Venues UI | `src/features/venues/**`, `src/i18n/locales/*/venues.json` | 01–04,10–13,74,90,95,102 |
| F2 | Theme studio UI | `src/features/studio/**`, `locales/*/studio.json` | 20–27,31,40,41,70 |
| F3 | Catalog UI | `src/features/catalog/**`, `locales/*/catalog.json` | 30–33,80–87 |
| F4 | Events UI | `src/features/events/**`, `locales/*/events.json` | 50,52,53,91–93,96 |
| F5 | Client share UI | `src/features/share/**`, `locales/*/share.json` | 51–54 |
| F6 | Quote & setup UI | `src/features/quotes/**`, `locales/*/quotes.json` | 60–64 |
| F7 | 3D / AR / live recolor UI | `src/features/ar/**`, `locales/*/ar.json`, `public/sw.js` | 42–44,100–112 |
| F8 | Dashboard, settings, metrics | `src/features/{dashboard,settings}/**`, `locales/*/{dashboard,settings}.json` | 94, goals |
