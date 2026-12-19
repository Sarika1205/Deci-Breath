# Data sources and verification log

Checked from a residential connection in India on **19 December 2026**. The registry the app
loads is `backend/maunam/ingest/sources.py`; snapshot checksums are in
`data/snapshots/manifest.json`.

Snapshot files are compared byte-for-byte with those checksums by `maunam validate` and by
`python scripts/render_tables.py --check` (CI). `.gitattributes` keeps git from converting
their line endings; the CPCB CSVs are written with CRLF.

## Used

### CPCB National Ambient Noise Monitoring Network (data.gov.in)
- Resources: `6f0c1237-…` (2019–20, 70 stations), `bbf2cfaf-…` (2015, 70), `f9842649-…` (2011–14, 35).
- Licence: Government Open Data License – India.
- Access: the `api.data.gov.in` API with the public sample key works, but is capped at
  **10 rows per request** and returned **HTTP 429** during the first burst, so pulls are
  paginated and throttled. Direct CSV links (`/files/ogd20/…`) returned **HTTP 403**.
- Caveats: names carry the zone as `(C)`/`(R)`/`(I)`/`(S)`, sometimes lower-case; spellings
  vary across years ("Banglore", "Dolmur"). Four 2015 stations (Hyderabad/Paradise,
  Kolkata/Tartala, Lucknow/VibhutiKhand, Mumbai/Ambassador Hotel) do not exist in 2019–20
  and stay unmatched, so `cpcb_readings.csv` has 2015 values for 66 stations (Hyderabad,
  Kolkata, Lucknow and Mumbai have 9 each). All 35 stations of the 2011–14 table match.
- No coordinates are published. Stations are geocoded with Nominatim from hand-written
  queries; Lucknow P.G.I. could not be placed.

### NoiseCapture — India export
- `https://data.noise-planet.org/dump/India.zip` (65 MB, rebuilt nightly). ODbL 1.0.
- After cleaning: **Chennai 17,217 samples / 46 tracks** (59,886 raw: 14,982 duplicates
  across overlapping district files, 14,785 poor GPS, 11,927 in-vehicle);
  **Bengaluru 44,081 / 298 tracks** (56,819 raw).
- Tiruchirappalli, the original prototype's city, has 96 points — too few to model.

### OpenStreetMap via Overpass
- `overpass-api.de` timed out on first check and later returned **502**; the
  `maps.mail.ru` mirror works but returned **504** on large boxes. Queries are split into
  5×5 tiles with retries and mirror fallback. ODbL 1.0.

### NYC 311 Service Requests (validation only)
- Socrata API `erm2-nwe9`, verified. 8,779 Manhattan noise complaints, 1–14 June 2025.
  NYC Open Data Terms of Use. Never displayed on the India map.

## Not used

| Source | Finding |
|---|---|
| KSPCB monthly station series (20 resources) | In the catalogue, but `total=0` via API and **403** on file download |
| Barcelona Xarxa Soroll 1-minute readings | Station list readable via CKAN datastore; every readings ZIP **403** |
| SONYC-UST (Zenodo) | Reachable, but audio clips and class labels only — no SPL time series |

No missing source was replaced with generated data.

## Services called at runtime

| Service | Use | Policy we follow |
|---|---|---|
| Nominatim | address search, reverse labels | ≤ 1 req/s, identified User-Agent, cached 7–30 days |
| routing.openstreetmap.de (OSRM, foot) | quiet routes | cached 6 h per origin/destination |
| OpenFreeMap | basemap tiles | attribution shown |
