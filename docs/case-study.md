# Case study: what the data says about Chennai and Bengaluru

All numbers come from `data/validation/results.json` and the current pipeline run (generated 19 Dec 2026), built from the snapshots in `data/snapshots`. Re-run with `make validate`.

## The official picture (CPCB, 2020, night)

CPCB's National Ambient Noise Monitoring Network publishes annual day/night Leq for 70 stations in seven cities.

| City | Stations over the legal **night** limit in 2020 |
|---|---|
| Chennai | **10 of 10** |
| Delhi | 10 of 10 |
| Hyderabad | 9 of 10 |
| Bengaluru, Kolkata, Lucknow, Mumbai | 8 of 10 each |

Every Chennai station broke its night limit in 2020. Two silence-zone examples: Anna Nagar (S) recorded 72.8 dB against a 40 dB limit, and the Egmore eye hospital (S) recorded 69.7 dB.

## The crowd picture (NoiseCapture phones)

| | Chennai | Bengaluru |
|---|---|---|
| Samples kept after cleaning | 17,217 (of 59,886) | 44,081 (of 56,819) |
| Independent phone tracks | 46 | 298 |
| 150 m cells with measurements | 168 | 392 |
| Cells over the **day** limit | **153 of 156 (98%)** | 344 of 364 (95%) |
| Cells over the **night** limit | 13 of 15 (87%) | 31 of 35 (89%) |
| Hotspots (HDBSCAN clusters ≥ 3 dB over) | 7 | 17 |

Night data is thin: only 15 Chennai cells have a measured night level. Where a cell has only one period, the pipeline fills the other from the city's median day–night offset and marks it as imputed. Hotspot night levels therefore lean on that imputation and should be read as indicative.

Top-ranked Chennai hotspot: **Taramani Link Road, Udhayam Nagar**. It averages 75.9 dB at night, which is 30.9 dB over a 45 dB residential limit, and 99 schools, colleges or hospitals fall within its footprint.

## Does clustering add anything over a plain threshold?

**Temporal holdout.** The earliest half of the phone tracks predict the cells measured by the later, different phones. The truth for a test cell is that it exceeds its limit by at least 3 dB.

| | Chennai F1 | Bengaluru F1 |
|---|---|---|
| Threshold baseline | 0.154 | 0.155 |
| **HDBSCAN hotspots** | **0.255** | **0.319** |
| Threshold, on cells not measured in training | 0.000 | 0.000 |
| **Hotspots, on cells not measured in training** | **0.128** | **0.224** |

Base rates are 94% (Chennai) and 90% (Bengaluru), so precision is 1.0 for both methods and carries no information. The difference is recall on new ground. A threshold can only flag cells it has already seen. A hotspot covers the street between measured cells, and later phones confirm it is loud.

**Stability** under 12 bootstrap resamples of whole phone tracks:

| | Chennai | Bengaluru |
|---|---|---|
| Jaccard of flagged cells, threshold | 0.997 | 0.992 |
| Jaccard of flagged cells, clustering | 0.916 | 0.851 |
| ARI of cluster labels | 0.875 | 0.683 |

The threshold is more stable, but trivially so: it flags nearly every measured cell. The clustering is stable enough to rank (ARI 0.68–0.88), and Bengaluru's 17 small clusters are the softest. Silhouette is 0.55 (Chennai) and 0.575 (Bengaluru).

## Complaint de-duplication (NYC 311, real data)

Over 1–14 June 2025, Manhattan received 8,779 noise complaints. Maunam's case rule (same category, within 150 m, within 7 days) groups them into **1,966 cases**, 4.5 complaints per case. Grouping by exact address gives 4,334. Multi-complaint cases have a median spread of 96 m. Only 19.5% of them sit at a single address, which is the point: neighbours on the same block report the same source from different doors.

## What we could not show

- **Crowd vs official calibration.** At every CPCB station location, the posterior standard deviation of the crowd surface exceeds the 4.5 dB mask, so there are 0 confident pairs and no bias estimate. Unconfident pairs differ widely; for example, at Bengaluru Parisara Bhavan the night reading was 58.7 dB official vs 76.1 dB crowd. The station coordinates are geocoded approximations, and the readings are from 2020 against crowd data from 2017–2025.
- **Barcelona sensor validation.** The readings returned HTTP 403, so they were not used (see `docs/data-sources.md`).
- **Bengaluru land use and roads.** The Overpass mirrors timed out repeatedly, so these layers are missing. Bengaluru cells are zoned from schools, hospitals and courts (silence zones) and otherwise assumed residential. Run `maunam fetch --only osm` and then `make pipeline` to complete them.
- **Phone microphones are uncalibrated.** Treat every crowd level as ±5 dB at best. Maunam uses them to point a calibrated survey at the right street, not to replace one.
