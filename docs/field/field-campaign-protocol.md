# Ground-truth field campaign (M5b)

**Goal:** measure LAeq with a calibrated sound level meter (SLM) at sites chosen by design, and
compare with what Maunam's model says for the same places and periods. This is the first
independent check of the map: the existing validation (`data/validation/results.json`) only
compares crowd data with itself and with a handful of CPCB stations, where none of the 20
station-period pairs per city had a confident model value.

**What you produce:** `field_sites.csv` and `field_visits.csv` → with the frozen
`predictions.csv` and `site_plan.csv` → `python -m maunam.field.campaign evaluate` →
`field_results.json`.

---

## 1. Sites

### 1.1 The plan is generated, not hand-picked

```
cd backend
python -m maunam.field.campaign plan --data-dir ../data --city chennai --n 36 --seed 1 \
    --out ../data/field/site_plan.csv
```

The committed `data/field/site_plan.csv` is this command's output (seed 1). A test
(`test_committed_chennai_plan_matches_code`) re-runs it to prove the file matches the code.
**Do not edit the plan by hand.** If a site is impossible, use its reserve (§1.4).

How it is built, from snapshot data only (no database, no model run):

1. **Candidate cells:** every 150 m cell of the Maunam grid inside the city bbox that lies within
   1 km of a mapped major road (OSM motorway…tertiary). This drops the sea and large empty tracts.
2. **Attributes per cell:**
   - **data status** — `measured` (NoiseCapture data in the cell), `near_measured` (no data,
     but within 450 m of a measured cell: where the Gaussian-process surface is most likely to
     give a confident value), `no_data` (further away: where the model extrapolates or abstains);
   - **zone class** — the same rule as the pipeline (`maunam.ml.zoning`): silence within 100 m
     of a school/college/hospital/court, else OSM land use, else assumed residential;
   - **distance to a major road** — bands 0–50 m, 50–200 m, > 200 m;
   - **measured-level band** for measured cells (< 55, 55–65, 65–75, ≥ 75 dB(A) day).
3. **CPCB co-location sites (5):** stations from `data/snapshots/cpcb_stations.csv`, one per zone
   class first, then repeats. **Their coordinates are geocoded from locality names, not
   surveyed.** On site, find the actual monitor and record its true position.
4. **Stratified sites (31):** strata = data status × zone (12 strata). Every stratum gets an
   equal share (2–3 sites) — rare strata (industrial, silence, measured) are deliberately
   oversampled. Within a stratum the selector cycles through road-distance (and level) bands so
   each stratum covers near-road and away-from-road cells. Sites are at least 1 km apart.
5. **Reserves:** each stratified site has a reserve `…R` from the same stratum (same road and
   level band where possible), ≥ 300 m from every other site.
6. `design_weight` = cells in stratum ÷ sites in stratum. Use it if you want a city-wide
   average; per-stratum results need no weights.

**Why not use model-predicted level bands?** The predicted surfaces live in the database and the
Gaussian process needs scikit-learn; the plan is meant to be reproducible from the committed
snapshots alone. Data status stands in for "how much the model knows here", and the measured
level band covers loudness where it is known. The model's actual predictions are attached in
step 2 below, before any measurement.

### 1.2 Chennai plan (seed 1) — stratum counts

| stratum | sites |
|---|---|
| CPCB co-location | 5 (Eye Hospital — silence, Sowcarpet — residential, Perambur — commercial, Guindy — industrial, Anna Nagar — silence) |
| measured × commercial / industrial / residential / silence | 2 / 2 / 3 / 2 |
| near_measured × commercial / industrial / residential / silence | 2 / 2 / 3 / 3 |
| no_data × commercial / industrial / residential / silence | 3 / 3 / 3 / 3 |
| **total** | **36** (+ 29 reserves) |

Road bands across the 36: 0–50 m: 12, 50–200 m: 15, > 200 m: 9.

Candidate pool: 33 777 cells; only 168 have NoiseCapture data (46 tracks in the Chennai
snapshot), which is why "measured" strata are small (e.g. 2 measured industrial cells exist).
Bengaluru has ~6× more tracks but no OSM road/land-use snapshot in `data/snapshots/`, so a
Bengaluru plan would have no road bands and all zones "assumed residential" except silence —
Chennai is the better-supported choice today.

### 1.3 Freeze the model's predictions *before* measuring

```
python -m maunam.field.campaign predict --sites ../data/field/site_plan.csv \
    --base-url https://maunam.onrender.com --out ../data/field/predictions.csv
```

This calls the app's public `GET /api/v1/report?lat=&lon=` for every site and stores day/night
level, its uncertainty, a 90% interval (level ± 1.645 × uncertainty, assuming a Gaussian
posterior), the zone limit and the confidence label. **Commit `predictions.csv` (the command
prints its SHA-256) before the first field visit.** That makes the comparison a genuine
out-of-sample test: nobody can tune the model to the field data afterwards without it showing.

Important: the app **does not report a level where its uncertainty is above 4.5 dB** (the map
masks it). A test call on two CPCB sites returned no level ("insufficient", uncertainty 11.2 dB
day) — so expect many sites, especially `no_data` ones, to have no prediction. The evaluation
reports this as `share_masked`: how often the product abstains, and what the measured levels
were where it did. If the lead wants the *unmasked* GP mean scored as well, the pipeline needs a
small export of raw posterior mean and SD per site (M6 decision; not done here).

### 1.4 If a site is impossible

Private land with no access, unsafe, permanently obstructed, or it is in water: go to the
reserve (`CHE-07` → `CHE-07R`). Record in `field_sites.csv` under the reserve's `site_id` and say
why in `notes`. If the reserve also fails, stand at the nearest public, safe point **in the same
150 m cell** and note the distance. Never substitute a site because it is convenient or because it
"looks noisy" — that biases the result.

## 2. Visits

| | requirement |
|---|---|
| Periods | day = 06:00–22:00, night = 22:00–06:00 (Noise Pollution (Regulation and Control) Rules, 2000; `maunam/legal.py`). A visit must lie entirely within one period — the script rejects visits that straddle 06:00 or 22:00. |
| Number | at least **1 day + 1 night visit per site**; aim for **2 + 2** on different days. Repeats give the visit-to-visit spread, which is the floor on any agreement. |
| Day timing | spread visits: one between 08:00–12:00, one between 16:00–21:00; mix weekdays/weekends across sites and record which. |
| Night timing | one visit 22:00–24:00; the second, where safe, 04:30–05:45. Visits only in the early night over-state the 8 h night Leq (01:00–05:00 is usually quietest). Report the clock times. |
| Duration | **≥ 15 min LAeq** per visit (shorter visits are excluded). Note LAeq at 10 min too: if the 15-min value differs from the 10-min value by more than 1 dB, continue to 30 min. |
| Weather | no rain, wind ≤ 5 m/s (excluded otherwise), windscreen always on. |

Why 15 minutes: a 15-min LAeq averages over many traffic-signal cycles and vehicle pass-bys,
so it is much more stable than the 30 s phone recordings the map is built from, while still
allowing several sites per evening. It is a sample, not the period level (see §4). The 10-vs-15
minute check tells you when a site is too unsteady for 15 minutes.

## 3. At each site

**Set-up**
- SLM on a tripod, microphone **1.2–1.5 m** above ground, **≥ 1 m from walls, fences, parked
  vehicles** and other reflecting surfaces (note the actual distance as `reflect_m`), windscreen on.
- Stand on the public footpath or open public ground; not on the carriageway or a median.
- A-weighting, LAeq integrating mode, Fast time weighting for LAFmax; if available also log LA10
  and LA90.
- Calibration check with the calibrator **before and after every visit** (or at least at the
  start and end of each evening, recording both against every visit in that block). Drift
  > 0.5 dB excludes the visit (verify the tolerance against the guidance you cite).

**During**
- Stay beside the meter, quiet; do not talk near it. Do not stop the meter for loud events —
  horns, buses and processions are part of the environment. Note them.
- Note **dominant sources** using the vocabulary on the sheet (traffic; horns; construction;
  people; music; aircraft; rail; religious; industry; generator; animals; other).
- If something abnormal and non-representative happens (meter knocked, someone shouts into it),
  mark the visit `valid = no` and restart.

**Record** (`field_sites.csv` once per site, `field_visits.csv` per visit): GPS position of the
meter and the accuracy your GPS app shows (aim ≤ 10 m; wait for it to settle), a short location
description, observed zone, permission status, and up to four photos of the set-up and the
surroundings — **no identifiable faces or number plates** (shoot away from people, or blur
before committing).

**Permissions and sensitive sites**
- Near hospitals, schools, courts and places of worship (silence zones): measure from the public
  footpath outside; do not enter premises without permission; if you need to be on the
  premises, ask the person in charge and record `permission = obtained`. If asked to leave,
  leave and use the reserve.
- CPCB stations: measure from public ground next to the station; do not touch the official
  equipment.
- Carry a short printed note explaining the study and who to contact. Do not present yourself as
  an official or claim any enforcement role.

**Night safety**
- Always in **pairs**, at **lit public places**; share live location with a third person; carry a
  torch and phone power bank; reflective vests. Skip a night visit if it feels unsafe and record
  that — a missing night visit is better than a risky one.

## 4. How results will be compared

For each site and period, the measured value is the **duration-weighted energetic mean** of its
valid visits (`10·log10(Σ tᵢ·10^(Lᵢ/10) / Σ tᵢ)`), never an arithmetic mean of decibels. Then:

| metric | definition |
|---|---|
| error | model prediction − measured (positive = model too loud) |
| bias | mean error |
| MAE, RMSE | mean absolute error, root-mean-square error |
| 95% CIs | percentile bootstrap over sites (2000 resamples, fixed seed); given when ≥ 5 sites |
| coverage of the 90% interval | share of sites whose measured value falls in the model's 90% interval, with a Wilson 95% CI. Well calibrated ≈ 0.90. |
| share masked | sites where the app gave no level (abstained) |
| exceedance agreement | counts of model-says-exceeds × measured-exceeds the zone limit — indicative only |
| repeat-visit SD | pooled SD between visits at the same site and period |

All of this is reported **separately for day and night**, overall and **per stratum** (and the
CPCB stratum on its own).

**Short samples vs legal periods.** The Rules' limits apply to the Leq over the period (16 h day,
8 h night). A 15–30 min sample is not that. The model, too, estimates a typical period level from
short crowd recordings. So:
- a single visit can differ from the period Leq by several dB for reasons that are nobody's
  error; the repeat-visit SD shows how much;
- the model's uncertainty describes the *mean* surface, not a 15-min sample, so coverage below
  90% is expected when visit-to-visit spread is large; read coverage together with the
  repeat-visit SD;
- field results must **not** be presented as legal compliance findings for any site. They are
  a validation of the map.

**Reporting.** Publish bias/MAE/RMSE with CIs per period, coverage, share masked, per-stratum
tables, excluded-visit counts by reason, and the input SHA-256s from `field_results.json`.
Report failures and abstentions as prominently as successes.

## 5. Effort

36 sites × (2 day + 2 night) = 144 visits. With ~15–20 min measuring, ~10 min set-up and
checks and travel between sites, plan on about **1 hour per visit** for a pair of people:
roughly **140 person-pair hours**, e.g. 4–6 weeks of evenings and weekends. The minimum
useful campaign is 30 sites × 1 day + 1 night = 60 visits (~60 h); the tables will then have no
repeat-visit SD, which weakens the interpretation.
