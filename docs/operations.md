# Operations

How Deci-Breath runs in production, what to set, how to scale it, and what to do when it misbehaves.
Architecture and data flow are in [architecture.md](architecture.md); this page is for whoever
keeps the service up.

## Deployment topology

```
browser ──► Vercel (static web app, PWA)
              │  /api/*  rewrite (frontend/vercel.json)
              ▼
            Render web service (root Dockerfile, one container)
              ├─ uvicorn, 1 worker: the API, plus the built web app for direct onrender.com visits
              ├─ in the background, niced: `decibreath bootstrap --if-enabled` at start
              ▼
            Postgres + PostGIS (Render free, or Neon)     Redis, optional (Render Key Value or Upstash)
```

The image carries the data the app reads at runtime: `data/snapshots`, `data/air` (air sampling
points) and `data/india` (India-wide noise artifacts), all under `/data` (`DATA_DIR`).

On start the container (`Dockerfile` CMD) rewrites `postgres://` URLs to `postgresql+psycopg://`,
runs `alembic upgrade head`, starts the bootstrap in the background, then `exec`s uvicorn.

The bootstrap loads the committed snapshots and builds the city models when the database is
empty. Once they exist it does nothing. It runs with `nice -n 10` so requests keep priority. It
takes a Postgres advisory lock, so if two instances overlap during a deploy only one runs it. It
logs `bootstrap done in N s`, `bootstrap failed in N s` or
`bootstrap skipped: another instance holds the lock`.

## Environment variables

Deploy-specific values are listed in `render.yaml`; `sync: false` means you set them by hand.

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | local compose DB | Render injects it; `postgres://` is rewritten at start |
| `REDIS_URL` | `redis://localhost:6380/0` | Empty: in-process cache and rate limits (per process). After a Redis error, Redis is skipped for 30 s |
| `JWT_SECRET` | dev value | Must be set in prod (start fails otherwise) |
| `PUBLIC_WEB_URL`, `PUBLIC_API_URL`, `CORS_ORIGINS` | localhost | Links, CORS and the origin check |
| `SMTP_*`, `GOOGLE_*`, `BOOTSTRAP_ADMIN_*` | unset | Mail, Google sign-in, first admin |
| `BOOTSTRAP_ON_START` | `true` | Set to `false` once a scheduled job builds the models (see below) |
| `LOG_FORMAT` | `text` | `json`: one JSON object per line with `request_id`, `route`, `method`, `status`, `duration_ms` |
| `LOG_LEVEL` | `INFO` | |
| `METRICS_TOKEN` | unset | `/metrics` returns 404 until set; then it needs `Authorization: Bearer <token>` |
| `SENTRY_DSN` | unset | Used only if `sentry-sdk` is installed in the image (it is not by default) |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | 5 / 5 | Per process: at most 10 connections per worker |
| `DB_POOL_TIMEOUT_S` | 10 | How long a request waits for a free connection before it fails |
| `DB_POOL_RECYCLE_S` | 300 | Connections older than this are replaced (Neon and proxies drop idle ones) |
| `DB_CONNECT_TIMEOUT_S` | 10 | libpq connect timeout |
| `DB_STATEMENT_TIMEOUT_MS` | 15000 | Web process only; `0` disables it. The `decibreath` CLI always runs without it |
| `WEB_CONCURRENCY` | 1 | uvicorn workers. Keep 1: it fits in 512 MB, and the air refresher runs once per worker (see scaling) |
| `UVICORN_LIMIT_CONCURRENCY` | 100 | With this many open connections or requests, uvicorn answers new requests with 503 at once instead of queueing them |
| `UVICORN_KEEPALIVE` | 5 | Seconds an idle keep-alive connection is kept |
| `FORWARDED_ALLOW_IPS` | `*` | Which peers uvicorn trusts for `X-Forwarded-*` (see client IP below) |
| `TRUSTED_PROXIES` | 0 | How many proxies append to `X-Forwarded-For` in front of the app (see client IP below) |
| `RATE_AUTH`, `RATE_WRITE`, `RATE_ANON`, `RATE_PUBLIC_API` | `[10,60]`, `[30,60]`, `[120,60]`, `[60,60]` | `[requests, window seconds]` |

### Client IP, proxies and rate limits

Per-IP rate limits and the audit log use the client address. Render's proxy has no fixed address,
so uvicorn runs with `--forwarded-allow-ips="*"`. With that setting uvicorn takes the
**leftmost** `X-Forwarded-For` entry. The client writes that entry itself, so a caller who sends
a different fake `X-Forwarded-For` on every request gets a new rate-limit bucket every time. The
limits are then easy to bypass. Account and API-key limits are not affected: they use the
account or key.

`TRUSTED_PROXIES=N` (N ≥ 1) makes the app take the N-th entry **from the right**. Proxies append
to the header, so entries a client forged end up further left and are ignored.

- Traffic straight to `deci-breath.onrender.com`: Render appends the real client address, so `N=1`.
- Traffic through Vercel's `/api` rewrite: the entry Render appends is Vercel's address. The user's
  address is the one Vercel forwards, if Vercel forwards one, at `N=2`. Check what actually
  arrives before you rely on it (log `X-Forwarded-For` from a test deployment).
- With both kinds of traffic no single `N` is right for both. With `N=1`, all Vercel users share a
  few Vercel addresses and hit `RATE_ANON` together. With `N=2`, a direct caller can forge one
  entry.

The default stays `0` (uvicorn's choice, as before this change), because `N=1` would put all
Vercel users into a few shared buckets. If abuse appears, the safest setup is to serve the API
only through Vercel (block direct onrender.com traffic or ignore it) and set `TRUSTED_PROXIES=2`.

### Logs and privacy

uvicorn's access log is off (`--no-access-log`) because it records full query strings, and
address reports (`lat`, `lon`) and geocoder searches (`q`) carry locations, which
[privacy.md](privacy.md) commits not to store. The app logs one line per request instead, with
the route template (`/api/v1/report`), method, status and duration. It logs no query string and
no client IP. A test (`test_request_log_never_contains_query_strings`) enforces this.

## Caching

- Map reads (`/api/v1/cities…`, hotspots, cells, surfaces, stations, sources) send
  `public, max-age=300, stale-while-revalidate=3600` and a weak `ETag`. Public complaint cases
  send 60/300. A browser that revalidates with `If-None-Match` gets a `304` with no body. The
  handler still runs, so this saves transfer (cells and surfaces are the largest responses) but
  not database work.
- `/api/public/v1/*` needs an API key, so it is `private, max-age=60`. No shared cache may serve it
  to a caller who has no key.
- Everything else under `/api/` is `private, no-store` by default. Auth, account, admin,
  dashboard and complaint routes can never be marked public (enforced in `api/http_cache.py`).
- Responses over 1 KB are gzipped.
- On Vercel (`frontend/vercel.json`), hashed `/assets/*` files are cached as `immutable` for a
  year. The HTML shell, the service worker and other root files are `no-cache`, so users get a
  new deploy on their next load.

## Observability

- **Request id**: every response carries `X-Request-ID`. That is the caller's value if it matches
  `^[A-Za-z0-9-]{8,64}$`, else a new uuid4. Every log line written during the request includes it.
- **Logs**: one `decibreath.request` line per request (see above). Health probes and `/metrics` are
  logged only when they fail with a 5xx.
- **Metrics** (`GET /metrics`, Prometheus text format): `http_requests_total{route,method,status}`,
  the `http_request_duration_seconds{route,method}` histogram and `db_pool_connections_in_use`.
  Labels use route templates, so the number of label values is bounded. Counters are per process
  and reset on restart. A Prometheus-compatible scraper (for example Grafana Cloud's free tier) can
  read the endpoint with the bearer token. It is reachable only on the Render URL, because Vercel
  proxies only `/api/*`.
- **Health**: `/api/health` is shallow (the process is up) and is Render's health check.
  `/api/health/deep` runs `SELECT 1` with a 1 s limit, pings Redis if configured, and reports the
  age of the current model run. It returns 503 if the database fails or no model exists yet.
  Redis being down is reported but does not cause a 503, because every Redis use falls back to
  in-process state. The response is never cached.

## Pagination

`GET /api/v1/admin/users`, `/api/v1/admin/audit` and `/api/v1/dashboard/{city}/cases` accept
`limit` and `cursor`. `limit` is 1–100 for users and cases; audit keeps its existing 1–500,
because the admin page asks for 200. The body is still a plain JSON array. The cursor for the
next page is in the `X-Next-Cursor` response header, which is absent on the last page. Without
`limit` the lists return what they always did: the first 200 users or cases, or 100 audit entries.

## Scaling options and costs

Plan details as published by the providers (December 2026); check before you buy.

| Option | Cost | What it gives |
|---|---|---|
| Render free web service | $0 | 512 MB RAM, ~0.1 CPU, sleeps after 15 min idle (about a minute to wake), 750 instance hours a month |
| Render Starter | $7/month | 512 MB, 0.5 CPU, never sleeps: the biggest single improvement |
| Render Standard | $25/month | 2 GB, 1 CPU: room for `WEB_CONCURRENCY=2` |
| Render free Postgres | $0 | 1 GB, deleted after 30 days |
| Neon free Postgres | $0 | 0.5 GB, PostGIS available, compute suspends when idle (the first query wakes it) |
| Upstash Redis free | $0 | Daily command quota: enough for shared rate limits at low traffic, not for heavy caching |

Guidance:
- Keep one worker. A second worker doubles memory and gains nothing on 0.1 CPU. Also, the air
  refresher (`decibreath.air`, which pulls Open-Meteo data) runs inside each uvicorn worker, so two
  workers fetch twice and spend the daily request budget twice. To scale out, add instances only
  after the refresher has moved to a scheduled job, or set `AIR_REFRESH=0` on all but one.
- Redis matters only with more than one worker or instance; otherwise rate limits are per process.
  Without Redis everything still works.
- The pool allows 10 connections per worker, well under free Postgres connection caps. If you add
  workers or instances, keep `workers × instances × 10` below the database's limit.

## Load test

`perf/k6/public.js` drives the public read path at 10 → 200 requests/s over three minutes. It uses
an open model: new requests arrive on schedule whether or not earlier ones have finished. The mix
is health, city list, summary, hotspots, cells, the night surface, geocoding (stub), address
reports at random points near two Chennai places, and the public API with a key.
`.github/workflows/perf.yml` runs it on demand, on PRs labelled `perf` and on PRs that change
`perf/**`. It runs against the compose stack (PostGIS, Redis, and the API with the production
uvicorn flags), seeded and with the real Chennai model built from the snapshots.
`perf/docker-compose.perf.yml` lifts the per-IP limits, because all the load comes from one
container. The job summary shows a table per endpoint, and the raw k6 JSON is uploaded as an
artifact.

### Results on a GitHub runner

Raw k6 output from the Perf workflow, run
[50534281333](https://github.com/Sarika1205/Deci-Breath/actions/runs/50534281333), commit `1da8aa1`.
Runner: GitHub-hosted `ubuntu-latest`, 4 vCPU (Intel Xeon Platinum 8573C), 15 GiB RAM. The API,
PostGIS, Redis and k6 all ran on that one machine, with one uvicorn worker and the real Chennai
model built from the committed snapshots.

```
Duration 180 s, dropped iterations: 0, peak VUs: 50.
| endpoint | requests | avg req/s | p50 ms | p95 ms | p99 ms | max ms | errors |
|---|---:|---:|---:|---:|---:|---:|---:|
| all | 23851 | 132.4 | 5.4 | 54.0 | 123.9 | 374.3 | 0.00% |
| health | 646 | 3.6 | 1.6 | 16.0 | 39.9 | 89.5 | 0.00% |
| cities | 2124 | 11.8 | 4.3 | 42.7 | 108.9 | 214.2 | 0.00% |
| summary | 3176 | 17.6 | 3.7 | 34.3 | 95.3 | 254.6 | 0.00% |
| hotspots | 3340 | 18.5 | 4.1 | 40.5 | 99.6 | 339.7 | 0.00% |
| cells | 1648 | 9.1 | 5.7 | 43.2 | 111.1 | 181.8 | 0.00% |
| surface | 1731 | 9.6 | 5.8 | 37.2 | 94.1 | 141.5 | 0.00% |
| geocode | 2187 | 12.1 | 2.4 | 23.0 | 41.6 | 111.4 | 0.00% |
| report | 4561 | 25.3 | 22.8 | 99.8 | 172.8 | 374.3 | 0.00% |
| public_api | 2231 | 12.4 | 7.8 | 64.0 | 149.0 | 302.1 | 0.00% |
| places | 1071 | 5.9 | 1.8 | 13.1 | 24.4 | 54.0 | 0.00% |
| places_at | 1134 | 6.3 | 2.0 | 13.4 | 34.4 | 80.0 | 0.00% |
```

"avg req/s" is the average over the whole three minutes, ramp included; the peak rate was
200 req/s, held for 60 s. API container after the run: 159.5 MiB. A fresh interpreter that imports
`decibreath.main` peaks at 174 MB RSS; importing the old ML path as well (`ml.interpolate`,
`ml.aggregate`, which loads scikit-learn, scipy and pandas) peaks at 234 MB.

How it got there. Each step was measured on the same workflow:

| Run | Change | Result at the 200 req/s target |
|---|---|---|
| [50532006872](https://github.com/Sarika1205/Deci-Breath/actions/runs/50532006872) | baseline of this PR | 77 % errors. Address reports took ~10 s and the DB pool timed out (`QueuePool limit … reached`): every report scanned `measurement`, `poi` and `road` in full, because `ST_DWithin(geom::geography, …)` cannot use the geometry index |
| [50532949779](https://github.com/Sarika1205/Deci-Breath/actions/runs/50532949779) | GiST indexes on `(geom::geography)` | Reports ~15 ms in the handler, but one worker saturated at roughly 130–150 req/s (re-encoding the same map JSON for every request). Above that uvicorn's concurrency limit returned 503s: 64 % errors overall |
| 50534281333 | Map payloads encoded once per model run | 0 errors, p95 54 ms overall |
| [50535250552](https://github.com/Sarika1205/Deci-Breath/actions/runs/50535250552) | Same code, with the p95 guards enabled | 0 errors, p95 92.8 ms overall (report 140.3 ms, cells 62.3 ms, health 25.6 ms) |

The p95 limits in `.github/workflows/perf.yml` (`P95_MS`) are 3× the p95 of run
50534281333, rounded up. They are regression guards for this runner. The second run with the same
code had p95s 1.5–2× higher, so shared runners vary a lot; treat a single failed guard as a reason
to rerun before treating it as a regression.

**These are not Render free-tier numbers.** The free instance has about 0.1 CPU against one
dedicated core here, and its database is on another machine across a network. Expect roughly an
order of magnitude less throughput on the free plan, and the cold start on top. Render Starter
(0.5 CPU) is the first step that changes this. Load-test a deployed instance only with the owner's
agreement, with
`docker run --rm -v "$PWD/perf:/perf" -e BASE_URL=https://… grafana/k6 run /perf/k6/public.js`
and a lower target rate.


## Runbook

**Cold start (free plan).** The service sleeps after 15 minutes without traffic. The first request
then waits for the container to start (about a minute), and Vercel's proxy may time out on it.
Options:
- Accept it.
- Ping `/api/health` every 10–14 minutes from an uptime service (UptimeRobot or cron-job.org, both
  free) so it never sleeps. That uses about 730 of the 750 free hours a month for one service.
- Move to Starter.

After a cold start nothing is rebuilt: the bootstrap sees the existing data and models and exits.
It checks each city: a city whose build failed or was cut short (the free instance sleeps after 15
idle minutes even while a background build runs, and is replaced on every deploy) is built again
at the next start, while cities that already have a model are left alone.

**503s.** Find out which kind:
- `{"detail": "The model for this city is still being built."}` means there is no current
  pipeline run. Look for `bootstrap done/failed` in the logs and check `/api/health/deep`
  (`pipeline: missing`, or `partial` with `cities_missing` when one city is built and another
  is not). To build one city by hand without waiting for a restart, run from any machine with the
  backend installed, against the database's external URL:
  `DATABASE_URL=postgresql+psycopg://… decibreath pipeline --city bengaluru` (free Render plans have
  no shell). Keep the web instance awake (ping `/api/health`) while a background build runs.
- A plain-text `Service Unavailable` from uvicorn means `UVICORN_LIMIT_CONCURRENCY` was reached.
  The instance is saturated; see scaling.
- A 503 from `/api/health/deep` with `database: timeout|error` means the database is down, asleep
  (Neon) or out of connections.
- 500s with `QueuePool limit … timed out` in the logs mean every pool connection was busy for
  `DB_POOL_TIMEOUT_S`. Look for slow queries; the statement timeout stops any single query at 15 s.

**Database full.** Free Render Postgres has 1 GB and Neon free 0.5 GB. Check the total with
`SELECT pg_size_pretty(pg_database_size(current_database()))` and each table with
`pg_total_relation_size`. Model runs take most of the space (`grid_cell`, `surface`, `hotspot`).
Old runs that are not current can go: `DELETE FROM pipeline_run WHERE NOT is_current` deletes
their outputs too, then run `VACUUM`.

**Rate-limit tuning.** Limits are `[requests, window seconds]` per account when signed in,
otherwise per IP (see client IP above). Check the `X-RateLimit-*` headers on a response. Raise
`RATE_ANON` if real users see 429s. Every 429 carries `Retry-After`.

**Render free Postgres expiry.** Render deletes it after 30 days. Move to Neon before then:
1. Create a Neon project. You don't need to enable PostGIS: the first migration runs
   `CREATE EXTENSION postgis`.
2. Set `DATABASE_URL` on the web service.
3. Redeploy. The bootstrap fills the new database; user data has to be restored from a backup
   (below).

## Backups

- The source data is in git (`data/snapshots`, with hashes in `manifest.json`). Models can always
  be rebuilt with `decibreath load && decibreath pipeline`.
- User data cannot be rebuilt: accounts, complaints and cases, contributions, API keys and the
  audit log. Back it up with `pg_dump --format=custom "$DATABASE_URL" > decibreath-$(date +%F).dump`
  from any machine that has the URL. A weekly GitHub Actions cron with the URL as a secret works.
  Keep copies outside the database provider. Neon keeps a short restore history on its free plan;
  Render's free Postgres has no backups.
- To restore: `pg_restore --clean --no-owner -d "$DATABASE_URL" decibreath-YYYY-MM-DD.dump`.

## Moving the bootstrap to a scheduled job

Today the web container builds the models in the background when it starts. That puts a
CPU-heavy pipeline next to the web server on a 0.1 CPU instance. To move it out:

1. Create a job that runs the same image with the command
   `sh -c 'alembic upgrade head && decibreath bootstrap'`, or `decibreath load && decibreath pipeline` to
   force a rebuild. Two ways to run it:
   - a Render Cron Job built from the same Dockerfile (paid);
   - a GitHub Actions schedule with `DATABASE_URL` as a secret (free).
2. Run it once and check that `/api/health/deep` shows a fresh `pipeline.latest_run_at`.
3. Set `BOOTSTRAP_ON_START=false` on the web service and redeploy.

A scheduled run and a web start can overlap safely: whichever comes second sees the lock and
skips.
