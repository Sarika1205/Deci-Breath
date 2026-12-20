# Deci-Breath — air & noise for India

[![Live demo](https://img.shields.io/badge/demo-deci-breath.vercel.app-3A3F8F)](https://deci-breath.vercel.app)
[![API status](https://img.shields.io/website?url=https%3A%2F%2Fmaunam.onrender.com%2Fapi%2Fhealth&label=api&up_message=up&down_message=down)](https://maunam.onrender.com/api/health)

**Clean air. Quiet streets. Open data for every Indian city.**
साफ़ हवा, शांत शहर — हर भारतीय के लिए खुला डेटा।

**Deci-Breath** (decibel + breath: the noise you hear and the air you breathe) is an open, non-commercial platform for air-quality
and noise-pollution data in India. **Maunam** (मौनम्, silence) is its noise layer and the name
of this repository and Python package. Deci-Breath turns published measurements into plain answers
("Night limit: 45 dB. This lane averages 61.") and keeps measured and modelled values apart,
with the uncertainty shown next to every number.

> **Independent open project — not a Government of India service.** Deci-Breath is not affiliated
> with or endorsed by CPCB, any State Pollution Control Board or any government body. See the
> [disclaimer](#disclaimer).

**Status (December 2026).** The live demo at <https://deci-breath.vercel.app> serves the v1 noise
layer for Chennai. Bengaluru returns HTTP 503 on the demo because its model has not been built
on that instance yet. The API runs on Render's free tier (<https://maunam.onrender.com>) and
sleeps when idle, so the first request can take a minute. Everything marked **v2 (in review)**
below is being built on the `v2` branch and is not live yet.

## Who it is for

- **Residents** who want to know whether the air or the noise where they live is a problem,
  in plain language and with the uncertainty stated.
- **Researchers and journalists** who need open data with provenance, open methods and
  reproducible numbers.
- **Pollution control boards and city officials** who need ranked, evidence-backed hotspots
  and exportable evidence packs. Deci-Breath is meant to point a calibrated survey or an inspection
  at the right place, not to replace one.

## Measured vs modelled

Every value on screen carries a provenance badge, and the two kinds are never blended into one
number without saying so.

| Layer | Kind | Source | Status |
|---|---|---|---|
| Noise, official stations | **Measured** (annual Leq, 2011–2020) | CPCB NANMN tables on data.gov.in | Live (station markers, tables) |
| Noise, crowd measurements | **Measured** by uncalibrated phones | NoiseCapture India export; in-app recorder | Live for Chennai and Bengaluru |
| Noise surface (Chennai, Bengaluru) | **Modelled** (Gaussian-process kriging) from crowd data | Maunam pipeline | Live for Chennai |
| Noise, India-wide places | Measured where dense, with **confidence tiers** (modelled / measured / sparse) | NoiseCapture India export | v2 (in review), see [docs/india-coverage.md](docs/india-coverage.md) |
| Air quality, modelled | **Modelled** (atmospheric model, ~0.4° grid) | Open-Meteo air-quality API (CAMS) | v2 (in review), see [docs/air-quality.md](docs/air-quality.md) |
| Air quality, measured | **Measured** (CPCB CAAQMS stations) | data.gov.in, needs a free API key | v2 (in review), optional |
| Indian National AQI | **Computed by Deci-Breath** from the values above | CPCB NAQI breakpoints | v2 (in review); not the official CPCB bulletin |

## Coverage

- **Noise, modelled surface:** Chennai and Bengaluru (two cities). Other CPCB cities appear as
  stations only.
- **Noise, India-wide:** v2 (in review) extends the NoiseCapture layer to every district that
  has data, with a confidence tier per place instead of hiding thin data. Counts and caveats:
  see [docs/india-coverage.md](docs/india-coverage.md).
- **Air quality:** v2 (in review) adds a modelled layer for all of India and, where a key is
  configured, measured CPCB station readings. Resolution, update frequency and caveats: see
  [docs/air-quality.md](docs/air-quality.md).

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
it; officials cannot rank it. In the CPCB's own 2020 figures, <!-- BEGIN:results:cpcb-chennai-night-2020 -->10 of Chennai's 10<!-- END:results:cpcb-chennai-night-2020 -->
monitoring stations were above their night limit.

Air-quality data has the opposite problem: CPCB's real-time stations are published, but as a
rolling snapshot without history, concentrated in large cities, and most of India has no
station nearby. v2 adds a clearly labelled modelled layer to fill that gap and keeps station
readings separate.

## What it does

Live (v1, noise):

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
  in confidence. Only levels are sent, never audio.

v2 (in review):

- India-wide noise places with confidence tiers (`/api/v1/places`).
- Air-quality layer: modelled everywhere, measured where CPCB stations exist (`/api/v1/air/*`),
  with the Indian National AQI computed by Deci-Breath and labelled as such.
- Search for any Indian place and a plain "Is the air healthy / is it too loud here?" report.
- Low-bandwidth mode, and Hindi, Tamil and Kannada interfaces (machine-assisted translations,
  under review by native speakers).

Nothing simulated is shown in the product; synthetic data exists only in tests.

## Validation

Real data, from `data/validation/results.json`; the tables below are generated from it by
`scripts/render_tables.py` (full write-up: [docs/case-study.md](docs/case-study.md)). They cover
the v1 noise model for Chennai and Bengaluru only. Nothing in this section validates the
air-quality layer or the India-wide noise places.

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

**Bias-aware headline.** The shares above are *along measured routes*: phones were carried
mostly near major roads and busy places, so they are not a city-wide rate. Reweighting the
measured cells to every 150 m cell in the city's bounding box (a rectangle, not the municipal
area; milestone M2, [docs/selection-bias.md](docs/selection-bias.md)):

<!-- BEGIN:results:bias-headline -->
| Share of 150 m cells over the **day** limit | Chennai | Bengaluru |
|---|---|---|
| **Along measured routes** (naive: sampled cells only) | 98.1% (153 of 156 cells) | 94.5% (344 of 364 cells) |
| Reweighted (assumes unsampled cells resemble sampled ones): post-stratified, strata with ≥ 5 sampled cells | 96.1% (95% CI 92.3–100.0%) | 90.6% (95% CI 83.9–93.6%) |
| Cells in the bbox in strata with < 5 sampled cells (unestimable) | 9.6% | 25.8% |
| Bounds over unestimable strata (MAR assumed elsewhere; excludes sampling error) | 86.8% – 96.5% | 67.2% – 93.0% |
| Reweighted (assumes unsampled cells resemble sampled ones): post-stratified, thin strata collapsed into adjacent bands | 96.2% (95% CI 92.6–100.0%) | 90.2% (95% CI 83.0–93.4%) |
| Reweighted (assumes unsampled cells resemble sampled ones): inverse-propensity weighted (weights trimmed at p99) | 97.5% (95% CI 93.0–100.0%); untrimmed 97.5% | 90.9% (95% CI 84.8–94.1%); untrimmed 91.7% |
| Post-strata | road-distance band × OSM land use | POI-density band × silence zone |
| Night, measured cells only: naive · post-stratified · IPW (*extremely uncertain*) | 86.7% · not estimable · 77.6% (n = 15; IPW 95% CI 33.5–100.0%) | 88.6% · 85.5% · 88.2% (n = 35; IPW 95% CI 70.8–97.1%) |

**Read the reweighted rows as likely upper bounds for the cells in the bbox, not city rates** (values below are Chennai / Bengaluru). Sampled cells are streets: the roads snapshot has only major roads, and in Chennai sampled cells 300–600 m and more than 600 m from a major road still read a median 80.2 and 81.2 dB by day, i.e. they are minor streets, not quiet interiors. Reweighting on these covariates can only show that it does not move the route figure much; it cannot reach courtyards, parks or back lanes no phone visited. Phones may also be switched on where it is noticeably loud, which would push every estimate up; this missing-at-random assumption cannot be tested. Only 3 of 156 / 20 of 364 sampled day cells are not over the limit, and the median sampled day cell is 27.4 / 25.4 dB over it. Each cell's level is mostly a single short phone pass (87.8% / 70.0% of sampled day cells rest on one track; median 26 / 52 s of recording), not a 06–22 h LAeq. Phones are uncalibrated: shifting every level by -10 dB gives naive 91.0% / 87.9%, post-stratified 86.6% / 81.7% and IPW 85.1% / 81.6%. The 1,000-replicate track-cluster bootstrap CIs exclude measurement error and how representative a short pass is; they rest on 4.9 / 37.2 effective tracks (Kish, by sample share) and are likely too narrow, and an upper end of 100% means the bootstrap cannot exclude every cell being over. Bengaluru has no OSM roads or land-use snapshot, so it is reweighted on POI density and the silence-zone flag only. The bbox is a lon/lat rectangle, not a municipal boundary (it includes peri-urban land and lakes). Method and caveats: [docs/selection-bias.md](docs/selection-bias.md).
<!-- END:results:bias-headline -->

<!-- BEGIN:results:readme-holdout -->
| Temporal holdout F1 | Chennai | Bengaluru |
|---|---|---|
| Base rate: share of test cells ≥ 3 dB over | 0.941 | 0.896 |
| Flag every cell (trivial reference) | 0.970 | 0.945 |
| HDBSCAN hotspots | 0.255 | 0.333 |
| Threshold baseline | 0.154 | 0.155 |
| Cells not measured in training: flag-all · hotspots · threshold | 0.967 · 0.128 · 0.000 | 0.941 · 0.242 · 0.000 |
| Bootstrap ARI of cluster labels | 0.875 | 0.677 |
<!-- END:results:readme-holdout -->

<!-- BEGIN:results:nyc-summary -->NYC 311 replay: 8,779 complaints → 1,966 cases (exact-address grouping gives 4,334). Crowd-vs-official calibration could not be estimated (0 confident pairs in Chennai, 0 in Bengaluru); see Limitations.<!-- END:results:nyc-summary -->

**Model comparison (M3).** Held-out cells under spatial-block cross-validation: every cell of a
1 km block is held out together. The table compares the deployed GP and HDBSCAN hotspots with
simpler baselines, from `data/validation/evaluation.json`. Full method, pre-declared decision
rules, calibration and failure cases: [docs/evaluation.md](docs/evaluation.md).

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

<!-- BEGIN:results:eval-verdict-line -->Verdict (spatial-block CV, pre-declared rules): Chennai: lowest-RMSE level model `gp_no_alpha`, simplest model not shown worse than it `idw`; exceedance selection `insufficient negatives`; HDBSCAN vs flag-all on F1 not claimed (insufficient negatives); Bengaluru: lowest-RMSE level model `kriging`, simplest model not shown worse than it `nw`; exceedance selection `flag_all`; HDBSCAN vs flag-all on F1 worse<!-- END:results:eval-verdict-line -->.

**What these numbers mean.**

- *Along measured routes.* Cell counts cover only the 150 m cells that NoiseCapture phones
  walked through. They describe those routes, not the whole city; quote the reweighted share,
  its 95% CI and the unestimable share together when speaking about the city.
- *Night is mostly imputed.* Few cells have a measured night level. Where only the day was
  measured, the night level is filled from the city's median day–night offset and marked
  imputed; the night counts above use measured cells only.
- *Flag-all beats the current model.* Almost every test cell exceeds its limit, so simply
  flagging every cell scores a far higher F1 than either the hotspots or the threshold. The
  hotspot-vs-threshold comparison shows which method extends better to new streets; it does not
  show that the model is useful against the trivial answer. The M3 re-evaluation (model
  comparison above, [docs/evaluation.md](docs/evaluation.md)) tests this on spatially held-out
  cells.
- *Bengaluru zoning is incomplete.* OSM land use and roads for Bengaluru are missing (Overpass
  timeouts), so its cells are silence zones near schools, hospitals and courts and otherwise
  assumed residential.
- CPCB counts use a strict rule (annual Leq > limit). Hyderabad Jeedimetla's 2020 night
  reading is exactly 70.0 dB, its limit, so Hyderabad is 9 of 10 under this rule and 10 of 10
  with ≥.

Generated by `maunam validate` from the committed snapshots only (NoiseCapture source, no app
contributions); raw output in `data/validation/results.json`.
<!-- BEGIN:results:provenance -->
Provenance: code `d1e99e80c087`, Python 3.12.16, maunam 0.1.0, numpy 2.5.5, pandas 3.1.2, pyproj 3.8.0, scikit-learn 1.10.0, scipy 1.18.1, shapely 2.2.0. Seeds: bootstrap_track_resample=42, gp_fit=0. 9 snapshot files, sha256-verified against `data/snapshots/manifest.json`; crowd data restricted to `noisecapture-india`.
<!-- END:results:provenance -->

The phone-calibration study and ground-truth field campaign (milestone M5) have protocols and
analysis code ([docs/field/README.md](docs/field/README.md)) but no field data yet. Until they
are done, the noise levels above rest on uncalibrated phones.

## Limitations

- Phone microphones are uncalibrated (±5 dB or worse). Levels are indicative and are meant to
  direct a calibrated survey, not replace one.
- Crowd coverage is uneven: dense along a few walked routes, absent elsewhere. The map shows
  blanks rather than inventing values. In v2's India-wide layer, thin places are shown with a
  *sparse* tier rather than hidden.
- CPCB station figures are annual Leq for 2019–20; <!-- BEGIN:results:crowd-years -->crowd data spans 2017–2025 (Chennai 94.7% from 2021–23; Bengaluru 28.2% from 2021–23 but 50.2% from 2019 alone, by sample count)<!-- END:results:crowd-years -->.
  Comparisons across them are indicative.
- Zone class comes from OSM land use and the silence-zone rule, not from notified zoning maps.
  Religious places are not treated as silence zones by default (the Rules' wording is ambiguous).
- Two cities have a modelled noise surface (Chennai, Bengaluru). Other CPCB cities appear as
  stations only.
- The hotspot model does not beat the trivial "flag every cell" predictor at current base
  rates (see the model comparison above).
- **Air quality (v2, in review):** the modelled layer is a coarse (~0.4°) atmospheric-model
  estimate. It cannot resolve a single street, a construction site or a local fire, and it is
  not a measurement. The AQI Deci-Breath computes uses CPCB's published breakpoints but is **not the
  official CPCB bulletin**. CPCB station data is a rolling snapshot; history exists only from
  the time Deci-Breath started archiving it.
- Nothing here has been independently audited or validated against a calibrated field
  campaign.

## Run it

One command (Docker):

```sh
docker compose up --build
```

Web app <http://localhost:5173>, API docs <http://localhost:8000/api/docs>, captured email
<http://localhost:8025>. On first start the API loads `data/snapshots` and runs the pipeline
(a few minutes). Copy `.env.example` to `.env` to set an admin account or Google sign-in.

Other tasks: `make test`, `make lint`, `make fetch` (re-pull sources), `make validate`.
Contributor guide, including the rule that README numbers come only from
`scripts/render_tables.py`: [CONTRIBUTING.md](CONTRIBUTING.md).

Deploy: `render.yaml` is a free-tier Render blueprint (web + Postgres + Redis). See
[docs/architecture.md](docs/architecture.md#deployment).

## API overview

Interactive reference on any instance at `/api/docs`.

| Prefix | Use | Auth |
|---|---|---|
| `/api/v1/cities`, `/stations`, `/report`, `/routes/quiet`, `/sources`, `/legal` | Map, address report, quiet routes, provenance (used by the web app) | none; 120 requests/min per IP or account |
| `/api/public/v1/*` | Read-only public API: cities, hotspots, levels, stations, sources ([docs/api.md](docs/api.md)) | `X-API-Key`; 60 requests/min per key |
| `/api/v1/places` | India-wide noise places with confidence tiers | v2 (in review) |
| `/api/v1/air/*` | Modelled and measured air quality, computed NAQI | v2 (in review) |

Every level carries a `provenance` field. Crowd-derived responses are ODbL 1.0; attribute
"Maunam, NoiseCapture contributors, OpenStreetMap contributors, CPCB".

## Data sources and licences

Each v1 source was checked for reachability and licence on 19 Dec 2026. Full log:
[docs/data-sources.md](docs/data-sources.md). What we could add next, and what is not legally
possible (traffic feeds, mobile-network data): [docs/data-collection-strategy.md](docs/data-collection-strategy.md).

| Source | Use | Licence | Status |
|---|---|---|---|
| CPCB NANMN zone-wise noise, 7 cities, 2019–20 (data.gov.in) | Official station levels, 70 stations | GODL-India | Verified |
| CPCB NANMN 2015 and 2011–14 tables | Trend | GODL-India | Verified |
| KSPCB Bengaluru monthly station series | — | GODL-India | **Unavailable** (HTTP 403, not API-enabled) |
| NoiseCapture India export (Univ. Gustave Eiffel / CNRS) | Crowd measurements | ODbL 1.0 | Verified |
| OpenStreetMap via Overpass | Schools, hospitals, courts, markets, roads, land use | ODbL 1.0 | Verified |
| NYC 311 noise complaints | Validates complaint de-duplication only | NYC Open Data ToU | Verified (validation only) |
| Barcelona noise monitoring network | — | CC BY 4.0 | **Unavailable** (readings HTTP 403) |
| SONYC-UST (Zenodo) | — | CC BY 4.0 | **Not usable** (audio + labels, no SPL series) |
| Open-Meteo air-quality API (CAMS) | Modelled air quality | CC BY 4.0; free tier is non-commercial | v2 (in review) |
| CPCB CAAQMS real-time stations (data.gov.in) | Measured air quality | GODL-India | v2 (in review), needs a free key |

CPCB does not publish noise-station coordinates; stations are placed by geocoding their
published names and are marked approximate. One (Lucknow P.G.I.) could not be placed and is
shown in tables only.

## Methodology (short, noise)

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

Details and equations: [docs/methodology.md](docs/methodology.md). Air-quality method:
see [docs/air-quality.md](docs/air-quality.md) (v2, in review). Design decisions:
[docs/adr/](docs/adr/).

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
  API --> WEB[React PWA\nMapLibre]
  API --> PUB[Public API\nX-API-Key]
  OSRM[OSRM foot router] --> API
  NOM[Nominatim] --> API
```

This is the v1 data path. v2 adds committed India-wide noise artifacts and an air-quality
fetcher (see [docs/adr/](docs/adr/)). More in [docs/architecture.md](docs/architecture.md).

## How to help

- **Record noise.** Sign in, become a contributor and use *Record* on your phone. Only the
  level (dB) and a position snapped to a 100 m square are sent, never audio
  ([docs/privacy.md](docs/privacy.md)). You can also record with
  [NoiseCapture](https://noise-planet.org/noisecapture.html), whose open data Deci-Breath uses.
- **Calibrate.** If you can borrow a Class 1 or 2 sound level meter, the phone-calibration
  protocol is in [docs/field/](docs/field/README.md).
- **Build an air sensor with a college, school or RWA.** Low-cost PM sensors need calibration
  against a nearby CPCB station; see [docs/data-collection-strategy.md](docs/data-collection-strategy.md).
- **Review a translation.** Hindi, Tamil and Kannada strings are machine-assisted and need
  native-speaker review ([CONTRIBUTING.md](CONTRIBUTING.md)).
- **Report a wrong number or place** by opening an issue; corrections follow
  [docs/governance.md](docs/governance.md).

## Disclaimer

Deci-Breath is an independent open project. It is **not a Government of India service** and is not
affiliated with, or endorsed by, CPCB, any State Pollution Control Board, or any government
body. Station data is republished from public sources under their licences. Modelled values are
estimates, not measurements. The AQI shown is computed by Deci-Breath and is not the official CPCB
bulletin. Noise levels from phones are indicative. Nothing here is medical advice or, on its
own, legal evidence. Map boundaries are indicative ([docs/adr/0006-map-boundary-policy.md](docs/adr/0006-map-boundary-policy.md)).
Governance, corrections and independence: [docs/governance.md](docs/governance.md).

## History

This repository began as a K-Means demo on randomly generated decibel values around
Tiruchirappalli (commit `6ed7dc3`). That prototype and its simulated data were removed; the
Tamil Nadu focus was kept. v1 (Maunam) covered noise in Chennai and Bengaluru. v2 adds air
quality and India-wide coverage under the umbrella name Deci-Breath
([ADR 0001](docs/adr/0001-umbrella-brand-anila.md), [CHANGELOG.md](CHANGELOG.md)).

## Licence

Code: MIT ([LICENSE](LICENSE)). Data keeps its own licence — see
[data/snapshots/LICENSES.md](data/snapshots/LICENSES.md). NoiseCapture-derived data is ODbL;
please cite Bocher et al. 2017, *Data in Brief* 14, 498–503. Open-Meteo air-quality data is
CC BY 4.0 (attribute Open-Meteo and the Copernicus Atmosphere Monitoring Service). CPCB data
is GODL-India.
