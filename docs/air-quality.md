# Air quality (Deci-Breath layer)

Maunam covers noise. The air-quality layer, part of the "Deci-Breath" umbrella, covers all of India.
It has two sources, and they are always kept apart:

| | Modelled | Measured |
|---|---|---|
| Source | CAMS global forecasts via the Open-Meteo Air Quality API | CPCB CAAQMS stations via data.gov.in |
| Coverage | All of India, ~0.5° sampling grid plus 67 city centres | Only where a station reports |
| Resolution | ~0.4° (about 45 km) model grid | A point (the station) |
| History | Past 24 h + up to 48 h forecast | Current snapshot only |
| Key needed | No | Yes (`DATAGOV_API_KEY`) |
| Licence | CC BY 4.0 | Government Open Data License – India |
| Our NAQI | Computed by us from concentrations | **Not** computed: values are shown as published |

Code: `backend/maunam/air/`, routes in `backend/maunam/api/routes/air.py`. Tests:
`backend/tests/test_air_*.py`.

## What "modelled" means

The modelled values come from the Copernicus Atmosphere Monitoring Service (CAMS) global
atmospheric composition forecast. The model grid is about 0.4° (~45 km); it is updated every
12 hours. Open-Meteo serves it as hourly surface concentrations.

* It is **not a measurement**. It is a model estimate for a ~45 km cell.
* It **misses street-level hotspots**: a busy junction, a construction site, a brick kiln or
  a waste fire will not show up.
* It is **not the CPCB official AQI**. CPCB publishes the official AQI from its stations; ours is
  the same NAQI formula applied to model concentrations.
* Model errors can be large and pollutant-specific. In the one-off example below, Mumbai's
  modelled afternoon ozone peaked at 285–329 µg/m³ and ozone, not PM, set the NAQI. Treat a
  modelled O3-driven index with caution and compare with a nearby station where one exists.
* NH3 is not available from CAMS via Open-Meteo for India (it is Europe-only), so the modelled
  NAQI uses six pollutants: PM2.5, PM10, NO2, O3, SO2 and CO.

## What "measured" means

With `DATAGOV_API_KEY` set, the service also reads the data.gov.in resource
`3b01bcb8-0b14-4abf-b6f2-c1bfd384ba69` ("Real time Air Quality Index from various locations",
published by CPCB). Each row is one station and pollutant with `min_value`, `max_value` and
`avg_value`. It is a rolling current snapshot with no history.

**These values appear to be per-pollutant sub-indices, not concentrations.** data.gov.in does
not document the unit, so this is an inference. On 2026-12-20 the CO rows read 20–94; CO in
mg/m³ is typically 0.3–3, and in µg/m³ it would be in the hundreds or thousands. We therefore:

* show the values as published, labelled "reported per-pollutant sub-index (inferred)";
* never feed them into our concentration-based NAQI;
* expose the largest reported value and its pollutant as `max_reported_subindex`, which is
  **not** the official station AQI.

A station is attached to `/air/at` only if it is within 25 km.

## NAQI method

Indian National Air Quality Index (CPCB, launched 17 October 2014). Sources: the PIB press release
of MoEF&CC, 17 Oct 2014, and the CPCB National AQI report and calculator. The table, the
averaging rules and the minimum-data rule are reproduced on the Government of India Arthapedia
page: <https://ies.gov.in/arthapedia/concept/national-air-quality-index>. CPCB's own page
(`cpcb.nic.in/AQI_new.php`) redirected to a "Page Not Found" when we checked on 2026-12-20.

Breakpoints (µg/m³; CO in mg/m³):

| Category (index) | PM10 24h | PM2.5 24h | NO2 24h | O3 8h | CO 8h | SO2 24h | NH3 24h |
|---|---|---|---|---|---|---|---|
| Good (0–50) | 0–50 | 0–30 | 0–40 | 0–50 | 0–1.0 | 0–40 | 0–200 |
| Satisfactory (51–100) | 51–100 | 31–60 | 41–80 | 51–100 | 1.1–2.0 | 41–80 | 201–400 |
| Moderate (101–200) | 101–250 | 61–90 | 81–180 | 101–168 | 2.1–10 | 81–380 | 401–800 |
| Poor (201–300) | 251–350 | 91–120 | 181–280 | 169–208 | 10–17 | 381–800 | 801–1200 |
| Very poor (301–400) | 351–430 | 121–250 | 281–400 | 209–748 | 17–34 | 801–1600 | 1200–1800 |
| Severe (401–500) | >430 | >250 | >400 | >748 | >34 | >1600 | >1800 |

Rules from CPCB:

* Sub-index by linear interpolation within the band. The overall AQI is the **maximum**
  sub-index; the **prominent pollutant** is the one that sets it.
* 24-hour averages for PM10, PM2.5, NO2, SO2 and NH3; 8-hour averages for O3 and CO.
* A sub-index needs at least **16 hours** of data in the 24-hour window.
* The overall AQI needs at least **three pollutants**, one of which must be **PM2.5 or PM10**.

Choices that are ours (CPCB does not specify them for this use):

* **Continuous interpolation.** The CPCB table has integer gaps (PM2.5 "0–30" then "31–60"). We
  join adjacent bands at the edge: 30 → 50, 60 → 100. Every concentration gets exactly one index
  and nothing falls through a gap. The result is rounded half up to an integer.
* **Severe band.** The table gives no upper concentration for Severe. We continue the Very poor
  slope for one more band width (PM2.5 250–380 → 401–500; PM10 430–510; NO2 400–520;
  O3 748–1287; CO 34–51; SO2 1600–2400; NH3 1800–2400). The index is capped at 500.
* **O3 and CO.** For each hour we take the maximum of the 8-hour running means over the
  preceding 24 hours. Each 8-hour mean needs at least 6 of 8 hours (the same two-thirds ratio as
  16 of 24).
* **Units.** Open-Meteo reports CO in µg/m³; we divide by 1,000 to get mg/m³.
* **Forecast hours** use model forecast concentrations with the same rules.

Category colours (CPCB): Good `#00B050`, Satisfactory `#92D050`, Moderate `#FFFF00`,
Poor `#FF9900`, Very poor `#FF0000`, Severe `#C00000`. Every response also carries a text
label; never rely on colour alone.

### Advice

`/air/at` returns the CPCB "possible health impacts" statement for the category, plus a short
general activity suggestion. For example, at Poor and worse: sensitive groups (people with lung
or heart disease, children, older adults) should reduce prolonged or heavy outdoor exertion.
It is general information, not medical advice, and makes no other health claims.

### Reference: NAAQS 2009

National Ambient Air Quality Standards, notified by MoEF as G.S.R. 826(E) (Environment
(Protection) Seventh Amendment Rules, 2009), dated 16 November 2009. CPCB's published version
is dated 18 November 2009. Units are µg/m³ unless stated.

| Pollutant | Annual | 24 h | 8 h | 1 h |
|---|---|---|---|---|
| PM10 | 60 | 100 | | |
| PM2.5 | 40 | 60 | | |
| NO2 | 40 | 80 | | |
| SO2 | 50 | 80 | | |
| O3 | | | 100 | 180 |
| CO (mg/m³) | | | 2 | 4 |
| NH3 | 100 | 400 | | |

## How it runs (and what it costs upstream)

* The sampling points are in `data/air/points.json`: 1,150 grid points every 0.5° that fall on
  India's land area, plus 67 named city centres (state and UT capitals and large cities):
  **1,217 points**. The land mask was geoBoundaries IND ADM0 (gbOpen), sourced from DataMeet,
  licence CC BY 2.5 IN. Its URL and sha256 are in the file's `_provenance` header. The outline
  was used only to choose points; it is not shipped or displayed.
* A background thread, started from the FastAPI lifespan, wakes every 60 minutes (sooner when a
  retry is due).
  * A full refresh (every point) runs when the last one that brought data is older than
    `AIR_FETCH_HOURS`, default 6.
  * Each call asks for 50 coordinates (`AIR_BATCH_SIZE`, at most 100), `past_days=1`,
    `forecast_days=3`, `timezone=Asia/Kolkata`. `forecast_days` counts calendar days in IST
    starting today: with 2 the forecast ended at 23:00 tomorrow, only ~25 h ahead late in the
    evening, so the app could not honestly say "next 48 hours". With 3 it reaches at least 48 h
    past the fetch hour. `/air/at` returns the real horizon (`forecast_hours`, `forecast_until`).
* Open-Meteo's free tier is non-commercial and allows 600 calls/minute, 5,000/hour and
  10,000/day per IP. A multi-location request is weighted: each coordinate counts as one call (and
  more than 10 variables or more than 2 weeks of data would count extra; we ask for 6 variables
  over 4 days, so exactly 1 per coordinate). One full refresh of 1,217 points is about 1,217 calls;
  every 6 hours that is about 4,900 calls/day. CAMS only updates every 12 hours, so an hourly
  fetch would add little.
* Render's free tier shares its outbound IP with other tenants, who use the same per-IP limits.
  The first version sent 100 coordinates every 12 s (500 calls/minute) and got HTTP 429 from the
  fifth batch on, leaving two thirds of India 11+ hours old. Now:
  * Requests are paced by weighted calls: `AIR_CALLS_PER_MINUTE`, default 150 (a quarter of the
    limit), so a full refresh takes about 8 minutes in the background.
  * A 429 honours `Retry-After` (seconds or an HTTP date). Without it, "Minutely API request limit
    exceeded" waits 60 s and anything else backs off exponentially (5, 10, 20 s); every wait gets
    up to 50% random jitter. "Hourly"/"Daily" limits, a `Retry-After` over 2 minutes, or a batch
    still refused after 3 retries end the refresh at once: the remaining batches are reported as
    not tried, instead of hammering the API.
  * Each refresh is bounded by `AIR_MAX_CALLS` (60 HTTP requests) and `AIR_TIME_BUDGET_S`
    (20 minutes, waits included).
  * Every weighted call sent, refused ones included, counts against a rolling 24-hour budget
    (`AIR_DAILY_LOCATION_BUDGET`, default 8,000). If the budget cannot cover a whole refresh, the
    points that do not fit are deferred.
* Partial results are merged point by point. Every point keeps its last good series and its own
  fetch time until new data for it arrives, and the snapshot is replaced as soon as any new data
  arrives (there is no longer an all-or-nothing threshold).
* Points whose batch failed are retried after `AIR_RETRY_MINUTES` (default 30), then 60, 120 …
  minutes (at most `AIR_FETCH_HOURS`) while they keep failing; only those points are asked for.
* The budget, the failed points and the retry schedule are stored in Postgres (table
  `air_refresh_state`, migration 0005; also `air_refresh_state.json` in `AIR_CACHE_DIR`), so a
  restart neither forgets what was spent nor refetches everything.
* CPCB (if configured) is read every `AIR_REFRESH_MINUTES`.
* The snapshot stays in memory. Requests never call upstream, and refreshes are single-flight.
* Failure handling:
  * While any point could not be refreshed, `status` is `degraded` and `errors` names the failed
    batches (e.g. `open-meteo: points 400-449: HTTP 429 …`) and when the next try is.
  * `refresh` in every response gives `failed_points`, `failed_ranges`, `stale_points`,
    `last_attempt_at`, `next_attempt_at`, `calls_last_24h` and `daily_call_budget`.
* Staleness is per point: a point is `stale` when its own data is older than `AIR_STALE_HOURS`
  (default 9: the 6-hour fetch interval plus 3 hours of grace). In `/air/grid`, `generated_at` is
  the fetch time of the *oldest* point (so "updated" never overstates freshness),
  `latest_fetched_at` the newest, `stale` is true if any point is stale, and each point carries
  `fetched_at` and `stale`. In `/air/at`, `generated_at` and `stale` describe the grid point used.
* The last good snapshot is also kept in Postgres (table `air_snapshot`, one row; `AIR_CACHE_DB=0`
  turns this off). Render's free tier stops the app after about 15 idle minutes and has no
  persistent disk; without this row every wake-up started empty. On restart the app serves the
  stored snapshot at once and refetches only what is due.
* With `AIR_CACHE_DIR` set, the snapshot is also written to disk (`air_snapshot.npz`). When both
  exist, the newer one wins.
* Until the first snapshot exists, the endpoints return `503 {"status":"warming_up"}`. A cold
  start takes about 8 minutes because of the pacing (the first batches arrive within seconds but
  the snapshot is built when the refresh ends).

Environment variables are documented in `backend/maunam/air/settings.py`. Tests and e2e set
`AIR_REFRESH=0`; with `ENV=test` the refresher is also off unless `AIR_REFRESH=1`.

## Owner setup

1. **Points file in the image.** The production Dockerfile copies only `data/snapshots`. Add
   `COPY data/air /data/air`, or set `AIR_POINTS_FILE`; otherwise the service has no points and
   stays `warming_up`.
2. **Measured layer (optional).**
   * Register at <https://data.gov.in> and create an API key (My Account → API key).
   * Add it as `DATAGOV_API_KEY`: a Render environment variable for the service, and a GitHub
     Actions secret if a workflow needs it.
   * Never commit it. The public sample key returns only 10 rows per request.
3. **Optional.** Set `AIR_CACHE_DIR` to a persistent disk path. Not needed on Render: the
   database row already makes restarts warm.

## Attribution (must be shown wherever the data is shown)

* Modelled: "Copernicus Atmosphere Monitoring Service (CAMS) global forecasts, via Open-Meteo
  (open-meteo.com), CC BY 4.0."
* Measured: "Source: CPCB via data.gov.in" (Government Open Data License – India).

Every API response carries its `attribution`.

## API

All responses carry `Cache-Control: public, max-age=300, stale-while-revalidate=600`.
Coordinates outside 6–38° N, 68–98° E return 422.

* `GET /api/v1/air/grid?hour=<ISO hour>`: every sampling point at one hour (default: the
  latest hour).
  * Each point is `{lat, lon, name|null, naqi, category, prominent, pm25, pm10, no2, o3, so2, co,
    fetched_at, stale}`.
  * Pollutant values are hourly model concentrations at that hour; `co` is in mg/m³.
  * The response also has `provenance: "modelled"`, `model`, `resolution_deg: 0.4`,
    `attribution`, `generated_at` (oldest point), `latest_fetched_at`, `status`, `stale`,
    `errors`, `refresh`, `latest_hour` and `hours` (the valid hours).
* `GET /api/v1/air/at?lat=&lon=` returns:
  * `point`: the requested location.
  * `modelled`: the nearest sampling point, with `naqi`, `category`, `prominent`, `pollutants`,
    `hour`, `distance_km` and `provenance: "modelled"`.
  * `forecast`: up to 48 hourly `{hour, naqi, category}`; `forecast_hours` is how many there
    are (the real horizon, often less than 48 when the snapshot is hours old) and
    `forecast_until` the last one.
  * `measured`: the nearest CPCB station within 25 km, or `null`.
  * `advice`, `attribution`, `generated_at` and `stale` (of the grid point used),
    `latest_fetched_at`, `status`, `errors`, `refresh` and `notes`.
* `GET /api/v1/air/stations` returns `{configured, provenance: "measured", fetched_at,
  values_are, attribution, items}`.

```sh
curl 'https://<host>/api/v1/air/at?lat=28.61&lon=77.21'
curl 'https://<host>/api/v1/air/grid?hour=2026-12-20T14:00:00%2B05:30'
```

## One-off example (real call, not a benchmark)

A single real call to Open-Meteo for three points, run through this code on
2026-12-19T19:44:39Z (2026-12-20 01:14 IST). It is shown only to illustrate the output; the
values change every model run.
Raw output:

```text
refresh replaced: True status: ok errors: []
run at (UTC): 2026-12-19T19:44:39+00:00
{"generated_at": "2026-12-19T19:44:39.215967+00:00", "latest_hour": "2026-12-20T01:00:00+05:30", "hour": "2026-12-20T01:00:00+05:30", "status": "ok", "stale": false}
{"lat": 28.61, "lon": 77.21, "name": "New Delhi", "naqi": 196, "category": "moderate", "prominent": "pm25", "pm25": 92.9, "pm10": 94.1, "no2": 32.0, "o3": 49.0, "so2": 27.4, "co": 2.2}
{"lat": 19.08, "lon": 72.88, "name": "Mumbai", "naqi": 301, "category": "very_poor", "prominent": "o3", "pm25": 48.2, "pm10": 50.4, "no2": 26.7, "o3": 78.0, "so2": 25.4, "co": 0.63}
{"lat": 13.08, "lon": 80.27, "name": "Chennai", "naqi": 126, "category": "moderate", "prominent": "o3", "pm25": 61.5, "pm10": 70.8, "no2": 6.3, "o3": 102.0, "so2": 7.2, "co": 0.25}
forecast (Delhi, next 6 of 48h): [{"hour": "2026-12-20T02:00:00+05:30", "naqi": 196, "category": "moderate"}, {"hour": "2026-12-20T03:00:00+05:30", "naqi": 196, "category": "moderate"}, {"hour": "2026-12-20T04:00:00+05:30", "naqi": 196, "category": "moderate"}, {"hour": "2026-12-20T05:00:00+05:30", "naqi": 196, "category": "moderate"}, {"hour": "2026-12-20T06:00:00+05:30", "naqi": 197, "category": "moderate"}, {"hour": "2026-12-20T07:00:00+05:30", "naqi": 196, "category": "moderate"}]
```

How to read it:

* `naqi` uses 24-hour (PM, NO2, SO2) and 8-hour-max (O3, CO) averages.
* The pollutant columns are the model's hourly values at 01:00 IST. That is why Mumbai's index
  (301, O3) is high while its 01:00 ozone is 78 µg/m³: its maximum 8-hour ozone mean in the
  preceding 24 hours (11:00–18:00 on 19 Dec) was about 211 µg/m³, just over the 208 Poor/Very
  poor edge.
* Mumbai shows the caution above about modelled ozone.

## Limitations

* About 45 km model resolution; coastal and hill cells mix land and sea or valley and ridge.
* Model biases are not corrected here. We do no calibration against CPCB stations.
* The measured layer's unit is inferred, not documented by data.gov.in.
* The CPCB rules are cited from a Government of India secondary page because the CPCB page was
  unavailable when checked.
* Open-Meteo's free tier is for non-commercial use. A commercial deployment needs an Open-Meteo
  subscription (API key), or its own CAMS pipeline.
* This layer has not been validated against measurements. Nothing here is a validated product.

## Published mirror (why the server reads GitHub first)

Free APIs such as Open-Meteo limit requests per IP address. Render's free tier shares its outbound
IP with other tenants, so the shared quota can be exhausted by others (observed 20 Dec 2026: "Daily
API request limit exceeded" after only 50 of our calls). `.github/workflows/air-mirror.yml` therefore
fetches the full snapshot every 3 hours from a GitHub runner and publishes it as one file on the
`air-data` branch (force-pushed, single commit). The server reads that file first
(`AIR_MIRROR_URL`, default `https://raw.githubusercontent.com/Sarika1205/Deci-Breath/air-data/air_snapshot.npz`;
empty disables it) and uses it if its oldest point is younger than `AIR_FETCH_HOURS` and newer than
what it already has. Otherwise it falls back to calling Open-Meteo itself, as before. The data and
its provenance are unchanged: modelled CAMS values via Open-Meteo, CC BY 4.0.
