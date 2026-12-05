# Deployment

How a commit becomes the running app at `https://decor.weaveward.com`, and what each piece needs. Logging is covered in [operations/logging.md](operations/logging.md).

## The shape

```
browser
  |  https://decor.weaveward.com
  v
Cloudflare Worker  (frontend/wrangler.jsonc)
  |-- static assets: the built SPA in frontend/dist, with the single-page-application fallback
  |-- /api/* and /files/*, WebSockets included: forwarded to API_ORIGIN
  v
https://decor-api.weaveward.com  (public hostname of a Cloudflare Tunnel)
  |  the tunnel, opened outbound by cloudflared on the host
  v
DigitalOcean Droplet  (docker-compose.prod.yml)
  |-- cloudflared
  |-- api       uvicorn on :8100, exactly one process
  |-- worker    python -m app.jobs.worker
  |-- init-db   one-off, runs before api and worker start
  |
  |--> DigitalOcean Managed PostgreSQL  (private network, TLS)
  |--> Cloudflare R2 or DigitalOcean Spaces  (S3 API, private bucket)
```

Why this shape:

- The frontend expects the API on its own origin: the API base is `/api/v1`, signed file URLs are relative (`/files/...`) and the live sync WebSocket URL is built from `window.location.host`. The Worker keeps all of it on `decor.weaveward.com`, so the frontend needs no change and no CORS is involved
- The backend cannot run on Cloudflare Workers. It is Python with OpenCV, onnxruntime, worker threads and a WebSocket hub, and it needs 2 to 4 GiB of memory while a preview runs. It runs as containers on one DigitalOcean host
- The host publishes no port. cloudflared dials out to Cloudflare, so the Droplet's firewall only has to allow SSH

## One API instance

The API keeps two pieces of state in its own memory:

- The live sync rooms of the AR and 3D editor (`backend/app/services/ar/live.py`). Every client of a scene has to reach the same process to see the others' edits
- The rate limiter (`backend/app/core/ratelimit.py`). A second process would count separately and double every limit, the login limit included

So production runs exactly one API container with one uvicorn process. Never add `--workers`, never scale the `api` service, and never point a second host at the same tunnel. A second instance first needs that state in a shared store such as Redis. The job worker has no such state: it claims jobs from the database with `FOR UPDATE SKIP LOCKED`, so more worker containers are safe.

A deploy restarts the API, which drops open WebSockets and in-flight requests for a few seconds while the new container starts. Deploy at a quiet hour.

## Versions and probes

The root `package.json` version names a build. `make version` prints it, `make image` and `make prod-up` tag the backend image with it and bake it in as `APP_VERSION` (the image is built from `backend/` and does not contain the root file), and the API reports it:

| Probe | Meaning |
|---|---|
| `GET /api/healthz` | Liveness: the process answers. The image's `HEALTHCHECK` uses it |
| `GET /api/health` | Readiness: also pings the database, and answers 503 while it is unreachable. The compose health check uses it |

Both are public, so they report the status and the version but never the environment, module names or error text. After a deploy, `curl -s https://decor.weaveward.com/api/health` shows the version that is actually serving.

The web build writes the same version to `/health.json`, and the app's `/health` page shows it next to the API's. Two different versions there mean the two halves were deployed out of step.

## Database

DigitalOcean Managed PostgreSQL, version 17, in the same region and VPC as the Droplet.

- Add the Droplet to the cluster's trusted sources and use the private network connection string, with `sslmode=require`, as `DATABASE_URL`. The backend rewrites `postgresql://` to its psycopg 3 driver
- Each process opens up to 30 connections (a pool of 10 plus 20 overflow, `backend/app/db/session.py`), so the API and the worker together can hold 60. Check the cluster's connection limit in the control panel, because a small node allows fewer. Either size the node for it or put a DigitalOcean connection pool in session mode in front and point `DATABASE_URL` at the pool
- DigitalOcean backs managed clusters up daily and offers point-in-time recovery. Check the retention of the chosen plan, and restore into a new cluster once before go-live, so the procedure has been seen working

**Schema.** The API does not create tables in production, and there are no migrations yet: Alembic is a dependency and `docs/ARCHITECTURE.md` plans for it, but `backend/alembic/` does not exist. `python -m app.scripts.init_db` creates every missing table and runs the start-up hooks, such as the theme presets; it never alters or drops anything. The `init-db` service runs it before the API and the worker start, on every `make prod-up`, and `make prod-init-db` runs it on its own.

That covers a release that only adds tables. A change to an existing table (a new column, a changed type, a dropped column) needs Alembic first. It does not block the first deploy, but it blocks the first such change after go-live.

## Object storage

Production keeps uploads, previews, PDFs and exports in a private bucket through the S3 backend (`STORAGE_BACKEND=s3`).

- **Cloudflare R2**: create a bucket and an API token with object read and write on that bucket only. `S3_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com`, `S3_REGION=auto`
- **DigitalOcean Spaces**: create a Space in the Droplet's region and a Spaces access key. `S3_ENDPOINT_URL=https://<region>.digitaloceanspaces.com`, `S3_REGION=<region>`, for example `sgp1`

Keep the bucket private. Browsers never fetch from it: every file goes through a signed, expiring `/files/...` URL that the API checks and serves itself (`docs/ARCHITECTURE.md` §2.7). The `/data` volume on the host holds only the optional model files and is not a backup target.

## The host

A Droplet with at least 4 GB of memory, Ubuntu 24.04 LTS, in the database's region and VPC. For users in Indonesia the nearest DigitalOcean region is Singapore (SGP1).

1. Create the Droplet with your SSH key and attach a Cloud Firewall that allows inbound SSH from your own address only. No inbound HTTP or HTTPS rule is needed, because the tunnel connects outbound
2. Install Docker Engine with the compose plugin from Docker's apt repository, and `make` (`sudo apt install make`)
3. Clone the repository with a read-only deploy key, then `cp .env.production.example .env.production` and fill it in. The variables are listed below
4. Run `make prod-up`. It builds the image tagged with the root version, runs `init-db` against the managed database, then starts the API, the worker and cloudflared
5. Create the first account: `make prod-user ARGS='--email owner@example.com --full-name "Owner" --org-name "Studio"'`. It prompts for the password
6. Optionally run `make prod-models`, which downloads the YuNet face detector and the FSRCNN upscaler into the data volume. Without them the privacy filter falls back to the Haar cascades bundled with OpenCV

## The tunnel: decor-api.weaveward.com

1. In the Cloudflare Zero Trust dashboard, under Networks, create a Cloudflare Tunnel of type Cloudflared, for example `decor-api`
2. Copy the token from the install command into `CLOUDFLARE_TUNNEL_TOKEN` in `.env.production`. Only the `cloudflared` container receives it; it runs `tunnel --no-autoupdate run` with an image tag pinned in `docker-compose.prod.yml`, which Dependabot keeps current
3. Route a public hostname to the API (a "public hostname", or a "published application route" in newer dashboards): subdomain `decor-api`, domain `weaveward.com`, service type HTTP, URL `api:8100`. Cloudflare creates the proxied DNS record

**Client addresses.** The API takes the client address from `CF-Connecting-IP`, and only when the request comes from a trusted proxy (`TRUSTED_PROXY_IPS`, private ranges in the image, which covers cloudflared on the compose network). Cloudflare sets that header at its edge and a client cannot forge it. When the Worker forwards a request to `decor-api.weaveward.com`, which is in the same zone, Cloudflare derives `CF-Connecting-IP` from the Worker's `x-real-ip`, so the Worker sets `x-real-ip` (and `X-Forwarded-For`) to the incoming `CF-Connecting-IP` and drops any value the visitor sent. That is what the login rate limit and the audit log rely on.

**Not indexed either.** The API answers `/robots.txt` with `Disallow: /` and sends `X-Robots-Tag: noindex, nofollow` on every response, so the tunnel hostname stays out of search results even though it is public.

**Recommended: close the API to direct traffic.** The tunnel hostname is public, so anyone can call the API without going through the Worker. To allow only the Worker, add a self-hosted Cloudflare Access application for `decor-api.weaveward.com` whose policy action is Service Auth with a service token, and have the Worker send that token's `CF-Access-Client-Id` and `CF-Access-Client-Secret` headers, stored as Worker secrets. Do this only once the Worker sends them, because Access would otherwise block the app itself.

## The frontend Worker: decor.weaveward.com

`frontend/wrangler.jsonc` defines the Worker `decor-visualizer-web`. It serves the built SPA from `frontend/dist` as static assets with the single-page-application fallback, and runs the code in `frontend/worker/` first for `/api/*` and `/files/*`:

- It forwards those requests, WebSocket upgrades included, to `API_ORIGIN` (`https://decor-api.weaveward.com`)
- It answers with the JSON error envelope (`service_unavailable`, status 503) when the API cannot be reached, so the app shows a "service unavailable" message instead of a confusing parse error
- The app is private and login-gated, so it must never be indexed: `robots.txt` disallows everything and every response carries `X-Robots-Tag: noindex`, from `frontend/public/_headers` for the static files and from the Worker for proxied responses
- `decor.weaveward.com` is declared as the Worker's custom domain, and the `workers.dev` address and preview URLs are switched off, so the app has no second public address
- Workers observability keeps the Worker's own logs, with query strings redacted

To deploy:

1. Give wrangler credentials: `CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID` in the environment, from an API token created with the "Edit Cloudflare Workers" template and limited to the account and the `weaveward.com` zone. On a machine with a browser, `wrangler login` works too
2. Run `make deploy-web`. It builds the SPA, which writes the root version to `dist/health.json`, and runs `wrangler deploy` with that version as the Worker's `APP_VERSION`. The first deploy also creates the custom domain's DNS record and certificate

## Environment variables

### On the host, in `.env.production`

| Variable | Required | Value |
|---|---|---|
| `SECRET_KEY` | Yes | At least 32 random characters. It signs access tokens, signed file URLs and share sessions, so changing it signs everyone out and breaks every issued link |
| `DATABASE_URL` | Yes | The managed PostgreSQL private connection string with `sslmode=require` |
| `S3_ENDPOINT_URL` | Yes | R2 or Spaces endpoint, see [Object storage](#object-storage) |
| `S3_BUCKET` | Yes | The private bucket |
| `S3_ACCESS_KEY`, `S3_SECRET_KEY` | Yes | A key limited to that bucket, with read and write |
| `S3_REGION` | No, `auto` | `auto` for R2, the region (`sgp1`) for Spaces |
| `CLOUDFLARE_TUNNEL_TOKEN` | Yes | The tunnel token; only cloudflared receives it |
| `PUBLIC_BASE_URL` | No, `https://decor.weaveward.com` | Absolute base for links inside PDFs and QR codes. The Worker serves `/files` on the app's origin, so this is the app's address |
| `FRONTEND_BASE_URL` | No, `https://decor.weaveward.com` | Base of share links and their QR codes |
| `CORS_ORIGINS` | No, `https://decor.weaveward.com` | Browsers reach the API on the app's own origin through the Worker, so this only names the app |
| `DECOR_API_IMAGE` | No, `decor-visualizer-api` | A registry image to run instead of building `backend/` on the host |

`APP_VERSION` is not set by hand: the Makefile reads it from the root `package.json`, and `docker-compose.prod.yml` refuses to run without it.

### Fixed by `docker-compose.prod.yml` or the image

| Variable | Value | Why |
|---|---|---|
| `ENV` | `production` | Requires `SECRET_KEY`, hides `/api/docs` and `/api/openapi.json`, and leaves table creation to `init-db` |
| `STORAGE_BACKEND` | `s3` | The host's disk is not a store for uploads |
| `WORKER_IN_PROCESS` | `false` | The `worker` service runs the jobs |
| `JOBS_EAGER` | `false` | Jobs never run inline in production |
| `DATA_DIR`, `MODELS_DIR` | `/data`, `/data/models` | The `decor-data` volume, which holds only the optional model files |
| `LOG_FORMAT` | `json` | One JSON object per line; set `text` in `.env.production` only to read logs by eye for a while |
| `TRUSTED_PROXY_IPS` | Private ranges, from the image | Peers whose `CF-Connecting-IP` names the client. On the compose network that is cloudflared |
| `APP_VERSION` | The root version, baked in at build time | Reported by `/api/health` and on every log line |

`FILES_URL_PREFIX` stays at its default `/files`, because the Worker forwards exactly `/files/*`. `STORAGE_DIR` is only read by the local storage backend.

### Optional backend settings

Set in `.env.production` to change them; `docker-compose.prod.yml` passes each of these through when it is set, and the backend default applies otherwise. `backend/.env.example` describes each one.

| Variable | Default | Notes |
|---|---|---|
| `LOG_LEVEL` | `info` in production | `debug` only briefly, see [logging](operations/logging.md#level) |
| `ACCESS_TOKEN_TTL_MIN` | `720` | Access token lifetime in minutes |
| `REFRESH_TOKEN_TTL_DAYS` | `30` | |
| `SIGNED_URL_TTL_SEC` | `3600` | Lifetime of a signed `/files` URL |
| `WORKER_CONCURRENCY` | `2` | Job threads in the worker. A preview needs memory, so raise it with the Droplet's size |
| `JOB_STALE_SEC` | `120` | A running job without a heartbeat for this long goes back to the queue |
| `JOB_MAX_ATTEMPTS` | `3` | |
| `MAX_UPLOAD_MB` | `25` | Per file. See the Cloudflare body limit below |
| `MAX_IMAGE_SIDE` | `2048` | Stored photos are resized to this long side |
| `PREVIEW_SIZE` | `1024` | Long side of generated previews |
| `GEMINI_API_KEY` | Empty | Empty keeps every Gemini feature on its rule-based fallback |
| `GEMINI_MODEL_FLASH`, `GEMINI_MODEL_LITE` | `gemini-3.8-flash`, `gemini-3.5-flash-lite` | |
| `GEMINI_TIER` | `free` | On the free tier a photo is sent only when the organization allows it, and always privacy-masked |
| `GEMINI_TIMEOUT_SEC` | `30` | |
| `AI_SEGMENTATION`, `AI_DEPTH`, `AI_EDIT`, `AI_UPSCALE`, `AI_PRIVACY`, `AI_CUTOUT`, `AI_MODEL3D`, `AI_QUALITY` | `auto` | Provider per capability |
| `GPU_SERVER_URL`, `GPU_SERVER_TOKEN`, `GPU_TIMEOUT_SEC` | Empty, empty, `120` | The GPU server is not part of this repository. Leave the URL empty and the CPU providers do the work |
| `ALLOW_NONCOMMERCIAL_MODELS` | `false` | Keep it `false`: it is what refuses a model without a commercial licence in production |
| `STRUCTURE_SSIM_MIN`, `STRUCTURE_EDGE_F1_MIN`, `STRUCTURE_MAX_RETRIES` | `0.80`, `0.55`, `2` | Structure check of generated previews |
| `PRIVACY_BLUR_PERSONS` | `true` | |
| `RATE_LIMIT_PUBLIC_PER_MIN`, `RATE_LIMIT_LOGIN_PER_MIN` | `120`, `10` | Per client address, held in the API's memory |
| `DEFAULT_LOCALE`, `DEFAULT_TIMEZONE`, `DEFAULT_TAX_RATE_BP` | `id`, `Asia/Jakarta`, `1100` | |
| `C2PA_CERT_PATH`, `C2PA_KEY_PATH` | Empty | Paths inside the container. Signing exports also needs the files mounted read-only, which `docker-compose.prod.yml` does not do yet |

### Cloudflare Worker

| Variable | Where it is set | Value |
|---|---|---|
| `API_ORIGIN` | `frontend/wrangler.jsonc` | `https://decor-api.weaveward.com` |
| `APP_ENV` | `frontend/wrangler.jsonc` | `production`, which switches the Worker's log lines to JSON at `info` |
| `APP_VERSION` | The deploy script | The root version, read from the build's `dist/health.json` |
| `LOG_LEVEL` | Optional, as a Worker variable | `info` by default in production |

### Frontend build

None is needed. `VITE_API_BASE` stays unset so the app calls `/api/v1` on its own origin, and `VITE_LOG_LEVEL` is optional (`info` by default in a production build). `VITE_HTTPS` and `VITE_API_PROXY_TARGET` only affect the development server.

### Deploying the Worker

`CLOUDFLARE_API_TOKEN` and `CLOUDFLARE_ACCOUNT_ID`, in the environment of whoever runs `make deploy-web`. Never commit them.

## Releasing a change

1. The change bumps the root version, as every change does (`AGENTS.md`)
2. Backend: on the host, `git pull` and then `make prod-up`. `init-db` runs first, then the API and the worker restart on the new image while cloudflared keeps its connection
3. Check `curl -s https://decor.weaveward.com/api/health`: the `version` is the new one and the `status` is `ok`
4. Frontend: `make deploy-web` from a checkout of the same commit
5. When the two halves depend on each other, deploy the backend first if the frontend calls something new, and the frontend first if the backend removes something the old frontend still calls

## Rollback

- Backend: check out the previous release on the host and run `make prod-up`. The previous image is still there under its version tag, and `init-db` only ever adds tables, so the older code runs on the newer schema
- Frontend: roll back to the previous deployment in the Cloudflare dashboard (Workers & Pages, the Worker, Deployments), or run `make deploy-web` from the previous commit
- Confirm with `/api/health`, which reports the version that is actually serving

## Limits to know

- Cloudflare accepts request bodies up to 100 MB on the Free and Pro plans. The API itself accepts up to 250 MB per request (ten times `MAX_UPLOAD_MB`) so that several photos can go in one upload, which means the largest uploads are refused by Cloudflare with 413 before they reach the API. Keep a single request under 100 MB, for example by uploading fewer photos at a time
- Cloudflare waits at most 100 seconds for a response before it answers 524. Slow work already runs as jobs; keep synchronous endpoints well inside that
- Cloudflare closes an idle WebSocket, so a live sync client keeps its connection open with the protocol's `ping` message (`docs/ARCHITECTURE.md` §5.9)
- A signed file URL expires after `SIGNED_URL_TTL_SEC`, one hour by default

## Running the production shape locally

`docker-compose.yml` runs the same image with `ENV=production` against a local Postgres, which publishes no port, and local file storage in a volume:

1. `cp .env.example .env` and set `SECRET_KEY` and `POSTGRES_PASSWORD`
2. `make up` builds the image, runs `init-db`, then starts the API on `127.0.0.1:8100` and the worker
3. `make web` in another terminal serves the frontend on port 5173, proxying `/api` and `/files` to that API
4. `make logs` follows the logs, and `make down` stops everything and keeps the volumes

## Alternative: DigitalOcean App Platform

The same image also fits App Platform, which takes over the host, the restarts and the deploys. The compose files above do not apply there, so recreate the same shape in the app spec:

- A service built from `backend/Dockerfile` with internal port 8100 only, no public route, and one instance with autoscaling off (see [One API instance](#one-api-instance))
- A worker component from the same image with the run command `python -m app.jobs.worker`
- A pre-deploy job from the same image with the run command `python -m app.scripts.init_db`
- A worker component running `cloudflare/cloudflared` with `tunnel --no-autoupdate run`, with the tunnel's public hostname pointing at the service's internal address
- The managed database attached, and the variables above as encrypted app-level environment variables

## Before the first public deploy

- [ ] The managed database restore has been rehearsed once
- [ ] `SECRET_KEY` is new and stored only in `.env.production` and the password manager
- [ ] The bucket is private and its key is limited to that bucket
- [ ] `https://decor.weaveward.com/robots.txt` disallows everything, and responses carry `X-Robots-Tag: noindex`
- [ ] `https://decor.weaveward.com/api/health` reports the expected version through the Worker
- [ ] Alembic is set up before the first change to an existing table
- [ ] Cloudflare Access closes `decor-api.weaveward.com` to everything but the Worker, once the Worker sends the service token
