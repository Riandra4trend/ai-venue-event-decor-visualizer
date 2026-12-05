# AI Venue & Event Decor Visualizer

Private project source for venue capture and event decor previews. The repository contains a FastAPI backend, background-job and imaging modules, and a React/Vite frontend. Product plans and implementation notes live in `docs/`; those plans are not a claim that every planned feature is complete. The rules for contributors and coding agents are in [AGENTS.md](AGENTS.md).

## Local development

Requirements: Python 3.12 or newer compatible with the dependency wheels (the backend image uses 3.13), Node.js 22.12 or newer with npm, and GNU make for the `make` targets. Every command runs from the repository root; nothing changes into `backend/` or `frontend/`. `make help` lists every target.

With make:

```sh
make install                          # backend/.venv with the test dependencies, and frontend/node_modules
cp backend/.env.example backend/.env
make api                              # API on http://127.0.0.1:8100, reloading on change
make web                              # in a second terminal: the web app on http://localhost:5173
```

Without make, in PowerShell from the repository root:

```powershell
python -m venv backend\.venv
backend\.venv\Scripts\python.exe -m pip install -r backend\requirements-dev.txt
Copy-Item backend\.env.example backend\.env
backend\.venv\Scripts\python.exe -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8100 --reload --reload-dir backend\app --no-access-log
```

And in a second terminal:

```powershell
npm --prefix frontend ci
npm --prefix frontend run dev
```

The API runs with `--no-access-log` because uvicorn's access line would print query strings, where signed file URLs and the live sync WebSocket carry their credentials. The application writes its own access line instead, with the route template and the request id ([docs/operations/logging.md](docs/operations/logging.md)).

Open <http://localhost:5173>. Vite proxies `/api` and `/files` to the backend on port 8100. Override `VITE_API_PROXY_TARGET` if you change that port. The frontend needs no environment file; `frontend/.env.example` lists the optional development settings, including the HTTPS setting that camera and AR development on a phone may need.

Local application data and the development signing key are created beneath `backend/data/`. Keep that directory and real environment files private. Optional Gemini/GPU features require separate provider configuration; CPU development does not provision those services.

In development the API also runs the job worker in its own process (`WORKER_IN_PROCESS=true`). To run it separately, set that to `false` in `backend/.env` and start `make worker`.

Optional CPU model download: `make models`, or in PowerShell:

```powershell
$env:PYTHONPATH = "backend"
backend\.venv\Scripts\python.exe -m app.scripts.download_models
```

The downloader installs optional YuNet/FSRCNN files into the configured models directory. Heavy GPU dependencies are separate in `backend/requirements-gpu.txt`; review existing provider and model licence rules before using them.

## Checks

```sh
make test-backend                     # backend tests without the slow, gpu and gemini markers
make typecheck                        # frontend typecheck
make test-web                         # frontend unit tests
make build                            # frontend production build
make dashes                           # fails when a tracked or new file contains an em dash
make check                            # all of the above, as CI runs them
```

Without make, in PowerShell from the repository root:

```powershell
backend\.venv\Scripts\python.exe -m pytest -c backend\pyproject.toml --rootdir backend backend\tests -m "not slow and not gpu and not gemini"
npm --prefix frontend run typecheck
npm --prefix frontend test
npm --prefix frontend run build
```

CI runs the same targets on every pull request and on `main` (`.github/workflows/ci.yml`). After `lefthook install`, `lefthook.yml` runs them before each push.

## Version

The root `package.json` version is the single source of truth, and every change bumps it (patch for a fix, chore or docs change, minor for a feature, major for a breaking change). The API reports it at `/api/health` and `/api/healthz`, the web app at `/health.json` and on its `/health` page next to the API's, and the backend image is tagged with it. `make version` prints it.

## Production-like run and deployment

`make up` runs the backend image with `ENV=production`, its job worker and Postgres through `docker-compose.yml` (copy `.env.example` to `.env` first). The API listens on `127.0.0.1:8100`, so `make web` works against it, and the database publishes no port.

Production is `https://decor.weaveward.com`: a Cloudflare Worker serves the built frontend and forwards `/api` and `/files` to the API, which runs on DigitalOcean (`docker-compose.prod.yml`) behind a Cloudflare Tunnel at `decor-api.weaveward.com`. The app is private and is never indexed. [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) has the steps and every production variable.

## Documentation

| Document | Answers |
|---|---|
| [AGENTS.md](AGENTS.md) | The rules a contributor or an agent works under, and which file to read before what |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | The binding contract: settings, data model, enums, errors, permissions, storage, jobs, AI providers, API catalog |
| [docs/FOUNDATION_NOTES.md](docs/FOUNDATION_NOTES.md) | Helper signatures, test fixtures and pitfalls of the foundation |
| [docs/PRD.md](docs/PRD.md) | The product requirements (DV-FR-xx) |
| [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md) | Cloudflare, DigitalOcean, releases, rollback and every production variable |
| [docs/operations/logging.md](docs/operations/logging.md) | Where logs go, their format and what is redacted |

## What is excluded

Dependency environments, generated build output, caches, database/upload/runtime data, real environment files, signing keys, and downloaded model weights are intentionally excluded from Git. Environment examples and application source remain included.
