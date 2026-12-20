# Public API

Base URL: `https://<host>/api/public/v1`. Interactive reference: `/api/docs`.

## Keys

Sign in, confirm your email, then **Account → API keys → New key**. The key (`mnm_…`) is
shown once; we store only its SHA-256 hash. Up to 5 active keys per account; revoke anytime.

```sh
curl -H "X-API-Key: mnm_xxxxxxxx_…" "https://<host>/api/public/v1/levels?lat=13.0418&lon=80.2337"
```

## Rate limits

60 requests per minute per key (fixed window). Every response carries
`X-RateLimit-Limit`, `X-RateLimit-Remaining` and `X-RateLimit-Reset` (seconds). Over the
limit: `429` with `Retry-After`.

## Endpoints

| Method | Path | Returns |
|---|---|---|
| GET | `/cities` | Modelled cities, bbox, current model run summary |
| GET | `/cities/{id}/summary` | Share of cells over day/night limits, official station counts |
| GET | `/cities/{id}/hotspots` | GeoJSON hotspots: rank, levels, exceedance, score |
| GET | `/levels?lat&lon` | Modelled day/night Leq, uncertainty, zone, limit, confidence |
| GET | `/stations?city=` | GeoJSON CPCB stations with readings by year/period |
| GET | `/sources` | Every dataset, standard and service we use: licence, link, coverage, update cadence and status. Air rows (`kind: "air"`) carry the live state of the air service in `live` (snapshot time, points with data; CPCB stations say `not-configured` until a data.gov.in key is set) |

Every level carries `provenance` (`official`, `crowd`, `simulated`). Crowd levels come from
uncalibrated phones: treat them as indicative (±5 dB).

## Licence of responses

Crowd-derived values are a derivative of NoiseCapture and OpenStreetMap data and are ODbL 1.0.
CPCB values are GODL-India. Attribute "Deci-Breath, NoiseCapture contributors, OpenStreetMap
contributors, CPCB".
