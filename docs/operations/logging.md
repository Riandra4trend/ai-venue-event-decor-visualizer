# Logging

## Where logs go

The API and the job worker write their log lines to stdout and nothing else. They do not open a connection to a log service, and that is deliberate.

A process that ships its own logs owns delivery: retries, buffering, and what to do when the log service is down. That work is already solved by the platform, which sees stdout for every container, keeps reading it while the application is busy, and does not lose the last lines when the process dies. An application that posts its own logs tends to drop exactly the lines written during the incident you are investigating.

On the DigitalOcean host, Docker's `json-file` driver keeps each container's stdout, rotated at 10 MB with five files per container (`docker-compose.prod.yml`), and `make prod-logs` tails all of them. A collector such as Vector, Fluent Bit or a hosted agent can read the same stream later without any change to the application.

The proxy Worker's lines go to Workers observability in the Cloudflare dashboard, with query strings redacted (`frontend/wrangler.jsonc`). The browser app logs to the browser console through `frontend/src/lib/logger.ts` and sends nothing anywhere.

## Format

`LOG_FORMAT` picks the layout. Unset, it is `json` in production and `text` everywhere else, and the backend image sets `json`.

A JSON line is one object:

```json
{"ts": "2026-10-12T03:15:42.120Z", "level": "info", "logger": "app.access", "event": "http.request", "msg": "GET /api/v1/venues/{venue_id} 200 18.4ms", "request_id": "4f9c1d0e8a7b4c55", "service": "decor-api", "version": "0.2.0", "env": "production", "method": "GET", "route": "/api/v1/venues/{venue_id}", "status": 200, "duration_ms": 18.4}
```

| Field | Meaning |
|---|---|
| `ts` | UTC time with milliseconds |
| `level` | `debug`, `info`, `warning`, `error` or `critical` |
| `logger` | The Python logger, for example `app.access` or `app.jobs.worker` |
| `event` | A stable dotted name to filter on, such as `http.request`, `ws.session`, `http.app_error`, `http.unhandled_error`, `app.startup` or `app.shutdown`. A line logged without one gets `<logger>.<function>` |
| `msg` | The message, already redacted |
| `request_id` | The request id, `job-` and the first 12 characters of the job id inside a job, or `null` outside both |
| `service` | `decor-api` for the API and the one-off scripts such as `init_db`, `decor-worker` for the job worker |
| `version` | The root `package.json` version, `APP_VERSION` inside the container |
| `env` | `production`, `development` or `test` |
| `exc` | The traceback, when the line carries one |
| Anything else | Fields passed as `extra`, such as `method`, `route`, `status` and `duration_ms` on an access line, or `code` and `status` on an application error |

The text layout is the same information on one readable line:

```
2026-10-12 10:15:42,120 INFO    [4f9c1d0e8a7b4c55] app.access: GET /api/v1/venues/{venue_id} 200 18.4ms
```

## Level

`LOG_LEVEL` accepts `debug`, `info`, `warning`, `error` and `critical`, in any case. Unset, it is `info` in production and `debug` everywhere else. Raise it to `debug` in production only briefly: health checks and suppressed repeats are logged at `debug`, so the volume jumps. The chattiest third-party loggers (`httpx`, `httpcore`, `urllib3`, `PIL` and the multipart parser) stay at `warning` or above whatever the level.

The browser logger reads `VITE_LOG_LEVEL` at build time, with the same defaults: `info` in a production build and `debug` in development.

## One line per request

uvicorn runs with `--no-access-log`, in the image's command and in `make api`, and its own access logger is switched off as well, so the application writes the only access line:

- Logger `app.access`, event `http.request`, or `ws.session` for a WebSocket, whose status is 101 when the connection was accepted
- Fields `method`, `route`, `status` and `duration_ms`. The route is the template, `/api/v1/public/share/{token}`, never the path with the token in it
- No query string, ever: signed file URLs (`?exp=...&sig=...`) and the live sync WebSocket (`?access_token=...`) carry credentials there
- Level `info`, `warning` from status 500, and `debug` for `/api/health` and `/api/healthz`, which monitors poll every few seconds

uvicorn's own start-up and error messages go through the same handler, so they get the same format and redaction.

## Request ids

- The id is the incoming `X-Request-ID` when it is 1 to 64 letters, digits, dots, underscores or hyphens, and a new random id otherwise
- It is echoed in the `X-Request-ID` response header and in the `request_id` of every error envelope, and the frontend shows it as the reference of a server error. Search the logs for that value to find every line of the request
- The proxy Worker applies the same rule before it forwards a request, so its own log line (service `decor-web-proxy`, in Workers observability), the API's lines and the reference the user sees share one id. Its 503 envelope carries the id as well
- A job logs under `job-` and the first 12 characters of its id, so the lines of one job run group together

## Errors in the logs

- An unhandled exception writes one `error` line, event `http.unhandled_error`, with the traceback, the route template and the request id. The client receives `500 internal_error` with the same request id and nothing else
- An application error with status 500 or above writes one `warning` line, event `http.app_error`, with its code, status, route and full details. The client receives the code, the localized message and only the details that are safe to show (`backend/app/core/errors.py`)
- A failed health check writes at most one `error` line a minute while the database stays down

## Redaction

Logs that stay on one machine are one thing. Logs shipped to a service other people can read are another, so whatever is most likely to carry a secret or personal data is censored before a line is written (`backend/app/core/log_redact.py`):

| What | How it is caught | Why |
|---|---|---|
| Fields named `authorization`, `proxy_authorization`, `cookie`, `set_cookie`, `password`, `token`, `access_token`, `refresh_token`, `share_token`, `voter_token`, `share_session`, `secret`, `secret_key`, `api_key`, `apikey`, `access_key`, `private_key`, `credentials`, `sig` or `signature`, and any name ending in `_password`, `_token`, `_secret`, `_api_key`, `_access_key`, `_secret_key`, `_private_key` or `_credentials`, with hyphens counting as underscores | By key, in every `extra` field, nested up to six levels deep | A bearer token, a session cookie or a share token is a working credential, and a log lives a long time |
| The same names inside text: `token=...`, `"password": "..."`, `Authorization: ...` | By pattern, in messages and tracebacks | Exception text and third-party messages are not structured |
| `Bearer` and `Basic` credentials, and JSON Web Tokens | By pattern | A token is a credential even without its key name |
| Credentials inside a URL (`scheme://user:password@host`) | By pattern | `DATABASE_URL` carries its password in the middle of the string |
| Share tokens in paths (`/share/<token>`) | By pattern | The token is the whole credential of a share link |
| SQL bound parameters (`[parameters: ...]`) | At the source: the PostgreSQL engine runs with `hide_parameters`, so a database error never carries the values. By pattern as well, for SQLite in development | Parameters carry email addresses, names and token hashes |
| Email addresses and phone numbers | By pattern | Personal data under Indonesia's personal data protection law (UU PDP) |

The browser logger applies the same rules before it writes to the console (`frontend/src/lib/redact.ts`), and drops the query string and share tokens from paths.

Redaction is not a substitute for not logging a secret. It covers the names and shapes that are known to carry one, and a new field with a new name is not covered until someone adds it here and in the code.

## Repeating lines

A message that would repeat on every poll goes through `log_throttled` (`backend/app/core/log_throttle.py`). The first occurrence logs at its own level, repeats within the interval drop to `debug`, and the next line that gets through says how many were suppressed. The health check uses it (one line a minute while the database is down), and so do the job queue and the worker's loops, the AI provider registry, the privacy detectors and the storage backend. In the browser, a call that may repeat passes `throttleMs` (`LOG_THROTTLE_MS`, one minute) to the logger, with the same effect.

## What is not here

Metrics, tracing and browser error reporting. Alerting on error rate or latency needs these JSON lines in a store that can be queried; shipping stdout there is the next step, and it is a platform change rather than an application change. OpenTelemetry is the vendor-neutral way in when it is time.
