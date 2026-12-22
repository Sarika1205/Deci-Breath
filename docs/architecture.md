# Architecture

```
frontend/      React + Vite PWA, MapLibre GL, English UI
backend/
  decibreath/
    ingest/    fetch → data/snapshots → load into PostGIS
    ml/        aggregate, zoning, interpolate (GP), hotspots (HDBSCAN), baseline, validation
    auth/      argon2, JWT access + rotating refresh, RBAC dependencies
    api/       FastAPI routes, security middleware
    services/  report, routing, complaints, evidence packs, cache, rate limits, mail, audit
  alembic/     migrations (enables PostGIS)
data/snapshots versioned source extracts (committed)
```

## Request path

Browser → FastAPI. In production one container serves the API and the built web app from
the same origin, so cookies stay first-party (`SameSite=Lax`).

- **Auth:** 10-minute JWT access token in an httpOnly cookie (or `Authorization: Bearer`).
  Opaque 30-day refresh token in an httpOnly cookie scoped to `/api/v1/auth`, rotated on every
  use. Presenting a used refresh token revokes the whole token family.
- **CSRF:** double-submit (`decibreath_csrf` cookie echoed in `X-CSRF-Token`) on every unsafe
  request that carries session cookies, plus an Origin allow-list.
- **RBAC:** `citizen < contributor < official < admin`, enforced by FastAPI dependencies on
  every route. Officials are granted by an admin after a verified-email request.
- **Rate limits:** Redis fixed windows (in-process fallback): auth 10/min, writes 30/min,
  anonymous reads 120/min, API keys 60/min.
- **Audit log:** sign-ins, failures, role changes, case updates, exports, deletions.

## Data path

`decibreath fetch` (network) → `data/snapshots` (reviewable in git) → `decibreath load` → PostGIS →
`decibreath pipeline` (per city: cells, surfaces, hotspots; keeps the last 3 runs) → API.
`decibreath bootstrap` does load + pipeline on an empty database at container start.

## Deployment

**Render (free):** `render.yaml` defines the web service (root `Dockerfile`), a Postgres
database and a Key Value (Redis) instance. After the first deploy, set `PUBLIC_WEB_URL`,
`PUBLIC_API_URL` and `CORS_ORIGINS` to the service URL. Free Postgres expires after 30 days.

**Alternatives:** Neon (free Postgres with PostGIS: `CREATE EXTENSION postgis` is run by the
migration) via `DATABASE_URL`; Upstash Redis via `REDIS_URL`; Fly.io or Railway can run the same
image. `postgres://` URLs are rewritten to `postgresql+psycopg://` at start.

Secrets come only from environment variables. `JWT_SECRET` must be set in production (the app
refuses to start with the development default).
