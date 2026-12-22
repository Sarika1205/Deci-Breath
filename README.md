# Deci-Breath

**Open air-quality and noise data for India, with measured and modelled values kept apart and the uncertainty shown next to every number.**

[![CI](https://github.com/Sarika1205/Deci-Breath/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Sarika1205/Deci-Breath/actions/workflows/ci.yml)
[![Results](https://github.com/Sarika1205/Deci-Breath/actions/workflows/results.yml/badge.svg?branch=main)](https://github.com/Sarika1205/Deci-Breath/actions/workflows/results.yml)
[![CodeQL](https://github.com/Sarika1205/Deci-Breath/actions/workflows/codeql.yml/badge.svg?branch=main)](https://github.com/Sarika1205/Deci-Breath/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/code-MIT-3A3F8F)](LICENSE)
[![Data licences](https://img.shields.io/badge/data-ODbL%20%C2%B7%20GODL--India%20%C2%B7%20CC%20BY-5B6178)](data/snapshots/LICENSES.md)

![Deci-Breath — air & noise for India](docs/brand/social-preview.png)

**Live demo:** <https://deci-breath.vercel.app> ·
**Sample report:** [Hosahalli, Bengaluru](https://deci-breath.vercel.app/report?lat=12.96847&lon=77.53873&label=Hosahalli%2C%20Bengaluru) ·
**API docs:** <https://deci-breath.onrender.com/api/docs>

> The API runs on Render's free tier and sleeps when idle: the first request after a quiet
> period can take about a minute while it wakes up.

Deci-Breath (decibel + breath: the noise you hear and the air you breathe) turns published
measurements into plain answers — *"Night limit: 45 dB. This lane averages 61."* — for places
across India. It is an independent, non-commercial open project; it is **not a Government of
India service** and is not affiliated with or endorsed by CPCB or any pollution control board
([disclaimer](#disclaimer)).

## Contents

- [What it does](#what-it-does)
- [Key features](#key-features)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [How the models work, and their limits](#how-the-models-work-and-their-limits)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [Testing](#testing)
- [Deployment](#deployment)
- [Project structure](#project-structure)
- [Data sources and licences](#data-sources-and-licences)
- [Known limitations](#known-limitations)
- [Contributing](#contributing)
- [License](#license)

## What it does

India sets legal noise limits per zone and per period (Noise Pollution (Regulation and Control)
Rules, 2000), and CPCB publishes air-quality readings — but the data that shows where people are
exposed is scattered across government tables, a volunteer smartphone project and
OpenStreetMap, and most of the country has no monitoring station nearby.

Deci-Breath brings those open sources together in one map and one address report:

| Layer | Kind | Source |
|---|---|---|
| Noise, official stations | **Measured** (annual Leq, 2011–2020) | CPCB NANMN tables on data.gov.in |
| Noise, crowd measurements | **Measured** by uncalibrated phones | NoiseCapture India export; in-app recorder |
| Noise surface, Chennai and Bengaluru | **Modelled** (Gaussian-process kriging) | Deci-Breath pipeline |
| Noise, India-wide places | Measured, with a **confidence tier** per place | NoiseCapture India export ([coverage](docs/india-coverage.md)) |
| Air quality, all of India | **Modelled** (~0.4° / ~45 km atmospheric model) | Open-Meteo air-quality API (CAMS) ([details](docs/air-quality.md)) |
| Air quality, stations | **Measured** (CPCB CAAQMS) | data.gov.in; optional, needs an API key — not enabled on the public demo |
| Indian National AQI | **Computed by Deci-Breath** from the values above | CPCB NAQI breakpoints; not the official CPCB bulletin |

Every value carries a provenance badge, and measured and modelled values are never blended into
one number without saying so. Nothing simulated is shown in the product; synthetic data exists
only in tests.

## Key features

- **Noise map** — kriging surfaces for day, night and 3-hour bands, drawn as contours that move
  with a time slider. Areas without data are left blank, not guessed.
- **Air layer** — modelled pollutant concentrations and a computed NAQI for all of India, labelled
  as modelled.
- **Address report** — "Is the air healthy? Is it too loud here?" for a searched place: levels,
  uncertainty, confidence tier, nearby sources, the nearest official station and the legal limit
  for the zone, with a shareable link.
- **Legal layer** — each 150 m cell gets a zone class (silence / residential / commercial /
  industrial) and is compared with its statutory day and night limit.
- **Quiet routes** — walking alternatives scored by time-weighted noise exposure vs extra minutes.
- **Record** — contributors measure with their phone (Web Audio, A-weighted, calibration offset).
  Only the level and a position snapped to a 100 m square are sent, never audio
  ([privacy](docs/privacy.md)).
- **Complaints and official dashboard** — geotagged complaints (photo EXIF stripped) grouped into
  cases; ranked hotspots, a triage queue and PDF/CSV evidence packs for officials.
- **Public API** — read-only, API keys, 60 requests/min per key ([docs/api.md](docs/api.md)).
- **Installable PWA** — low-bandwidth mode; English, Hindi, Tamil and Kannada (the three Indian-
  language translations are machine-assisted and awaiting native-speaker review).

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    CPCB[CPCB tables<br/>data.gov.in]
    NC[NoiseCapture<br/>India export]
    OSM[OpenStreetMap<br/>Overpass]
    OM[Open-Meteo<br/>air quality / CAMS]
  end
  CPCB & NC & OSM -->|decibreath fetch| SNAP[(data/snapshots<br/>committed, sha256-hashed)]
  SNAP -->|load + pipeline| PG[(PostgreSQL + PostGIS)]
  PG <--> ML[Cells → GP surfaces → HDBSCAN hotspots]
  NC -->|weekly rebuild, reviewed PR| IND[(data/india<br/>India-wide artifacts)]
  OM -->|GitHub Actions mirror, every 3 h| AIR[Air refresher]
  PG --> API[FastAPI<br/>auth · RBAC · rate limits]
  IND --> API
  AIR --> API
  REDIS[(Redis, optional<br/>cache + limits)] --- API
  GEO[Geocoding and OSRM routing] --- API
  API -->|/api rewrite| WEB[React PWA on Vercel<br/>MapLibre]
  API --> PUB[Public API<br/>X-API-Key]
```

- **Ingestion** (`backend/decibreath/ingest`): fetchers write reviewable, hashed snapshots to
  `data/snapshots`; `decibreath load` puts them in PostGIS.
- **Noise pipeline** (`backend/decibreath/ml`): 150 m cell aggregation, zoning, GP interpolation,
  HDBSCAN hotspots, baselines and validation. Runs per city and keeps the last three runs.
- **India-wide noise** (`backend/decibreath/india`): a place registry with confidence tiers,
  built offline into committed static artifacts ([ADR 0002](docs/adr/0002-static-artifacts-for-india-noise.md)).
- **Air** (`backend/decibreath/air`): in-process refresher with call budgets and a cached
  snapshot, NAQI computation and an optional CPCB station feed.
- **API** (`backend/decibreath/api`, `auth`, `services`): FastAPI with short-lived JWTs and
  rotating refresh tokens, CSRF protection, role-based access, rate limits and an audit log
  ([architecture](docs/architecture.md), [threat model](docs/threat-model.md)).
- **Web** (`frontend/`): React + TypeScript PWA with MapLibre GL, code-split so the map and the
  non-English locales load only when used.

## Tech stack

| Area | Technologies |
|---|---|
| Backend | Python 3.12, FastAPI, SQLAlchemy, Alembic, Pydantic Settings |
| Data and models | PostgreSQL 17 + PostGIS, NumPy, pandas, SciPy, scikit-learn (GP regression, HDBSCAN), Shapely, pyproj |
| Frontend | React 19, TypeScript, Vite, MapLibre GL, d3-contour, i18next, vite-plugin-pwa |
| Infrastructure | Docker / Docker Compose, Redis (optional), Render (API), Vercel (web) |
| Quality | ruff, mypy, pytest + coverage, ESLint, tsc, Vitest, Playwright, pip-audit, npm audit, CodeQL, k6 |

## How the models work, and their limits

**Noise (Chennai and Bengaluru surfaces).** NoiseCapture samples are cleaned (GPS accuracy,
in-vehicle speed, implausible levels, short tracks), energy-averaged into 150 m cells with each
phone track counted once, and zoned (100 m silence buffer around schools, hospitals and courts,
else OSM land use, else *assumed* residential). A Gaussian process (Matérn ν = 1.5 + white
noise) interpolates the surface, which is masked wherever its standard deviation exceeds
4.5 dB. HDBSCAN groups cells into clusters; a cluster is a hotspot when it exceeds its limit by
≥ 3 dB. Full method: [docs/methodology.md](docs/methodology.md).

**Air.** Modelled concentrations come from the Copernicus Atmosphere Monitoring Service via
Open-Meteo, on a ~45 km grid. Deci-Breath computes the Indian NAQI from them with CPCB's published
breakpoints and labels it as computed, not official ([ADR 0004](docs/adr/0004-naqi-computed-by-us.md),
[docs/air-quality.md](docs/air-quality.md)).

**What the evaluation shows.** The tables below are generated from `data/validation/*.json` by
`scripts/render_tables.py`, and CI fails if they drift. They cover the noise model for Chennai
and Bengaluru only; nothing here validates the air layer or the India-wide places.

<!-- BEGIN:results:readme-headline -->
| Along measured routes | Chennai | Bengaluru |
|---|---|---|
| 150 m cells with measurements | 168 | 392 |
| Measured cells over the **day** limit | 153 of 156 (98%) | 344 of 364 (95%) |
| Measured cells over the **night** limit | 13 of 15 (87%) | 31 of 35 (89%) |
| Cells whose night level is imputed, not measured | 153 | 357 |
| CPCB stations over the night limit (2020, Leq > limit) | 10 of 10 | 8 of 10 |
| HDBSCAN clusters (all) · silhouette | 7 · 0.550 | 17 · 0.576 |
| Hotspots (clusters ≥ 3 dB over the limit) | 7 | 17 |
<!-- END:results:readme-headline -->

<!-- BEGIN:results:readme-model-comparison -->
| Held-out cells, `spatial_block_1000m` (95% CI) | Chennai | Bengaluru |
|---|---|---|
| Day level RMSE, global mean (dB) | 9.29 (7.07–11.48) | 10.88 (9.41–12.46) |
| Day level RMSE, deployed GP (dB) | 8.32 (6.21–10.58) | 10.06 (8.34–12.03) |
| Day level, lowest-RMSE model (dB) | `gp_no_alpha` 8.29 (6.17–10.57) | `kriging` 9.64 (8.16–11.32) |
| Day level, simplest model not shown worse than the lowest-RMSE model (dB) | `idw` 8.96 (6.73–11.26) | `nw` 10.15 (8.68–11.86) |
| Day level, models with lower RMSE than the global mean | `kriging`, `gp_no_white`, `gp_no_alpha`, `gp_current` | `kriging`, `lur`, `lur_kriging` |
| Exceedance ≥ 3 dB, F1: flag every cell | 0.980 (0.963–0.994) | 0.967 (0.948–0.982) |
| Exceedance ≥ 3 dB, F1: HDBSCAN hotspots | 0.655 (0.493–0.782) | 0.303 (0.186–0.416) |
| Exceedance ≥ 3 dB, MCC: HDBSCAN hotspots | 0.188 (0.103–0.280) | 0.088 (0.016–0.146) |
| Exceedance, simplest model not shown worse than the highest-MCC model | insufficient negatives (6 negatives in 6 groups) | `flag_all` (23 negatives in 20 groups) |
<!-- END:results:readme-model-comparison -->

How to read these:

- **Along measured routes, not city-wide.** Phones were carried mostly near busy roads.
  Reweighting to every cell in each city's bounding box is analysed in
  [docs/selection-bias.md](docs/selection-bias.md); the reweighted shares are likely upper
  bounds, not city rates.
- **Night is mostly imputed** from the day level, and marked as such.
- **"Flag every cell" beats the hotspot model** at current base rates, because almost every
  measured cell exceeds its limit. The map points a calibrated survey at the right place; a
  compelling map is not scientific evidence on its own ([docs/evaluation.md](docs/evaluation.md),
  [docs/case-study.md](docs/case-study.md)).
- **Phone microphones are uncalibrated.** A calibration study and a ground-truth campaign have
  protocols and analysis code but no field data yet ([docs/field/](docs/field/README.md)).

## Getting started

### With Docker (recommended)

Requirements: Docker with Compose.

```sh
git clone https://github.com/Sarika1205/Deci-Breath.git
cd Deci-Breath
docker compose up --build        # or: make up
```

| Service | URL |
|---|---|
| Web app | <http://localhost:5173> |
| API docs (OpenAPI) | <http://localhost:8000/api/docs> |
| Captured email (Mailpit) | <http://localhost:8025> |

On first start the API runs migrations, loads `data/snapshots` and builds the noise models,
which takes a few minutes. Compose reads the API's settings from `.env.example`; to change them
(for example to create an admin account), copy it to `.env`, edit the copy and point the `api`
service's `env_file` in `docker-compose.yml` at `.env`.

### Without Docker

Requirements: Python 3.12+, Node 22+ and PostgreSQL with PostGIS. The simplest database is the
compose one — `docker compose up -d db redis` exposes Postgres on 5433 and Redis on 6380, which
are the backend's defaults.

```sh
# backend
cd backend
pip install -e ".[dev]"
alembic upgrade head
DATA_DIR=../data decibreath bootstrap          # load snapshots + build models if the DB is empty
DATA_DIR=../data uvicorn decibreath.main:app --reload --port 8000

# frontend (second terminal)
cd frontend
npm ci
npm run dev                                    # proxies /api to http://localhost:8000
```

Other tasks: `make fetch` (re-pull every source into `data/snapshots`), `make pipeline`,
`make validate`.

## Configuration

All settings come from environment variables (the backend also reads a `.env` file in its
working directory). [`.env.example`](.env.example) is a starting point and contains placeholders
only; never commit a real `.env`.

| Variable | Purpose | Default |
|---|---|---|
| `ENV` | `dev`, `test` or `prod`; `prod` enforces secure settings | `dev` |
| `DATABASE_URL` | PostgreSQL + PostGIS connection (`postgres://` is rewritten for psycopg) | local compose database, port 5433 |
| `REDIS_URL` | Cache and rate limits; blank means an in-process fallback | local compose Redis, port 6380 |
| `JWT_SECRET` | Signing key for access tokens; **required in production** | development placeholder (refused when `ENV=prod`) |
| `COOKIE_SECURE` | Mark auth cookies `Secure` | `true` (`.env.example` sets `false` for localhost) |
| `PUBLIC_WEB_URL` / `PUBLIC_API_URL` | Public URLs used in links and emails | `http://localhost:5173` / `http://localhost:8000` |
| `CORS_ORIGINS` | JSON list of allowed browser origins | `["http://localhost:5173"]` |
| `TRUSTED_PROXIES` | Proxies to trust in `X-Forwarded-For` when rate limiting | `0` |
| `DATA_DIR` | Root of snapshots, uploads and air data | `/data` |
| `DATAGOV_API_KEY` | data.gov.in key; enables the measured CPCB air layer | unset |
| `GOOGLE_CLIENT_ID` / `GOOGLE_CLIENT_SECRET` | Optional Google sign-in (button hidden when unset) | unset |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_STARTTLS` | Outgoing mail (verification, password reset) | unset, `1025`, unset, unset, `false` |
| `BOOTSTRAP_ADMIN_EMAIL` / `BOOTSTRAP_ADMIN_PASSWORD` | Create an admin account on first start | unset |
| `BOOTSTRAP_ON_START` | Load data and build models at start when the database is empty | `true` |
| `GEOCODER` / `ROUTER` | `nominatim` / `osrm`, or `stub` for offline tests (refused in prod) | `nominatim` / `osrm` |
| `AIR_REFRESH` | Background air-quality refresh (`0` turns it off) | on, except when `ENV=test` |
| `AIR_CACHE_DIR` | Persistent directory for the air cache across restarts | unset |
| `METRICS_TOKEN` | Bearer token that enables `/metrics` | unset (endpoint returns 404) |
| `LOG_FORMAT` / `LOG_LEVEL` | `json` or `text`; log level | `text` / `INFO` |
| `VITE_API_URL` | Frontend dev server: where to proxy `/api` | `http://localhost:8000` |

The full list, including rate limits, database pool and air-refresh budgets, is in
[`backend/decibreath/config.py`](backend/decibreath/config.py) and
[`backend/decibreath/air/settings.py`](backend/decibreath/air/settings.py); operating notes are
in [docs/operations.md](docs/operations.md).

## Testing

| What | Command |
|---|---|
| Backend tests against PostGIS, with coverage | `make test` |
| Lint and types (ruff, ruff format, mypy; ESLint, tsc) | `make lint` |
| Frontend unit tests (Vitest) | `cd frontend && npm test` |
| End-to-end (Playwright, mobile and desktop) | `make e2e` (needs the stack running; see [`docker-compose.e2e.yml`](docker-compose.e2e.yml)) |
| Generated README/doc tables are up to date | `python scripts/render_tables.py --check` |

GitHub Actions runs on every pull request:

- **[CI](.github/workflows/ci.yml)** — backend (ruff, mypy, pytest with a 70 % line-coverage
  gate), frontend (ESLint, tsc, Vitest, build), Playwright end-to-end tests against the full
  Docker Compose stack, dependency audits (pip-audit, npm audit) and the production image build.
- **[Results](.github/workflows/results.yml)** — rebuilds `results.json` from the committed
  snapshots and fails if the README or docs tables drift from it.
- **[CodeQL](.github/workflows/codeql.yml)**, plus [Evaluation](.github/workflows/evaluation.yml),
  [Analysis](.github/workflows/analysis.yml) and a [k6 load test](.github/workflows/perf.yml).

## Deployment

- **Web on Vercel.** `frontend/` is built with Vite; [`frontend/vercel.json`](frontend/vercel.json)
  rewrites `/api/*` to the Render API so cookies stay first-party.
- **API on Render.** The root [`Dockerfile`](Dockerfile) builds one image (API plus the built web
  app); [`render.yaml`](render.yaml) is a free-tier Blueprint for the web service and Postgres.
  Set `JWT_SECRET`, `PUBLIC_WEB_URL`, `PUBLIC_API_URL` and `CORS_ORIGINS` in the Render dashboard.
  A scheduled workflow ([keep-warm](.github/workflows/keep-warm.yml)) pings `/api/health` to
  reduce cold starts.
- **Data refresh.** A scheduled workflow mirrors the modelled air snapshot every 3 hours
  ([air-mirror](.github/workflows/air-mirror.yml)); a weekly workflow rebuilds the India-wide
  noise artifacts when the NoiseCapture export changes and opens a pull request for review
  ([data-noise](.github/workflows/data-noise.yml)).

Alternatives (Neon for Postgres, Upstash for Redis) and runbooks:
[docs/architecture.md](docs/architecture.md#deployment), [docs/operations.md](docs/operations.md).

## Project structure

```
backend/
  decibreath/
    ingest/         source fetchers → data/snapshots → PostGIS
    ml/             cells, zoning, GP interpolation, HDBSCAN hotspots, baselines, validation
    india/          India-wide place registry and confidence tiers
    air/            Open-Meteo / CPCB clients, NAQI, refresher
    analysis/       selection-bias and model-evaluation studies
    field/          phone-calibration and field-campaign analysis
    api/            FastAPI routes, schemas, security middleware
    auth/           passwords (Argon2id), JWT, sessions, RBAC
    services/       reports, routing, complaints, evidence packs, cache, mail, audit
    observability/  logs, metrics, client IP
  alembic/          database migrations
  tests/            pytest suite
frontend/
  src/              React app (pages, components, map, locales)
  e2e/              Playwright journeys
data/
  snapshots/        committed source extracts, manifest.json (sha256), LICENSES.md
  india/, air/      India-wide noise artifacts and air sampling points
  validation/       results.json, selection_bias.json, evaluation.json
docs/               methodology, evaluation, API, architecture, ADRs, operations, privacy
scripts/            render_tables.py (generates the result tables in the docs)
perf/               k6 load test
```

## Data sources and licences

Each source was checked for reachability and licence; the log is in
[docs/data-sources.md](docs/data-sources.md), and what could be added next (and what is not
legally possible) is in [docs/data-collection-strategy.md](docs/data-collection-strategy.md).

| Source | Use | Licence |
|---|---|---|
| CPCB NANMN zone-wise noise tables, 2011–2020 (data.gov.in) | Official station levels and trend | GODL-India |
| NoiseCapture India export (Univ. Gustave Eiffel / CNRS) | Crowd noise measurements | ODbL 1.0 |
| OpenStreetMap via Overpass | Sensitive sites, roads, land use | ODbL 1.0 |
| Open-Meteo air-quality API (CAMS) | Modelled air quality | CC BY 4.0 (free tier is non-commercial) |
| CPCB CAAQMS real-time stations (data.gov.in) | Measured air quality (optional) | GODL-India |
| NYC 311 noise complaints | Validates complaint de-duplication only; never shown on the map | NYC Open Data Terms of Use |

CPCB does not publish noise-station coordinates, so stations are placed by geocoding their
published names and marked approximate. Derived noise data (cells, surfaces, hotspots) is
offered under ODbL 1.0. Please cite Bocher et al. 2017, *Data in Brief* 14, 498–503 for
NoiseCapture, and attribute Open-Meteo and the Copernicus Atmosphere Monitoring Service for air
data. Details: [data/snapshots/LICENSES.md](data/snapshots/LICENSES.md).

## Known limitations

- **Phones are uncalibrated** (±5 dB or worse). Noise levels are indicative and meant to direct
  a calibrated survey, not replace one.
- **Two modelled noise surfaces** (Chennai, Bengaluru). India-wide noise elsewhere is sparse,
  daytime-heavy crowd data shown with a confidence tier, and no legal-limit claims are made
  there.
- **Crowd coverage follows where people walked**; along-route shares are not city rates
  ([selection bias](docs/selection-bias.md)).
- **The hotspot model does not beat the trivial "flag every cell" predictor** at current base
  rates ([evaluation](docs/evaluation.md)).
- **Zoning** comes from OSM land use and the silence-zone rule, not from notified zoning maps.
  Bengaluru has no OSM roads or land-use snapshot.
- **Air quality is modelled at ~45 km**: it cannot resolve a street, a construction site or a
  local fire, and it is not a measurement. The computed NAQI is not the official CPCB bulletin.
  The measured CPCB layer needs a data.gov.in key and is not enabled on the public demo.
- **Free-tier hosting**: cold starts of about a minute.
- **Not independently audited**, and not validated against a calibrated field campaign. Open
  risks and next steps are tracked in [PROJECT_STATE.md](PROJECT_STATE.md).

## Contributing

Contributions are welcome — code, translation review, noise recordings, or reports of a wrong
number or place. Please read [CONTRIBUTING.md](CONTRIBUTING.md) first: every number in the docs
must come from a committed script, and generated table blocks are never edited by hand.
Security issues: [SECURITY.md](SECURITY.md). Design decisions are recorded in
[docs/adr/](docs/adr/README.md), changes in [CHANGELOG.md](CHANGELOG.md), and corrections follow
[docs/governance.md](docs/governance.md).

## Disclaimer

Deci-Breath is an independent open project. It is not a Government of India service and is not
affiliated with, or endorsed by, CPCB, any State Pollution Control Board or any government body.
Station data is republished from public sources under their licences. Modelled values are
estimates, not measurements. Nothing here is medical advice or, on its own, legal evidence. Map
boundaries are indicative ([ADR 0006](docs/adr/0006-map-boundary-policy.md)).

*History:* the project began as a noise-only prototype and was previously named Maunam and,
briefly, Anila ([ADR 0007](docs/adr/0007-rename-to-deci-breath.md), [changelog](CHANGELOG.md)).

## License

Code: [MIT](LICENSE). Data keeps its source licence — see
[data/snapshots/LICENSES.md](data/snapshots/LICENSES.md).
