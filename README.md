# Maunam · மௌனம்

**Open noise-pollution intelligence for Indian cities.** Maunam turns real, published noise
measurements into plain answers for residents ("Night limit: 45 dB. This lane averages 61.")
and ranked, evidence-backed hotspots for the officials who enforce the law.

Live demo: not deployed yet. Deploy your own in about 5 minutes with the Render blueprint (`render.yaml`).



## The problem

India regulates noise by law. The Noise Pollution (Regulation and Control) Rules, 2000 set
Leq dB(A) limits per zone and per period (day 06:00–22:00, night 22:00–06:00):

| Zone | Day | Night |
|---|---|---|
| Industrial | 75 | 70 |
| Commercial | 65 | 55 |
| Residential | 55 | 45 |
| Silence (≥100 m around hospitals, schools, courts) | 50 | 40 |

The data that would show where these limits are broken exists, but it is scattered across
Rajya Sabha answers, a volunteer smartphone project and OpenStreetMap. Residents cannot see
it; officials cannot rank it. In the CPCB's own 2020 figures, 9 of Chennai's 10 monitoring
stations were above their night limit.

## What it does

- **Live map** — a Gaussian-process (kriging) noise surface for day, night and eight 3-hour
  bands, drawn as isophone contours that move with the time slider. Unknown areas are left
  blank, not guessed.
- **Legal layer** — every 150 m cell gets a zone class and is compared to its limit:
  "exceeds by 16 dB at night".
- **Address report** — day/night level, uncertainty, confidence, nearby sources, nearest
  official station, shareable link.
- **Quiet routes** — walking alternatives scored by time-weighted exposure vs. extra minutes.
- **Sensitive-site alerts** — schools, hospitals and courts inside violation zones.
- **Complaints** — geotagged, optional photo (EXIF stripped), grouped into cases with status.
- **Official dashboard** — ranked hotspots, triage queue, trends, PDF/CSV evidence packs.
- **Public API** — read-only, API keys, 60 requests/min ([docs/api.md](docs/api.md)).
- **Record** — contributors measure with their phone (Web Audio, A-weighted, calibration
  offset). Phone microphones are **uncalibrated**; readings are labelled as such and capped
  in confidence.

Every number on screen carries a provenance badge: **Official**, **Crowd-sourced** or
**Simulated**. Nothing simulated is shown in the product; synthetic data exists only in tests.

## Architecture

```mermaid
flowchart LR
  subgraph Sources
    CPCB[data.gov.in CPCB tables]
    NC[NoiseCapture India export]
    OSM[OpenStreetMap / Overpass]
    NYC[NYC 311 — validation only]
  end
  Sources -->|maunam fetch| SNAP[(data/snapshots\nversioned, committed)]
  SNAP -->|maunam load| PG[(PostgreSQL + PostGIS)]
  PG -->|maunam pipeline| ML[Cells → GP surfaces → HDBSCAN hotspots]
  ML --> PG
  PG --> API[FastAPI\nauth · RBAC · rate limits]
  REDIS[(Redis\ncache + limits)] --- API
  API --> WEB[React PWA\nMapLibre · EN/TA]
  API --> PUB[Public API\nX-API-Key]
  OSRM[OSRM foot router] --> API
  NOM[Nominatim] --> API
```

More in [docs/architecture.md](docs/architecture.md).

## Data sources

Each source was checked for reachability and licence on 19 Dec 2026. Full log:
[docs/data-sources.md](docs/data-sources.md).

| Source | Use | Licence | Status |
|---|---|---|---|
| CPCB NANMN zone-wise noise, 7 cities, 2019–20 (data.gov.in) | Official station levels, 70 stations | GODL-India | Verified |
| CPCB NANMN 2015 and 2011–14 tables | Trend | GODL-India | Verified |
| KSPCB Bengaluru monthly station series | — | GODL-India | **Unavailable** (HTTP 403, not API-enabled) |
| NoiseCapture India export (Univ. Gustave Eiffel / CNRS) | Crowd measurements, Chennai + Bengaluru | ODbL 1.0 | Verified |
| OpenStreetMap via Overpass | Schools, hospitals, courts, markets, roads, land use | ODbL 1.0 | Verified |
| NYC 311 noise complaints | Validates complaint de-duplication only | NYC Open Data ToU | Verified (validation only) |
| Barcelona noise monitoring network | — | CC BY 4.0 | **Unavailable** (readings HTTP 403) |
| SONYC-UST (Zenodo) | — | CC BY 4.0 | **Not usable** (audio + labels, no SPL series) |

CPCB does not publish station coordinates; stations are placed by geocoding their published
names and are marked approximate. One (Lucknow P.G.I.) could not be placed and is shown in
tables only.

## Methodology (short)

1. **Clean** NoiseCapture samples: drop duplicates, GPS accuracy > 25 m, speed > 7 m/s
   (in-vehicle), implausible levels, tracks under 10 s.
2. **Aggregate** to 150 m UTM cells. Leq is energy-averaged, and each phone track counts once.
3. **Zone** each cell: 100 m silence buffer around sensitive sites, else OSM land use, else
   residential (labelled *assumed*).
4. **Interpolate** with Gaussian-process regression (Matérn ν=1.5 + white noise), per-cell
   noise variance shrinking with the number of independent tracks. Mask where σ > 4.5 dB.
5. **Cluster** cells on location + day Leq + night Leq + variability with HDBSCAN. A cluster is
   a hotspot when its energetic mean exceeds its limit by ≥ 3 dB.
6. **Rank** by worst exceedance × evidence (tracks, persistence) × sensitive sites.

Details and equations: [docs/methodology.md](docs/methodology.md).

## Validation

Real data, from `data/validation/results.json` (full write-up: [docs/case-study.md](docs/case-study.md)):

| | Chennai | Bengaluru |
|---|---|---|
| Cells over the day limit | 153/156 (98%) | 344/364 (95%) |
| CPCB stations over the night limit (2020) | 10/10 | 8/10 |
| Hotspots (HDBSCAN) · silhouette | 7 · 0.55 | 17 · 0.575 |
| Holdout F1: hotspots vs threshold | **0.255** vs 0.154 | **0.319** vs 0.155 |
| F1 on cells not measured in training | **0.128** vs 0.000 | **0.224** vs 0.000 |
| Bootstrap ARI of cluster labels | 0.875 | 0.683 |

NYC 311 replay: 8,779 complaints → 1,966 cases (exact-address grouping gives 4,334). Crowd-vs-official calibration could not be estimated (0 confident pairs); see Limitations.

Generated by `maunam validate`; raw output in `data/validation/results.json`. Case study with
the headline numbers: [docs/case-study.md](docs/case-study.md).

## Limitations

- Phone microphones are uncalibrated (±5 dB or worse). Levels are indicative and are meant to
  direct a calibrated survey, not replace one.
- Crowd coverage is uneven: dense along a few walked routes, absent elsewhere. The map shows
  blanks rather than inventing values.
- CPCB station figures are annual Leq for 2019–20; crowd data is mostly 2021–23. Comparisons
  across them are indicative.
- Zone class comes from OSM land use and the silence-zone rule, not from notified zoning maps.
  Religious places are not treated as silence zones by default (the Rules' wording is ambiguous).
- Two cities are modelled (Chennai, Bengaluru). Other CPCB cities appear as stations only.

## Run it

One command (Docker):

```sh
docker compose up --build
```

Web app <http://localhost:5173>, API docs <http://localhost:8000/api/docs>, captured email
<http://localhost:8025>. On first start the API loads `data/snapshots` and runs the pipeline
(a few minutes). Copy `.env.example` to `.env` to set an admin account or Google sign-in.

Other tasks: `make test`, `make lint`, `make fetch` (re-pull sources), `make validate`.

Deploy: `render.yaml` is a free-tier Render blueprint (web + Postgres + Redis). See
[docs/architecture.md](docs/architecture.md#deployment).

## History

This repository began as a K-Means demo on randomly generated decibel values around
Tiruchirappalli (commit `6ed7dc3`). That prototype and its simulated data were removed; the
Tamil Nadu focus was kept.

## Licence

Code: MIT ([LICENSE](LICENSE)). Data keeps its own licence — see
[data/snapshots/LICENSES.md](data/snapshots/LICENSES.md). NoiseCapture-derived data is ODbL;
please cite Bocher et al. 2017, *Data in Brief* 14, 498–503.
