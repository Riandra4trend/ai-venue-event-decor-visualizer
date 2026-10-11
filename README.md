# AI Venue & Event Decor Visualizer

Private project source for venue capture and event decor previews. The repository contains a FastAPI backend, background-job and imaging modules, and a React/Vite frontend. Product plans and implementation notes live in `docs/`; those plans are not a claim that every planned feature is complete.

## Local development

Requirements: Python 3.12 or newer compatible with the dependency wheels, Node.js 22.12 or newer, and npm. Run each service in its own terminal from this project directory.

Backend (PowerShell):

```powershell
Set-Location backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8100 --reload
```

Frontend (second terminal):

```powershell
Set-Location frontend
npm ci
Copy-Item .env.example .env
npm run dev
```

Open <http://localhost:5173>. Vite proxies `/api` and `/files` to the backend on port 8100. Override `VITE_API_PROXY_TARGET` if you change that port. Camera/AR development may require the optional HTTPS setting described in the frontend environment template.

Local application data and the development signing key are created beneath `backend/data/`. Keep that directory and real environment files private. Set your own production secrets and storage configuration before a public deployment. Optional Gemini/GPU features require separate provider configuration; CPU development does not provision those services.

Optional CPU model download, from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m app.scripts.download_models
```

The downloader installs optional YuNet/FSRCNN files into the configured models directory. Heavy GPU dependencies are separate in `requirements-gpu.txt`; review existing provider and model licence rules before using them.

## Checks

From `backend/`, install `requirements-dev.txt` and run `python -m pytest`. From `frontend/`, use `npm run typecheck`, `npm test`, and `npm run build`. These are available project commands; this source-publication preparation does not rerun the application test suites.

## What is excluded

Dependency environments, generated build output, caches, database/upload/runtime data, real environment files, signing keys, and downloaded model weights are intentionally excluded from Git. Environment examples and application source remain included. See `docs/ARCHITECTURE.md` and `docs/FOUNDATION_NOTES.md` for configuration and integration details.
