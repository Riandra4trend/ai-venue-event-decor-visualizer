# Decor Visualizer API

FastAPI backend, database job queue and imaging pipeline of the decor visualizer. The API serves `/api/v1/*`, the signed `/files/*` proxy and two health endpoints; a separate worker process runs background jobs.

## Run locally

From `backend/` in PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8100 --reload --no-access-log
```

`--no-access-log` matters: uvicorn's own access log prints every path with its query string, which carries WebSocket access tokens and file signatures. The application writes its own access line instead (see Logging). The app also switches uvicorn's access logger off when it starts, so a forgotten flag does not leak, but keep the flag in every run command.

With `WORKER_IN_PROCESS=true` (the development default) jobs run inside the API process. Elsewhere run the worker on its own:

```powershell
.\.venv\Scripts\python.exe -m app.jobs.worker
```

## Checks

```powershell
.\.venv\Scripts\python.exe -m pytest -q -m "not slow and not gpu and not gemini"
.\.venv\Scripts\python.exe -m ruff check .
```

## Logging

Logs go to stdout only; collecting them is the platform's job (the Docker log driver on the host).

| Setting | Empty means | Values |
|---|---|---|
| `LOG_LEVEL` | `INFO` in production, `DEBUG` elsewhere | `CRITICAL`, `ERROR`, `WARNING`, `INFO`, `DEBUG` |
| `LOG_FORMAT` | `json` in production, `text` elsewhere | `json` (one object per line), `text` (readable) |

Every JSON line carries `ts`, `level`, `logger`, `event`, `msg`, `request_id`, `service` (`decor-api` or `decor-worker`), `version`, `env`, plus `exc` with the traceback when there is one and any structured fields of the call. uvicorn's own loggers go through the same handler.

- One access line per request (`event: http.request`, or `ws.session` for WebSockets) with the method, the route template (`/api/v1/venues/{venue_id}`), status and duration. The query string is never logged
- Health probes log their access line at debug level, and warnings that repeat while a dependency is down (database polls, storage, AI providers) are throttled to one per interval with a count of the suppressed ones
- Every message, structured field and traceback passes through `app/core/log_redact.py` first: authorization and cookie values, passwords, tokens (`access_token`, `refresh_token`, `share_token`, voter tokens), secrets, API keys, file signatures (`sig`), credentials inside URLs such as `DATABASE_URL` and `S3_ENDPOINT_URL`, share tokens in paths, email addresses, phone numbers and SQL parameters
- PostgreSQL engines are created with `hide_parameters=True`, so database errors never carry bound values in the first place
- Background jobs log with the request id `job-<id>`

Redaction covers the patterns above. It is not a licence to log a secret: a new field with a new name is only covered once it is added there.

## Errors

Every error response has one shape:

```json
{"error": {"code": "venue.not_found", "message": "Venue tidak ditemukan.", "details": null, "request_id": "4f1c..."}}
```

- `code` is stable and meant for programs, `message` is localized (`?lang=` or `Accept-Language`, Indonesian by default) and `request_id` equals the `X-Request-ID` response header
- Validation errors (422 `validation_error`) list `details[] = {loc, msg, type}` where `msg` is localized from the Pydantic error type (`validation.*` messages in `app/core/validation_messages.py`)
- Unexpected exceptions become 500 `internal_error`; the traceback is logged once with the request id and nothing about it reaches the client
- For 5xx application errors the client only receives the detail keys `kind`, `providers` (names with a reason code such as `not_configured` or `model_missing`) and `model`. Everything else (provider bodies, internal paths, setting names, exception text) is logged, never returned. Failed jobs store the same reduced details

## Health and version

| Endpoint | Purpose |
|---|---|
| `GET /api/healthz` | Liveness: the process answers. Checks no dependency, so a database outage never restarts it |
| `GET /api/health` | Readiness: pings the database and answers 503 when it is down |

Both report `version` and nothing about the environment or the modules that failed to load. The version comes from the root `package.json`, else the `APP_VERSION` environment variable (set by the Docker image), else the package version. The interactive docs (`/api/docs`, `/api/openapi.json`) are only served outside production; `python -m app.scripts.export_openapi` exports the schema in any environment.

## Docker image

```sh
docker build --build-arg APP_VERSION="$(node -p "require('../package.json').version")" -t decor-visualizer-api backend
```

The build context is `backend/`; `.dockerignore` keeps `data/`, `.venv`, tests and every `.env` file out of it. The image runs as a non-root user on Python 3.13 with `ENV=production` and `LOG_FORMAT=json`, keeps local state in the `/data` volume, and starts:

```sh
python -m uvicorn app.main:app --host 0.0.0.0 --port 8100 --no-access-log --no-proxy-headers --timeout-graceful-shutdown 20
```

The same image runs the worker (`python -m app.jobs.worker`) and the one-off schema bootstrap (`python -m app.scripts.init_db`, run once before the first API start and after model changes until migrations exist). Its health check calls `/api/healthz`; disable it for the worker and the init job, which have no HTTP listener.

## Production behind Cloudflare

The API cannot run on Cloudflare Workers. The planned setup:

- The web app is served by Cloudflare at `decor.weaveward.com`; its Worker proxies `/api/*` and `/files/*` to the API, including WebSocket upgrades
- The API, the worker and `init_db` run from this image on a DigitalOcean Droplet with Docker Compose (DigitalOcean App Platform with a web and a worker component also works)
- A Cloudflare Tunnel (`cloudflared` next to the API) publishes the API as `decor-api.weaveward.com`, routing that hostname to `http://api:8100`. The Droplet opens no inbound port for the API, which is what locks the origin to Cloudflare
- PostgreSQL is a managed database (`DATABASE_URL`); files live in Cloudflare R2 or DigitalOcean Spaces through `STORAGE_BACKEND=s3` with `S3_BUCKET`, `S3_ENDPOINT_URL`, `S3_REGION` (`auto` for R2), `S3_ACCESS_KEY` and `S3_SECRET_KEY`

Required production settings: `ENV=production`, `SECRET_KEY` (at least 32 characters), `DATABASE_URL`, the S3 settings above, `PUBLIC_BASE_URL` and `FRONTEND_BASE_URL` (both `https://decor.weaveward.com`, since files and links are served through the web origin) and `CORS_ORIGINS=https://decor.weaveward.com`. `WORKER_IN_PROCESS=false` with the separate worker.

### Client addresses

Rate limits (login, registration, share links) and audit rows need the visitor's address, not the tunnel's. When the TCP peer is listed in `TRUSTED_PROXY_IPS` (addresses or CIDR ranges, `*` for any), the API takes the address from the `CF-Connecting-IP` header, which Cloudflare sets and a visitor cannot forge through Cloudflare. The image defaults `TRUSTED_PROXY_IPS` to the private ranges, which covers `cloudflared` on the Compose network, and runs uvicorn with `--no-proxy-headers`, so a client-supplied `X-Forwarded-For` is ignored and `FORWARDED_ALLOW_IPS` is not needed. Never publish port 8100 to the internet with that default; behind App Platform, where the origin stays reachable directly, set `TRUSTED_PROXY_IPS` empty unless the origin is restricted to Cloudflare.

### Limits to plan for

- One API process: the rate limiter and the AR live-sync rooms are in memory, so do not scale the API horizontally without moving them to a shared store
- Cloudflare accepts request bodies up to 100 MB on the Free and Pro plans, below the API's own whole-request limit, so very large multi-file uploads fail at the edge first
- OpenCV and onnxruntime need roughly 2 to 4 GiB of memory; there is no GPU, so `GPU_SERVER_URL` stays empty unless a separate GPU host is added
