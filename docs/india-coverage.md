# India-wide noise coverage

Deci-Breath's Chennai and Bengaluru maps are full models: zoning, surfaces and hotspots. The rest
of India gets a lighter layer: **measured 150 m cells from phone recordings**, for every
district in the NoiseCapture India export where at least one recording survives cleaning.
Each place carries a confidence tier, so a district with three phone walks is never presented
like a city with hundreds.

Everything in this layer is a crowd measurement. Nothing is interpolated, modelled or checked
against legal limits. None of it has been validated against reference instruments.

## Source

| | |
|---|---|
| File | `https://data.noise-planet.org/dump/India.zip` |
| Size | 65,241,436 bytes |
| sha256 | `f7a2c206eca4d6ffdfc0524a5f7a54d99961601ad9b7bcd7097dce0c8120f293` |
| Last-Modified | Mon, 14 Jul 2025 11:26:20 GMT |
| Licence | ODbL 1.0 (database), DbCL (contents) |
| Contents | 382 `*.points.geojson` district files, 2,133,184 one-second LAeq samples, 2017-03-22 to 2025-07-13 (local dates of kept points) |

Attribution, which must accompany any use of the data: **Contains NoiseCapture data ©
Université Gustave Eiffel / CNRS (noise-planet.org), ODbL 1.0.**

Cite: Picaut et al., "An open-science crowdsourcing approach for producing community noise
maps using smartphones", Building and Environment 148 (2019) 20–33.

`data/india/SOURCE.json` records all of this, plus the code commit and every parameter used.

## Method

The builder is `backend/decibreath/india/` and reuses the city pipeline's rules:

1. **Read** each district's `*.points.geojson` from the zip without extracting it. Malformed
   rows (missing geometry, out-of-range coordinates, unparseable times) are dropped and
   counted.
2. **Clean** with `decibreath.ingest.noisecapture.clean`, unchanged: GPS accuracy ≤ 25 m, speed
   ≤ 7 m/s (not in a vehicle), level 25–115 dB(A), no duplicate (track, time), tracks of at
   least 10 samples.
3. **Place.** One place per district. Curated merges in `decibreath/india/overrides.json` join
   districts that form one metro: Hyderabad + Ranga Reddy (Medchal is not in this export), and
   Mumbai City + Mumbai Suburban. The same file gives current names (Bengaluru, Gurugram,
   Prayagraj …), aliases (Bangalore, Madras, Calcutta …), a few local-script names, and
   normalised state names. The export's own district name is always kept as an alias.
4. **Grid** in the UTM zone of the place's median longitude (`decibreath.ml.grid.MetricGrid`,
   150 m cells, the same cell indexing as the city pipeline).
5. **Aggregate** each cell separately for the legal day (06:00–22:00 IST) and night
   (22:00–06:00): first the energetic Leq of each phone track, then the energetic mean of
   those track Leqs, so one long walk counts once. `n_tracks_day` and `n_tracks_night` count
   tracks per band. A band with no tracks is `null`, never filled in.
6. **Publish** cells with the city pipeline's rule: drop a cell only if it is built solely
   from Deci-Breath contributors and has fewer than 3 of them. NoiseCapture tracks are never
   contributor tracks, so every NoiseCapture cell passes.
7. **Tier** each place from its cleaned data, using `decibreath/india/rules.json`:

| Tier | Rule | Meaning |
|---|---|---|
| `modelled` | ≥ 100 tracks and ≥ 300 publishable cells | Enough data for a GP surface later. **No surface is built yet**: these places serve measured cells only, like the others. |
| `measured` | ≥ 5 tracks and ≥ 20 publishable cells | Measured cells along the routes people walked. |
| `sparse` | ≥ 1 track | Thin data. The UI says "thin data, help measure". |

Tracks and cells are both required, because some districts have many recordings at a handful
of spots. Dhubri has 268 tracks in 11 cells and Madurai 67 tracks in 7 cells, so both are
`sparse`.

The UI shows both numbers next to the tier (recordings and measured squares) and explains
which threshold a place misses, so a place with many recordings in few cells is not a surprise.
The tier is about how much was measured: a `modelled`-tier place has no noise model yet, and
Chennai and Bengaluru's own city models are reported separately (`/cities`).

**Delhi.** The export files all of Delhi under one district called "West" (`NCT of Delhi_West`),
but its points span the whole territory (North, Central, South Delhi and the Gurugram border).
The place keeps the id `delhi-west` for stable links and is shown as "Delhi"; "Delhi (West)" and
"West" stay aliases.

`bbox` is the 1st to 99th percentile of the kept points' longitude and latitude, padded by
1 km, so a few stray points do not stretch a district's box across the state.

The vectorised aggregation was checked against the city pipeline's
`decibreath.ml.aggregate.aggregate_cells` on both committed city snapshots (raw output):

```
chennai day max|diff| dB = 2.842170943040401e-14 nan pattern equal: True equal at 0.1 dB: True track counts equal: True
chennai night max|diff| dB = 1.4210854715202004e-14 nan pattern equal: True equal at 0.1 dB: True track counts equal: True
bengaluru day max|diff| dB = 2.842170943040401e-14 nan pattern equal: True equal at 0.1 dB: True track counts equal: True
bengaluru night max|diff| dB = 0.0 nan pattern equal: True equal at 0.1 dB: True track counts equal: True
```

`backend/tests/test_india_registry.py::test_vectorised_aggregation_matches_city_pipeline`
repeats this check on synthetic data in CI.

## Counts (snapshot of 14 Jul 2025)

Cleaning, all 382 district files (from `SOURCE.json` → `summary`):

```
raw_points 2133184, kept_points 1533384
dropped: poor_gps 298655, in_vehicle_speed 199003, implausible_level 64630,
         duplicate 31601, short_track 5911, bad_coordinates 0, bad_time 0, no_geometry 0
places 283 (281 districts, 2 metro merges) in 34 states/UTs
excluded: 97 districts with no point surviving cleaning (4,806 raw points between them)
```

Per tier:

| Tier | Places | Tracks | Kept points | Publishable cells |
|---|---:|---:|---:|---:|
| modelled | 5 | 1,280 | 678,298 | 2,648 |
| measured | 35 | 1,891 | 597,515 | 3,569 |
| sparse | 243 | 1,438 | 257,571 | 1,069 |
| **all** | **283** | **4,609** | **1,533,384** | **7,286** |

Of the 7,286 cells, 6,743 have a day level and 848 a night level.

- `modelled`: ahmedabad, bardhaman, bengaluru, gandhinagar, thrissur
- `measured`: bhopal, chandigarh, chennai, chhindwara, dehradun, delhi-west, ernakulam,
  haridwar, howrah, hyderabad, jorhat, kanchipuram, kozhikode, krishna, lucknow, mathura,
  mumbai, north-24-parganas, panchkula, patna, pune, raipur, ranchi, rohtak, sambalpur,
  sas-nagar, south-24-parganas, south-goa, srinagar, thane, thanjavur, thiruvananthapuram,
  udaipur, varanasi, vellore

Top 20 places by tracks:

| # | id | name | state | tier | tracks | points kept | raw points | cells | day cells | night cells | dates |
|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|
| 1 | gandhinagar | Gandhinagar | Gujarat | modelled | 483 | 345722 | 479741 | 801 | 770 | 160 | 2019-05-11 – 2025-04-26 |
| 2 | bengaluru | Bengaluru | Karnataka | modelled | 313 | 46291 | 59401 | 420 | 392 | 35 | 2017-10-17 – 2025-07-13 |
| 3 | dhubri | Dhubri | Assam | sparse | 268 | 38580 | 42714 | 11 | 8 | 10 | 2019-02-23 – 2021-12-12 |
| 4 | ranchi | Ranchi | Jharkhand | measured | 262 | 23952 | 26368 | 154 | 154 | 6 | 2018-04-22 – 2025-04-13 |
| 5 | bardhaman | Bardhaman | West Bengal | modelled | 206 | 148390 | 180835 | 379 | 369 | 13 | 2017-11-01 – 2025-01-10 |
| 6 | varanasi | Varanasi | Uttar Pradesh | measured | 179 | 65763 | 68509 | 81 | 80 | 8 | 2019-03-16 – 2025-04-12 |
| 7 | thrissur | Thrissur | Kerala | modelled | 162 | 32364 | 45448 | 343 | 329 | 33 | 2021-02-26 – 2025-07-13 |
| 8 | hyderabad | Hyderabad | Telangana | measured | 151 | 25670 | 38762 | 243 | 225 | 22 | 2017-10-19 – 2025-06-29 |
| 9 | thiruvananthapuram | Thiruvananthapuram | Kerala | measured | 119 | 22441 | 27898 | 215 | 211 | 7 | 2017-11-27 – 2024-04-09 |
| 10 | ahmedabad | Ahmedabad | Gujarat | modelled | 116 | 105531 | 160627 | 705 | 654 | 62 | 2018-02-17 – 2024-12-19 |
| 11 | kanniyakumari | Kanniyakumari | Tamil Nadu | sparse | 100 | 2689 | 4215 | 5 | 5 | 1 | 2018-04-02 – 2022-03-10 |
| 12 | pune | Pune | Maharashtra | measured | 90 | 23233 | 53773 | 229 | 221 | 9 | 2017-08-16 – 2025-05-20 |
| 13 | north-24-parganas | North 24 Parganas | West Bengal | measured | 88 | 17647 | 20043 | 55 | 20 | 39 | 2018-01-26 – 2024-05-15 |
| 14 | south-24-parganas | South 24 Parganas | West Bengal | measured | 79 | 6902 | 8729 | 40 | 15 | 30 | 2019-01-02 – 2024-10-31 |
| 15 | south-goa | South Goa | Goa | measured | 77 | 5863 | 7657 | 31 | 31 | 2 | 2020-08-05 – 2024-01-25 |
| 16 | mumbai | Mumbai | Maharashtra | measured | 73 | 4240 | 9944 | 48 | 38 | 14 | 2017-08-31 – 2025-03-31 |
| 17 | delhi-west | Delhi (West) | Delhi | measured | 70 | 25731 | 33202 | 193 | 158 | 37 | 2017-10-02 – 2025-04-17 |
| 18 | raipur | Raipur | Chhattisgarh | measured | 70 | 40500 | 45010 | 134 | 131 | 3 | 2018-02-20 – 2025-03-11 |
| 19 | madurai | Madurai | Tamil Nadu | sparse | 67 | 43692 | 103321 | 7 | 7 | 0 | 2018-03-15 – 2023-09-21 |
| 20 | lucknow | Lucknow | Uttar Pradesh | measured | 66 | 7988 | 9332 | 38 | 37 | 1 | 2018-02-07 – 2023-12-06 |

The export has a single Delhi file, `NCT of Delhi_West`. Its points span 77.03–77.31 E and
28.43–28.76 N (padded p1–p99 box), much more than the West district, so the place is named
"Delhi (West)" after the file but answers searches for "Delhi".

Artifact size: `data/india` is 434,489 bytes in total (283 cell files, `places.json`
114,534 bytes, `SOURCE.json` 42,047 bytes).

## Consistency with the Chennai and Bengaluru pipeline

`data/validation/results.json` reports 168 measured cells for Chennai and 392 for Bengaluru.
Those come from the committed snapshots `data/snapshots/noisecapture_{chennai,bengaluru}.csv.gz`,
which are cut by each city's bounding box from several district files (`decibreath/cities.py`).
The India places are whole districts, so the numbers differ by design. To separate a code
difference from a scope difference, the registry's aggregation was run on (a) the committed
snapshot and (b) this zip, read with the city pipeline's own files and bounding box (raw
output):

```
chennai: snapshot points=17217 tracks=46 cells=168 day=156 night=15 date_max=2025-06-11
chennai: zip bbox+files points=17217 tracks=46 cells=168 day=156 night=15 date_max=2025-06-11
bengaluru: snapshot points=44081 tracks=298 cells=392 day=364 night=35 date_max=2025-07-13
bengaluru: zip bbox+files points=44081 tracks=298 cells=392 day=364 night=35 date_max=2025-07-13
```

So the committed snapshots come from this same export, and with the same scope the registry
reproduces the validated counts exactly. The India places differ only in scope:

| | City pipeline (results.json) | India place | Why |
|---|---|---|---|
| Chennai | 168 cells, 46 tracks, 17,217 points | `chennai`: 152 cells, 25 tracks, 16,338 points | The city box also takes in kept points from the Kancheepuram file (3,309 points, 15 tracks) and the Thiruvallur file (354 points, 8 tracks). Here those districts are separate places (`kanchipuram`, `thiruvallur`). |
| Bengaluru | 392 cells, 298 tracks, 44,081 points | `bengaluru`: 420 cells, 313 tracks, 46,291 points | All 44,081 snapshot points come from the Bangalore file; no kept Bangalore Rural point falls in the city box. The place is the whole Bangalore district, which extends beyond the city box. |

The Chennai and Bengaluru database pipeline and its validated numbers are unchanged.

## API

Read-only, no database, served from `data/india` (set `DECIBREATH_INDIA_DATA` to move it).
Responses carry a weak `ETag` and `Cache-Control: public, max-age=3600,
stale-while-revalidate=86400`.

| Endpoint | Returns |
|---|---|
| `GET /api/v1/places?q=&tier=&state=&limit=50&offset=0` | `{items, total}`. `q` matches name, local name, aliases and state, ignoring case and diacritics. |
| `GET /api/v1/places/{id}` | One place, or 404. |
| `GET /api/v1/places/{id}/cells` | `{place_id, columns, rows, provenance: "crowd", basis: "measured", zone: "unknown", attribution, snapshot}` |
| `GET /api/v1/places/at?lat=&lon=` | The place whose nearest measured cell (or centroid) is closest to the point, within 25 km, with `place_distance_m` (also `place.match`); `null` beyond 25 km. Up to 5 measured cells within 300 m with `distance_m`, the tier and a plain-language note. Points outside 6–38 N, 68–98 E get 422. The registry has no district boundaries, so this names where the nearest recordings are, not the district the point is in. |

With no cells nearby the note says: "No phone measurements within 300 m. Help measure here."
Every level is given as a level only: "Zone unknown, legal limit not assessed." The legal
comparison stays in the zoned Chennai and Bengaluru maps.

## Limitations

- **Crowd phones, uncalibrated.** Levels come from ordinary Android phones. Users can set a
  calibration gain, but it is optional, and phone microphones and their processing differ.
  Treat a cell as an indication, not a measurement for enforcement.
- **Along routes only.** A cell exists only where someone walked with the app. Empty space on
  the map means no data, not quiet.
- **Old snapshot.** The export was last modified on 14 Jul 2025. The newest kept point is from
  2025-07-13, and some places have nothing after 2021.
- **Daytime-heavy.** 6,743 of 7,286 cells have a day level, but only 848 have a night level.
  Night levels are missing in most places.
- **Selection bias.** Recordings are where app users chose to record, not a sample of the
  country. Gandhinagar alone holds 345,722 of the 1,533,384 kept points (22.5%). A place with
  few tracks may reflect one person or one event. See [selection-bias.md](selection-bias.md)
  for the city analysis.
- **District boundaries are the export's.** They predate several splits (for example,
  Telangana's 2016 districts are not separate). Place names were updated in
  `overrides.json`, but boundaries were not.
- **Not validated.** This layer has not been compared with official CPCB stations or any
  reference instrument.

## Refreshing

A weekly workflow, `.github/workflows/data-noise.yml`, sends a HEAD request for `India.zip` and
compares `Last-Modified` and size with `data/india/SOURCE.json`. If neither changed, the run
summary says "no change". If either changed, it downloads the export, rebuilds, runs
`--check`, and opens a pull request from `data/noise-<date>` for a human to review. It never
pushes to the default branch. The numbers in this document are not regenerated
automatically, so update them in that PR.

By hand, from `backend/`:

```sh
curl -sfSLo /path/to/India.zip https://data.noise-planet.org/dump/India.zip
python -m decibreath.india.build --zip /path/to/India.zip --out ../data/india \
  --last-modified "<Last-Modified header>" --code-sha "$(git rev-parse HEAD)"
python -m decibreath.india.build --check --zip /path/to/India.zip --out ../data/india
```

The same input and arguments give byte-identical output (tested on a synthetic export in
`backend/tests/test_india_registry.py`, and checked by rebuilding the real export twice and
diffing the results).
