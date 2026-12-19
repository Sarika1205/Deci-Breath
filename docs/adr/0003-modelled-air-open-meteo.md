# 0003. Modelled air quality from Open-Meteo/CAMS, strictly separate from measured

Date: 2026-12-20. Status: accepted.

## Context

CPCB's real-time CAAQMS stations are measurements, but they are concentrated in large cities;
most districts have none. The data.gov.in feed needs an API key and is a rolling hourly
snapshot without history. A modelled source is needed to say anything about the rest of the
country. Open-Meteo's air-quality API serves Copernicus Atmosphere Monitoring Service (CAMS)
model output on a ~0.4° grid, needs no key, is CC BY 4.0, and its free tier is for
non-commercial use under 10,000 calls per day.

## Decision

- The default air layer is **modelled**, from Open-Meteo/CAMS, fetched server-side and cached.
- CPCB CAAQMS readings are an optional **measured** layer, enabled only when a data.gov.in key
  is configured.
- The two are never merged into one value. Each response and each UI element names its kind
  (`modelled` or `measured`), its source, its time and its resolution. A modelled cell is never
  shown with a station-like marker.
- No bias-correction of the model against stations is published until it has been evaluated
  with held-out stations, in the same way as the noise model ([evaluation.md](../evaluation.md)).

## Consequences

- Coverage everywhere, at a resolution that cannot resolve a street or a single source. The UI
  must say so next to the number.
- Depends on Open-Meteo's terms: the deployment must stay non-commercial or move to a paid plan
  or self-hosted Open-Meteo. Attribution to Open-Meteo and CAMS is required.
- Calls are budgeted (caching by grid cell and hour) to stay under the free-tier limit.
- Details: [air-quality.md](../air-quality.md) (v2, in review).
