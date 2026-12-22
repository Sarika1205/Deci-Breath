# Data collection strategy: how Deci-Breath gets data and stays up to date

The question this page answers: *how do we collect data and keep the site updated — weather,
satellite, traffic signals, mobile signals from each place?* For each source it gives an honest
verdict:

- **Now** — usable today, no key or account.
- **Free key** — usable after a free registration.
- **Partnership** — needs an agreement (MoU, data-sharing letter) or an RTI request.
- **Not possible** — legally or contractually ruled out, or no longer exists.

Findings were checked in December 2026. Terms change; re-check a source's terms before relying
on it, and record the check in [data-sources.md](data-sources.md). Nothing below is a claim that
a partnership exists: none does today.

## Summary

| Source | What it gives | Verdict | Status in Deci-Breath |
|---|---|---|---|
| Open-Meteo air quality (CAMS) | Modelled PM2.5, PM10, NO₂, SO₂, O₃, CO, ~0.4° grid | **Now** (non-commercial) | Live (v2) |
| CPCB CAAQMS via data.gov.in | Measured hourly station readings | **Free key** | Supported (v2), optional; not enabled on the public demo |
| OpenAQ v3 | Measured readings, aggregated from many networks | **Free key** | Candidate |
| WAQI / aqicn.org | Station AQI | **Not possible** (terms) | Excluded |
| Sentinel-5P TROPOMI NO₂ | Satellite column NO₂, ~5.5 × 3.5 km, daily | **Free account** | Planned |
| NASA MODIS / VIIRS AOD | Satellite aerosol optical depth | **Free account** | Planned |
| Google Earth Engine | Processing platform for the above | Free for non-commercial | Avoid in production |
| Open-Meteo weather | Wind, boundary layer, temperature; archive to 1940 | **Now** | Planned (context) |
| OSM via Geofabrik India extract | Roads, land use, sensitive sites | **Now** | Planned (replaces Overpass for covariates) |
| geoBoundaries ADM2 + Datameet outline | District boundaries, India outline | **Now** | v2 ([ADR 0006](adr/0006-map-boundary-policy.md)) |
| Live traffic (Google, TomTom, HERE, signals) | Congestion, speeds | **Not possible** for our use | Proxies only |
| Mobile-network data (carriers) | Device locations, signal | **Not possible** | Excluded |
| OpenCelliD | Cell-tower locations | **Now** (CC BY-SA 4.0) | Weak proxy only |
| In-app phone noise recorder | Crowd noise levels | **Now** | Live |
| NoiseCapture | Crowd noise, worldwide | **Now** (ODbL); partnership would help | Live |
| Low-cost PM sensor kits | Hyper-local PM2.5/PM10 | **Partnership** (colleges, RWAs, schools) | Proposed |
| Sensor.community, PurpleAir | Low-cost sensor networks | Too sparse / paid | Not used |
| CPCB NANMN real-time noise | Measured noise, 70 stations | **Partnership / RTI** | Annual tables only |

## Air quality

### Open-Meteo air-quality API (CAMS) — now

- Keyless HTTP API serving Copernicus Atmosphere Monitoring Service model output; ~0.4° grid
  (tens of kilometres), hourly, with forecasts. Licence CC BY 4.0; attribute Open-Meteo and CAMS.
- The free tier is for **non-commercial use, under 10,000 calls per day**. Deci-Breath must cache by
  grid cell and hour and stay non-commercial, or move to a paid plan or a self-hosted Open-Meteo.
- It is a model, not a measurement. It cannot see a single road, construction site or local
  fire. See [ADR 0003](adr/0003-modelled-air-open-meteo.md).
- Docs: <https://open-meteo.com/en/docs/air-quality-api>, terms: <https://open-meteo.com/en/terms>.

### CPCB CAAQMS via data.gov.in — free key

- Resource `3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69` ("Real time Air Quality Index from various
  locations"): <https://www.data.gov.in/resource/real-time-air-quality-index-various-locations>.
- Needs a free data.gov.in API key. Licence: Government Open Data License – India (GODL).
- It is an **hourly rolling snapshot with no history**: if we do not fetch it, that hour is gone
  for us. Deci-Breath must archive each snapshot itself (hashed, append-only) to build a time series.
- Measured, but station siting, gaps and instrument status are outside our control; values are
  shown as station readings with their timestamp.

### OpenAQ v3 — free key

- Aggregates government and research monitors worldwide, including Indian CPCB stations, with
  history. Free API key; limits 60 requests per minute and 2,000 per hour.
- Useful as a history backfill and cross-check for the CAAQMS archive. Each provider's licence
  passes through and must be recorded per station.
- Docs: <https://docs.openaq.org/>.

### WAQI / aqicn.org — excluded

- Its terms forbid redistributing cached or archived data, which is exactly what an open
  dataset does. Not used, not scraped. Terms: <https://aqicn.org/api/tos/>.

### Satellites — free account, planned

- **Sentinel-5P TROPOMI NO₂** (Copernicus Data Space Ecosystem,
  <https://dataspace.copernicus.eu/>). The catalogue can be searched without a key; downloading
  needs a free account. ~5.5 × 3.5 km pixels, one daytime overpass (early afternoon local time),
  gaps under cloud, so monsoon months are thin. It measures the tropospheric **column**, not
  ground-level concentration. Required notice: "Contains modified Copernicus Sentinel data
  [year]".
- **NASA MODIS / VIIRS aerosol optical depth** (LAADS DAAC / Earthdata,
  <https://www.earthdata.nasa.gov/>). Free Earthdata login. AOD relates to PM2.5 only through a
  model with humidity and boundary-layer height; it is a covariate, not a PM2.5 reading.
- **Google Earth Engine** is free for registered non-commercial use and convenient for research,
  but its terms and quotas make it unsuitable as a production dependency. Use it for exploration
  only; production pulls go to the Copernicus and NASA archives directly.

## Weather — now

- **Open-Meteo weather and historical archive** (<https://open-meteo.com/en/docs>,
  <https://open-meteo.com/en/docs/historical-weather-api>): keyless, archive back to 1940, same
  non-commercial terms. Planned use: wind speed and direction, boundary-layer height and
  temperature profile as **context** ("low wind and a shallow boundary layer tonight: pollution
  is likely to build up"), and as covariates for any future model. Weather does not change a
  measured value.

## Places, roads and boundaries — now

- **OpenStreetMap via the Geofabrik India extract** (<https://download.geofabrik.de/asia/india.html>):
  a ~1.7 GB PBF, rebuilt daily, ODbL 1.0. Planned for road class and density, land use, and
  schools, hospitals and courts (silence zones). Processed offline, results committed.
- The public **Overpass API must not be used as an app backend**: it is a shared volunteer
  service, it timed out and returned 502/504 during v1 ([data-sources.md](data-sources.md)), and
  its usage policy is for light use. v1 used it only for one-off snapshots.
- **Boundaries:** geoBoundaries ADM2 (ODbL, 736 districts in the release checked) for
  aggregation; India's external outline must follow the official claims (Survey of India;
  legal sensitivity under the Criminal Law Amendment Act, 1961), so Deci-Breath uses Datameet's
  composite India boundary (CC BY 4.0) and labels all boundaries indicative. See
  [ADR 0006](adr/0006-map-boundary-policy.md).

## Traffic — proxies only

Traffic is the main driver of urban noise and of roadside NO₂, so this is the most-asked-for
source and the least available one.

| Source | Finding |
|---|---|
| Uber Movement | Decommissioned; no longer available. |
| Google Maps Platform | Terms forbid storing traffic data or building derived datasets or layers from it. Not usable. |
| TomTom, HERE | Free tiers restrict storing results and building derived databases; commercial licences are needed for what we would do. |
| Traffic-signal controllers (city ITMS) | Not published as open feeds. Held by city traffic police and Smart City SPVs. |

What we do instead:

- **Proxies now:** OSM road class and road density (from the Geofabrik extract) and published
  **GTFS** bus feeds where cities publish them (stop and route frequency as a proxy for bus
  traffic). These describe where traffic *can* be, not how much there is at a given hour.
- **Partnership:** ask Smart City SPVs and traffic police for aggregated counts (hourly volume
  per junction) under a data-sharing MoU. Aggregates only; no vehicle or plate data.

## Mobile-network data — not possible

- **Raw carrier location or signal data is not available** to third parties. Telecom licence
  conditions and the Telecommunications Act, 2023 restrict disclosure of subscriber and network
  data, and the Digital Personal Data Protection Act, 2023 requires consent for processing
  personal data. Location traces are personal data. Deci-Breath will not seek, buy or accept such data.
- **OpenCelliD** (<https://opencellid.org/>) publishes crowd-sourced cell-tower locations under
  CC BY-SA 4.0. Tower density is at best a rough proxy for built-up density and is not used in
  any published number; the share-alike licence would also apply to derived data.
- **TRAI MySpeed** measures mobile broadband speed. It has nothing to do with pollution.

## Crowd and low-cost sensors

### In-app phone noise recorder — live

- Sends **aggregated levels only** (LAeq, Lmax, duration), never audio. Position is snapped to a
  100 m square on the server before storage; contributors consent at recording time and can
  download or delete their data ([privacy.md](privacy.md)).
- Phones are uncalibrated. The calibration study protocol is ready
  ([field/calibration-protocol.md](field/calibration-protocol.md)); until it is run, readings are
  capped in confidence.

### NoiseCapture — now; partnership would help

- The NoiseCapture India export (Université Gustave Eiffel / CNRS, ODbL) is Deci-Breath's main noise
  source. A partnership could mean pointing Indian volunteers to NoiseCapture campaigns and
  sharing calibration results, so that data collected for Deci-Breath is also open there. Not yet
  approached.

### Low-cost PM sensor kits — partnership

- An SDS011 or PMS5003 particle sensor on an ESP32 board costs roughly ₹2,000–3,000 per kit.
  Candidate hosts: engineering colleges, RWAs, schools, NSS and NCC units.
- These sensors **read high in humid air** (particles absorb water), which matters in coastal
  and monsoon conditions. Every kit needs co-location with a nearby CAAQMS station for a period,
  a humidity correction, and published calibration coefficients before its data is shown, and
  then only as "low-cost sensor, calibrated against station X".
- Kit design, firmware and the calibration protocol are future work; nothing is built yet.

### Existing low-cost networks — not useful today

- **Sensor.community** has only **1 active sensor in India** at the time of checking
  (<https://sensor.community/>). It is a good open firmware and upload target for our own kits.
- **PurpleAir** data access is paid, with terms that restrict redistribution. Not used.

### CPCB NANMN real-time noise — partnership or RTI

- CPCB runs 70 real-time noise stations in 7 cities, but there is **no public API**. The
  data.gov.in noise tables Deci-Breath uses stop at 2020.
- Route: a data-sharing MoU with CPCB, or an RTI request for station coordinates and hourly or
  daily Leq series, published back as open data with CPCB credited.

## Update pipeline

Design for keeping the site current without silently publishing bad data. Owner of the
implementation: the v2 ops workstream ([operations.md](operations.md)).

| Feed | Schedule | Mechanism | Publication |
|---|---|---|---|
| Open-Meteo air (modelled) | Hourly | In-process refresh with cache per grid cell and hour | Automatic; shows model run time |
| CPCB CAAQMS (measured) | Hourly | Scheduled job fetches the snapshot and appends it to the archive | Automatic; station timestamp shown |
| NoiseCapture India export | Weekly change check | Scheduled GitHub Actions job downloads, hashes and compares | **Opens a pull request** with the new artifact and a diff of headline numbers; a human reviews and merges |
| OSM (Geofabrik) | Monthly or on demand | Offline job | Pull request |
| Satellite (planned) | Daily | Offline job | Pull request until proven stable |

Rules:

- **Snapshots are hashed** (sha256 in a manifest, as `data/snapshots/manifest.json` does today),
  so every published number can be traced to the bytes it came from.
- **Staleness is visible in the UI:** each layer shows "updated N hours ago"; when a feed fails
  past its expected interval the layer is marked stale rather than showing old data as current.
- **Noise and anything model-based change only by pull request**, under the model-change rule
  in [governance.md](governance.md). Automatic publication is limited to feeds that are
  republished as-is (station readings, model output with its run time).
- Failures alert the maintainer; they never fall back to generated or interpolated substitutes.

## Roadmap

| Stage | Work |
|---|---|
| **Now** (no keys) | Open-Meteo modelled air with hourly cache; Open-Meteo weather context; Geofabrik OSM covariates replacing Overpass; boundaries per ADR 0006; staleness in the UI; weekly NoiseCapture change-check PR. |
| **With free keys** | CPCB CAAQMS measured layer and our own hourly archive; OpenAQ backfill and cross-check; Sentinel-5P NO₂ and MODIS/VIIRS AOD as research covariates. |
| **Partnerships** | CPCB NANMN real-time noise (MoU or RTI); Smart City / traffic police aggregated counts; NoiseCapture collaboration; low-cost PM kits with colleges, RWAs, schools and NSS/NCC, calibrated against CAAQMS. |
| **Research** | Evaluate model-vs-station bias for air with held-out stations before any correction is published; satellite-plus-weather downscaling; phone calibration study (M5) and ground-truth campaign; GTFS and road proxies as noise covariates. |
