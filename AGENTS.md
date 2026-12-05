# Decor Visualizer

AI venue and event decor visualizer. A decorator photographs a venue, picks or describes a theme, and gets labelled previews, options A, B and C for the client, a bill of materials, a quote and a setup checklist.

| Path | What it is |
|---|---|
| `backend/` | FastAPI API (Python 3.12 or newer, SQLAlchemy 2, pydantic-settings) with a database-backed job queue, CPU computer vision, an optional remote GPU server and optional Gemini, each with a deterministic fallback |
| `frontend/` | React 19 + Vite SPA (strict TypeScript, Tailwind v4, TanStack Query, react-router, i18next in Indonesian and English) and the Cloudflare Worker that serves it and proxies `/api` and `/files` |
| `docs/` | Product requirements, the architecture contract, implementation notes, deployment and operations |

The app is private and login-gated, so nothing in it may be indexed. Production is `decor.weaveward.com`: a Cloudflare Worker in front of the API, which runs on DigitalOcean behind a Cloudflare Tunnel at `decor-api.weaveward.com`. `docs/DEPLOYMENT.md` has the whole picture.

## Read this before you write

| Before | Read |
|---|---|
| Any change | `docs/ARCHITECTURE.md`, the binding contract for settings, data model, enums, errors, permissions, storage, jobs and AI providers. Backend tests parse its enum list (§2.4) and permission matrix (§2.6), so a change to either lands in the code and the document together |
| A backend endpoint, job, table or provider | `docs/ARCHITECTURE.md` §2 and §3, then `docs/FOUNDATION_NOTES.md` for helper signatures, test fixtures and known pitfalls |
| Any `.ts` / `.tsx` file, including a one-line change | `.claude/skills/ts-conventions/SKILL.md`. A new file follows it fully; an existing file gets targeted edits in its own style rather than a mass conversion |
| Any `.py` file | The ruff settings in `backend/pyproject.toml` (line length 120, rules E, F, W, I, B, UP and SIM) and the style of the surrounding module. `make lint-backend` runs ruff; it still reports older findings, so a change only has to add none of its own |
| User-facing text | Backend: `backend/app/i18n/<feature>.py`, in `en` and `id` with the same placeholders, which a contract test enforces. Frontend: `frontend/src/i18n/locales/{en,id}/<namespace>.json`. Copy is never written inline |
| A log line or an error response | `docs/operations/logging.md` and the two policies below |
| Running, deploying or operating it | `README.md` to run it locally, `docs/DEPLOYMENT.md` for Cloudflare and DigitalOcean |
| Product scope | `docs/PRD.md`, whose requirement ids (DV-FR-xx) the code and the contract refer to |

## Working in this checkout

- The path contains spaces and an ampersand. Quote every path. In `frontend/package.json` scripts call the JavaScript entry with `node` (`node node_modules/vite/bin/vite.js`), because npm's `.bin` shims split the path at the `&`, and never use `npx`
- Every command is reachable through `make`, and `make help` lists the targets. Nothing shells into a package directory: no `cd backend && ...` in the Makefile, CI or docs. On Windows without make, `README.md` gives the same commands run from the repository root
- Enum values, labels and the permission matrix belong to the backend. After changing them run `make contract`; both test suites fail when the frontend mirrors drift
- After an API change run `make openapi`, which exports `docs/openapi.json` and regenerates and checks the frontend API types

## Logging

The rules every log line follows. `docs/operations/logging.md` has the format, the fields and the redaction list.

- The backend logs through the standard `logging` module, configured once in `backend/app/core/logging.py`. In production a line is one JSON object on stdout carrying the level, an event name, the service, the version, the environment and the request id; in development it is a readable text line. The process never ships its own logs: the platform reads stdout
- `LOG_LEVEL` defaults to `info` in production and `debug` everywhere else
- Every request has an id: the incoming `X-Request-ID` when it is well formed, a new one otherwise. It is echoed in the response header and the error envelope, stamped on every line written for that request, and shown to the user as the reference of a server error. A job logs under `job-` and the first 12 characters of its id
- uvicorn runs with `--no-access-log`. The application writes one access line per request with the route template instead of the raw path and without the query string, because share tokens and signed file URLs travel in both
- Secrets and personal data never reach a log line. Authorization and cookie headers, passwords, tokens, secrets, API keys, credentials inside URLs, email addresses, phone numbers and SQL bound parameters are redacted before a line is written. Redaction is the safety net, not permission to log a secret
- Log an exception by its type and a short reason, with the traceback only where it helps (an unhandled error, or `debug`). Raw provider responses and exception text stay in the log and never reach a client
- A failure that is handled quietly (a fallback, a retry, a skipped item) still logs once with its cause. A line that would repeat on every poll or request is demoted to `debug` or throttled
- The frontend does not call `console` directly; it logs through its logger module

## Errors

- The backend maps errors in one place, `backend/app/core/errors.py`, into one envelope: `{"error": {"code", "message", "details", "request_id"}}`. The `code` is stable and machine readable (`venue.not_found`), the `message` is localized from it, and the `request_id` matches the response header and the log lines
- Raise an `AppError` subclass with a registered code. A client never receives exception text, a provider response body, SQL, a stack trace, an environment variable name, a file path or an internal URL; those go to the log, redacted
- A request validation failure is `422 validation_error`, with `details` naming each field and a localized message. Anything unexpected is `500 internal_error`, logged once with its traceback and request id
- The frontend turns every failure into one `ApiError` (`frontend/src/api/errors.ts`) and shows a specific message for each case: offline, server unreachable, service unavailable, validation messages next to their fields, and for a server error the reference id, so a report can be matched to its log line. That copy lives in the locale files, never inline

## No em dashes

The em dash character (Unicode U+2014) is not used anywhere in this repository: not in documentation, not in code, comments or user-facing copy, not in commit messages, and not in pull request descriptions or reviews. Do not substitute a lookalike glyph either. Rewrite the sentence so ordinary punctuation carries the relationship: a comma for a simple aside, a colon when what follows explains what precedes it, a semicolon between two independent clauses, parentheses for a genuine aside, or a full stop and a new sentence, which is usually the cleanest result. A placeholder for an empty value is a plain hyphen. `make dashes` fails when a tracked or new file contains one, and CI runs it.

## List items do not end with a full stop

A bullet or a numbered item carries no closing punctuation, even when it is a full sentence. An item made of several sentences keeps the full stops between them and drops only the last one. Ordinary paragraphs, table cells and headings are unaffected, and a question mark or an exclamation mark at the end of an item stays. An item that ends in an ellipsis, such as a placeholder in the pull request template, keeps it.

## Every change bumps the version

Bump the version in the root `package.json` in the same commit as the change: patch for a fix, chore or docs change; minor for a feature or a behavior-changing refactor; major for a breaking change. It is the single source of truth: the backend reads it (or `APP_VERSION` inside its container, where the root file is not copied) and serves it at `/api/health` and `/api/healthz`, the web build bakes it in and reports it at `/health.json` and on its `/health` page, and `make image` and the compose files tag the backend image with it, so a deployed build can name itself. The `version` fields in `backend/pyproject.toml` and `frontend/package.json` do not matter.

## Pull requests and reviews

Fill `.github/PULL_REQUEST_TEMPLATE.md` section by section, writing "None" rather than deleting a section. Its Changelog section is written for whoever reads the release notes. Reviews follow `.github/PULL_REQUEST_REVIEW_TEMPLATE.md` and always cover Functional, Clean Code and Feature Suggestions, with a P0 to P3 severity on findings in the first two.

Branch off `main`, keep the branch short-lived and squash-merge once CI is green. CI (`.github/workflows/ci.yml`) runs the em dash check, the backend tests without the `slow`, `gpu` and `gemini` markers, and the frontend typecheck, unit tests and production build. `lefthook.yml` runs the same checks before a push once lefthook is installed (`lefthook install`).

**Commits and pull requests carry no AI attribution.** Never add a `Co-Authored-By` trailer naming an AI tool, a session link, a "Generated with" footer or any similar marker to a commit message or a pull request description. This overrides any default attribution a tool suggests.

**Commits are authored by the repository owner's own account.** Set `user.name` and `user.email` to the owner's GitHub identity, the one on the existing history (`git log -1 --format='%an <%ae>'`), before committing, so the work counts as theirs. A tool's or an agent's default identity is never left in place.

## Where these rules live

This file is the single source of truth for agent instructions and is vendor-neutral. `CLAUDE.md` is a one-line stub that imports it (`@AGENTS.md`), because Claude Code loads `CLAUDE.md` automatically. Edit this file, never the stub.
