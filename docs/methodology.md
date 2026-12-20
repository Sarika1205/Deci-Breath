# Methodology

All code lives in `backend/decibreath/ml/`. Constants named here are defined there.

## 1. Inputs

- **Crowd:** NoiseCapture 1-second LAeq samples with GPS (`ingest/noisecapture.py`), plus
  Deci-Breath contributions (stored on a 100 m grid).
- **Official:** CPCB NANMN annual day/night Leq per station. Used for display and as an
  independent check, **not** fitted into the surface: station coordinates are approximate and
  the years differ from the crowd data.
- **Context:** OSM sensitive sites, roads, land use.

## 2. Cleaning

| Rule | Reason |
|---|---|
| duplicate (track, time) | district export files overlap |
| level outside 25–115 dB | sensor glitches |
| GPS accuracy > 25 m | cannot place within a 150 m cell |
| speed > 7 m/s | phone inside a vehicle measures the cabin |
| track < 10 samples | too short to trust |

## 3. Cell aggregation

Points are projected to UTM (44N Chennai, 43N Bengaluru) and binned into 150 m squares.

- **Leq** = 10·log₁₀(mean(10^(L/10))) — never an arithmetic mean of decibels.
- **Track weighting:** each track's Leq is computed first, then those are energy-averaged, so
  one 40-minute walk does not outweigh thirty separate visits.
- **Variability** = L10 − L90 within the cell (intermittent vs. steady noise).
- Separate values for day, night and eight 3-hour bands.

## 4. Legal zone per cell

1. Silence: centre within 100 m of a hospital, school, college or court (OSM).
2. Else OSM `landuse` containing the centre (industrial > commercial/retail > residential).
3. Else residential, flagged `assumed`.

## 5. Surfaces (kriging via Gaussian processes)

Gaussian-process regression is simple kriging with a fitted covariance.

- Kernel: `C · Matérn(ℓ, ν=1.5) + White`, hyper-parameters fitted by marginal likelihood
  (on a 900-cell subsample when larger).
- Per-cell noise variance α = 4 + 25 / n_tracks (dB²): one uncalibrated phone is trusted less
  than ten.
- Prior mean = precision-weighted mean of the observations.
- Evaluated on a 0.0025° lattice (about 275 m; the address report reads the nearest node).
  Nodes with posterior σ > 4.5 dB are **masked** and shown as unknown. σ here is the
  *predictive* SD returned by scikit-learn: the latent SD of the smooth surface plus the fitted
  white-noise (nugget) variance, but not the per-observation crowd noise α. The field campaign
  exports both (`latent_sd_db`, `pred_sd_db`; see `docs/field/field-campaign-protocol.md`).
- Bands with fewer than 15 measured cells are not drawn.

## 6. Hotspots

Features per cell: `[x/1 km, y/1 km, z(day), z(night), 0.5·z(variability)]`, where `z` is a
standard score. Day/night use the measured value, or the GP posterior where confident.

HDBSCAN (`min_cluster_size=6`, `min_samples=4`) finds regions of similar loudness without
being told how many there are, and leaves isolated cells as noise.

A cluster is a **hotspot** when its energetic mean exceeds the dominant zone's limit by
≥ 3 dB, by day or by night.

**Priority score** = worst exceedance × ln(1 + tracks) × mean membership probability ×
(1 + 0.25·min(sensitive sites, 8)).

## 7. Baseline

`ml/baseline.py`: flag any cell whose own measured Leq exceeds its limit by ≥ 3 dB, and join
adjacent flagged cells. No pooling, no noise rejection.

## 8. Validation (`decibreath validate`)

1. **Temporal hold-out:** tracks are split at the median first-seen date. Both methods flag
   areas from the earlier half; the later half (different phones) is the truth. Reports
   precision, recall and F1, overall and on cells never measured in training, alongside the
   base rate of exceedance and a trivial "flag every cell" reference. Because the base rate is
   around 0.9, flag-all has the highest F1; the hotspot-vs-threshold comparison is about
   extending to unmeasured streets, not about beating that reference.
2. **Stability:** 12 bootstrap resamples of whole tracks. Reports Jaccard overlap of flagged
   cells for both methods, and ARI of cluster labels.
3. **Crowd vs official:** the GP surface (crowd only) at each located CPCB station vs. its
   2020 Leq. A pair counts only where the surface is confident (posterior σ ≤ 4.5 dB). Bias,
   MAE and Spearman ρ are reported only when a city has at least 3 confident pairs. With the
   current data neither city has any (`n_confident` = 0), so no calibration figures have been
   reported; the unconfident pairs are listed in `results.json` for inspection only.
4. **Complaints:** two weeks of Manhattan NYC 311 noise complaints replayed through the
   case-matching rule (same category, ≤150 m, ≤7 days).
5. **Headline counts:** per city, cells with measurements, measured cells over the day and
   night limits (measured Leq to 0.1 dB, strictly greater than the limit), imputed night
   cells counted separately, HDBSCAN clusters vs hotspots (≥ 3 dB over), and the top-ranked
   hotspot with whether its night level is measured or imputed. All are *along measured
   routes*. CPCB stations over the limit are counted from the snapshot CSVs with both > and ≥
   (one 2020 reading, Hyderabad Jeedimetla at night, equals its 70 dB limit).

The suite uses only the committed snapshots: crowd data is restricted to the NoiseCapture
source (app contributions are excluded, unlike the live pipeline), queries and sorts have a
fixed order, and every snapshot file must match its sha256 in `data/snapshots/manifest.json`.
`results.json` records a `provenance` block (git SHA, Python and package versions, seeds,
snapshot hashes). The `results` workflow re-runs the suite on a fresh PostGIS in CI and
uploads the regenerated file.

## 8a. Selection bias (`python -m decibreath.analysis.selection_bias`)

The headline shares describe only sampled cells. `decibreath/analysis/selection_bias.py` compares
sampled cells with every 150 m cell in the city bbox, a lon/lat rectangle rather than the
municipal area (Chennai minus cells beyond all mapped land in the Bay of Bengal) on distance to the nearest major OSM road and its class, OSM land
use, legal zone and POI density, then estimates the share of cells over the limit three ways:
naive (the headline), post-stratified (road-distance band × land use; strata with fewer than
5 sampled cells are reported as unestimable, never extrapolated into, with bounds over them
and a variant that collapses thin strata into adjacent bands), and inverse-propensity weighted
(logistic regression fitted by Newton–Raphson in numpy, weights capped at the 99th percentile,
untrimmed also reported). 95% CIs come from a 1,000-replicate track-cluster bootstrap that
rebuilds the sampled cells and their levels from resampled tracks, holding the full-data
estimable strata fixed and counting failed replicates. Calibration sensitivity (every level
shifted down by 3, 5 and 10 dB) is reported alongside. It runs from the snapshot files alone,
first re-deriving the `results.json` headline counts and failing if they differ. Bengaluru
lacks OSM roads and land use, so it is reweighted on POI density and the silence zone only.
Assumptions (missing at random given the covariates), limitations and results:
[selection-bias.md](selection-bias.md).

## 8b. Model evaluation (`python -m decibreath.analysis.evaluation`)

A separate, database-free evaluation (milestone M3) scores models on cells they did not see,
and writes `data/validation/evaluation.json`:

- **Tasks:** predict a held-out cell's measured day level (night too, tiny n), and whether it
  exceeds its zone limit by ≥ 3 dB (or ≥ 0 dB).
- **Models:** global mean, IDW, a kernel smoother, ordinary kriging, land-use regression (with
  and without kriged residuals), the deployed GP, two GP variants that each drop one of its two
  noise terms (per-cell α, WhiteKernel), flag-all, thresholded regressions, a kernel smoother of
  exceedances, and the deployed HDBSCAN hotspots.
- **Schemes:** 10-fold spatial-block CV over 1 km blocks (primary), with 0.5 km and 2 km
  blocks as sensitivity checks; 10-fold leave-track-out; the temporal split above.
- **Uncertainty:** paired percentile bootstrap over blocks or tracks. Interval calibration is
  measured by coverage, PIT and CRPS.
- **Decisions:** the rules are pre-declared. The level rule selects the simplest model not
  shown worse than the lowest-RMSE model (not an equivalence test, so the lowest-RMSE model is
  always reported beside it), and every model is compared with the global mean explicitly. The
  exceedance rule works the same way on MCC, and only with at least 10 held-out negatives in 5
  bootstrap groups. HDBSCAN is compared with flag-all and with thresholded level surfaces fixed
  in advance (deployed GP; the level rule's selection).

The evaluation first checks that its cells reproduce the `headline` counts of `results.json`.
Results, rules and limitations are in [evaluation.md](evaluation.md); the `Evaluation`
workflow regenerates them in CI.

## 9. Confidence labels (address report)

| Label | Rule |
|---|---|
| high | σ ≤ 2.5 dB and ≥ 5 tracks within 300 m |
| medium | σ ≤ 3.5 dB and ≥ 2 tracks |
| low | σ ≤ 4.5 dB |
| insufficient | masked |

## 10. Phone recording

Browser Web Audio: FFT magnitude → A-weighting (IEC 61672-1, the same curve as
`acoustics.a_weighting_db`) → 1 s LAeq, with Lmax and a clipping flag. The user can enter a
calibration offset (meter − phone) measured against a reference meter. The app adds it to every
frame, so the submitted `laeq_db` is already corrected; `calibration_offset_db` is stored only as
a record of the offset applied, and the pipeline and validation never add it again. Server-side
confidence is capped at 0.6.
