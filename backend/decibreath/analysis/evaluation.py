"""Model evaluation (milestone M3): stronger baselines, spatial-block CV, calibration, verdict.

    python -m decibreath.analysis.evaluation --data-dir data --out data/validation/evaluation.json

Reads only the committed snapshots (no database; see `eval_data` for how each database step is
mirrored), and first checks that its per-cell measured levels reproduce the `headline` counts
in data/validation/results.json.

Two prediction tasks per city, on 150 m cells with a measured level:

A. Level regression — predict a held-out cell's measured day LAeq (night too, where measured;
   tiny n, flagged). Models: global mean, IDW, Nadaraya–Watson kernel smoother, ordinary
   kriging (fitted exponential variogram), land-use regression (ridge), LUR + kriged residuals,
   the production GP (`ml.interpolate.fit`, unchanged) and two GP variants that remove one of
   its two noise terms (per-cell α, fitted WhiteKernel).
B. Exceedance — does the held-out cell's measured day level exceed its zone limit by ≥ margin
   (+3 dB primary, +0 dB secondary)? Models: flag every cell, each regression model
   thresholded, a kernel smoother of training exceedances, HDBSCAN hotspot membership (the
   production method: `ml.pipeline.fit_surfaces/resolve_levels/detect`, `ml.hotspots`), and on
   track-based splits the plain own-cell threshold.

Validation schemes: spatial-block k-fold (1 km primary; 0.5 km and 2 km sensitivity), grouped
k-fold over phone tracks, and the existing temporal split. CIs: percentile bootstrap over
blocks (spatial) or each test cell's dominant track (track-based), same replicates for every
model so differences are paired.

Pre-declared decision rules (RULES below) select a model per task and city — the simplest
model not shown worse than the top-scoring one, reported next to that top-scoring model — and
fix the comparators HDBSCAN is tested against; the verdict block applies them mechanically.
"""

import argparse
import json
import logging
import os
import platform
import sys
import time
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from importlib import metadata
from multiprocessing import get_context
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from shapely import contains_xy
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from decibreath.analysis import eval_core as ec
from decibreath.analysis import eval_data as ed
from decibreath.cities import CITIES

log = logging.getLogger("decibreath.evaluation")
FloatArray = NDArray[np.float64]

SEED = 42
PRIMARY_BLOCK_M = 1000.0
SENSITIVITY_BLOCKS_M = (500.0, 2000.0)
INNER_BLOCK_M = 1000.0  # inner-CV groups for track-based schemes
N_FOLDS = 10
INNER_FOLDS = 5
N_BOOT = 1000
MARGINS_DB = (3.0, 0.0)
PRIMARY_MARGIN_DB = 3.0
IDW_K = 8
IDW_POWER = 2.0
NW_BANDWIDTHS_KM = (0.1, 0.15, 0.25, 0.4, 0.6, 1.0, 1.5, 2.5, 4.0)
RIDGE_LAMBDAS = (0.3, 1.0, 3.0, 10.0, 30.0, 100.0)
SPARSE_FRACTIONS = (0.25, 0.5, 0.75)
SPARSE_REPEATS = 3
MIN_TRAIN_CELLS = 8
MIN_TRAIN_GP = 5  # interpolate.fit refuses fewer
WORST_N = 10
GP_SEED = 0  # = interpolate.fit default
# Exceedance claims need negatives (cells under limit + margin) spread over enough bootstrap
# groups; below this the classification verdict is "insufficient negatives".
MIN_NEGATIVES = 10
MIN_NEGATIVE_GROUPS = 5
INSUFFICIENT_NEGATIVES = "insufficient negatives"
# Interval families that describe a new noisy measurement (the held-out cell's measured value);
# [latent] (the noise-free field) and gp_current[deployed] (σ without α) are not compared on CRPS.
OBS_LEVEL_FAMILIES = frozenset({"obs", "plus_alpha"})
OBS_LEVEL_EXTRA = frozenset({"gp_no_alpha[deployed]"})  # its WhiteKernel is its only noise term
PACKAGES = ("numpy", "scipy", "scikit-learn", "pandas", "shapely", "pyproj", "decibreath")

REGRESSION_MODELS = (
    "global_mean",
    "idw",
    "nw",
    "kriging",
    "lur",
    "lur_kriging",
    "gp_no_white",
    "gp_no_alpha",
    "gp_current",
)
GP_MODELS = frozenset({"gp_current", "gp_no_alpha", "gp_no_white"})
# Simpler first. Used only to break statistical ties (see RULES).
REG_COMPLEXITY = {
    "global_mean": 0,
    "idw": 1,
    "nw": 2,
    "kriging": 3,
    "lur": 4,
    "lur_kriging": 5,
    "gp_no_white": 6,
    "gp_no_alpha": 6,
    "gp_current": 7,
}
CLS_COMPLEXITY_EXTRA = {"flag_all": 0, "threshold_own_cell": 1, "kde_exceed": 4, "hdbscan": 10}

MODEL_NOTES = {
    "global_mean": "mean of training cells; predictive sd = training sd·√(1+1/n)",
    "idw": f"inverse distance weighting, power {IDW_POWER:g}, k = {IDW_K} nearest training "
    "cells, no radius cap (every held-out cell gets a prediction; a cap would drop the hardest "
    "cells), distances floored at 1 m",
    "nw": "Nadaraya–Watson Gaussian kernel smoother; bandwidth chosen per fold by grouped "
    f"{INNER_FOLDS}-fold inner CV on training cells from {list(NW_BANDWIDTHS_KM)} km",
    "kriging": "ordinary kriging; exponential variogram (nugget, partial sill, range) fitted "
    "per fold by weighted least squares to the empirical semivariogram of training cells; "
    "nugget treated as measurement error",
    "lur": "land-use regression: ridge on standardised covariates (distance to and class of "
    "nearest major road, major-road length within 100/300 m, OSM land-use class, silence-zone "
    "flag, POI counts within 100/300 m); λ by inner CV from "
    f"{list(RIDGE_LAMBDAS)}. Roads and land use exist only in the Chennai snapshot. Predictive "
    "σ² = s²·(1 + 1/n + zᵀA⁻¹ZᵀZA⁻¹z), A = ZᵀZ + λI (exact ridge coefficient variance; the "
    "shrinkage bias is not included)",
    "lur_kriging": "LUR plus ordinary kriging of its training residuals (regression kriging); "
    "its σ is the residual-kriging σ only and ignores the LUR coefficient uncertainty",
    "gp_current": "production GP: ml.interpolate.fit unchanged (C·Matérn ν=1.5 + WhiteKernel, "
    "per-cell α = 4 + 25/n_tracks, 2 optimiser restarts, seed 0)",
    "gp_no_alpha": "same kernel incl. WhiteKernel, α = 1e-10 (sklearn default): one fitted "
    "homogeneous noise term",
    "gp_no_white": "C·Matérn without WhiteKernel, per-cell α kept: only the heteroscedastic "
    "noise term",
    "flag_all": "flag every held-out cell",
    "thr_<model>": "regression model's prediction ≥ limit + margin; score = prediction − limit",
    "kde_exceed": "Nadaraya–Watson smoother of training cells' exceedance indicators (bandwidth "
    "by inner CV, squared error); flag when ≥ 0.5",
    "hdbscan": "production hotspot method fitted on training cells; flag held-out cells whose "
    "centre lies inside a hotspot footprint (no score, so no AUPRC)",
    "threshold_own_cell": "own-cell threshold (day only; track-based splits only): flag the "
    "held-out cell if its own training-period day level exceeds the day limit + margin. Unlike "
    "the legacy ml.baseline.flag_cells (day OR night over its limit), night is not used, "
    "because the exceedance truth here is the day level",
    "inner_cv": f"NW bandwidth, ridge λ and the exceedance smoother's bandwidth are chosen by "
    f"{INNER_FOLDS}-fold inner CV over {INNER_BLOCK_M / 1000:g} km spatial blocks of the training "
    "cells — also in the track-based schemes, where the outer split is by track. Tuning for "
    "spatial extrapolation there is a small handicap to NW, LUR and the exceedance smoother "
    "relative to a track-grouped inner CV (not done)",
    "fallback": "a GP variant that fails to fit in a fold is scored as the global mean in that "
    "fold; counts per model are in each scheme's fallback_folds",
}

RULES = {
    "primary_scheme": "spatial_block_1000m (k-fold over 1 km blocks); others are sensitivity",
    "regression_selection": (
        "Day level, primary scheme. Let m* be the model with the lowest RMSE. A model is 'not "
        "shown worse' than m* if the 95% paired-bootstrap CI of RMSE(model) − RMSE(m*) includes "
        "0. Selected = the simplest model not shown worse than the lowest-RMSE model "
        "(complexity order: global_mean < idw < nw < kriging < lur < lur_kriging < GP variants < "
        "gp_current); ties by RMSE. 'Not shown worse' has no equivalence margin and little power "
        "with few blocks, so it favours simple models: m* and its CI are always reported next "
        "to the selected model, and the selection is not called 'best'."
    ),
    "versus_global_mean": (
        "Every model's RMSE is compared with global_mean's (paired 95% CI of the difference). "
        "'No spatial model is distinguishable from the training mean' is stated only when no "
        "model is better than global_mean by the 'beats' rule."
    ),
    "classification_selection": (
        "Day exceedance at +3 dB, primary scheme. Primary metric MCC (robust to the ~0.9 "
        "base rate; flag-all scores 0). Same rule as regression on the paired MCC "
        "difference: the simplest model not shown worse than the highest-MCC model; complexity "
        "order flag_all < own-cell threshold < thresholded regression (by regression "
        "complexity) < kde_exceed < hdbscan."
    ),
    "minimum_negatives": (
        f"Exceedance claims need ≥ {MIN_NEGATIVES} held-out cells below limit + margin in ≥ "
        f"{MIN_NEGATIVE_GROUPS} bootstrap groups (blocks or tracks). Below that the selection is "
        f"'{INSUFFICIENT_NEGATIVES}' and no HDBSCAN comparison is claimed."
    ),
    "hdbscan_comparators": (
        "HDBSCAN is compared with flag_all, with thr_gp_current (the deployed level surface "
        "thresholded) and with the thresholded regression-selected model (chosen by the RMSE "
        "rule, not by MCC). The thresholded regression with the highest MCC on the same "
        "held-out cells is reported only as 'post hoc, descriptive' (winner's curse)."
    ),
    "revision": (
        "Selection wording, the vs-global-mean comparison, the HDBSCAN comparators, the "
        "minimum-negatives rule and the observation-level CRPS restriction were revised after "
        "an independent review, before any evaluation.json had been generated."
    ),
    "beats": (
        "Model A beats model B on a metric if the 95% paired-bootstrap CI of A − B lies "
        "entirely above 0 (below 0 for RMSE); 'worse' if entirely on the other side; "
        "otherwise 'not distinguishable'."
    ),
    "calibration": (
        "A predictive interval family is called calibrated at 90% if the 95% CI of its "
        "empirical 90% coverage contains 0.90. The truth is a new noisy measurement, so the "
        "calibration statement uses gp_current[plus_alpha] (the GP's own predictive for a "
        "measured cell); lowest CRPS is taken over observation-level families only ([obs], "
        "[plus_alpha], gp_no_alpha[deployed]), never [latent]."
    ),
}


@dataclass(frozen=True)
class Config:
    n_boot: int = N_BOOT
    n_folds: int = N_FOLDS
    seed: int = SEED
    primary_block_m: float = PRIMARY_BLOCK_M
    sensitivity_blocks_m: tuple[float, ...] = SENSITIVITY_BLOCKS_M
    sparse_fractions: tuple[float, ...] = SPARSE_FRACTIONS
    sparse_repeats: int = SPARSE_REPEATS
    legacy_check: bool = True


# --- cell sets --------------------------------------------------------------------------------


@dataclass
class CellSet:
    key: NDArray[np.str_]
    x_m: FloatArray
    y_m: FloatArray
    y: FloatArray
    n_tracks: FloatArray
    limit: FloatArray
    zone: NDArray[np.str_]
    cov: FloatArray

    @property
    def xy_km(self) -> FloatArray:
        return np.column_stack([self.x_m, self.y_m]) / 1000.0

    def __len__(self) -> int:
        return len(self.y)


def cellset(cells: pd.DataFrame, period: str, cov_table: pd.DataFrame) -> CellSet:
    sub = cells[cells[f"laeq_{period}"].notna()] if len(cells) else cells
    if not len(sub):
        e = np.zeros(0)
        return CellSet(
            np.zeros(0, str), e, e, e, e, e, np.zeros(0, str), np.zeros((0, cov_table.shape[1]))
        )
    return CellSet(
        key=sub["cell_key"].to_numpy(dtype=str),
        x_m=sub["x"].to_numpy(dtype=float),
        y_m=sub["y"].to_numpy(dtype=float),
        y=sub[f"laeq_{period}"].to_numpy(dtype=float),
        n_tracks=sub[f"tracks_{period}"].to_numpy(dtype=float),
        limit=ed.limit_for(sub["zone"], period),
        zone=sub["zone"].to_numpy(dtype=str),
        cov=cov_table.loc[sub["cell_key"]].to_numpy(dtype=float),
    )


def covariate_table(cells: pd.DataFrame, ctx: ed.CityContext) -> pd.DataFrame:
    cov = ed.covariates(cells["x"].to_numpy(), cells["y"].to_numpy(), ctx)
    cov["silence_zone"] = (cells["zone"].to_numpy() == "silence").astype(float)
    cov.index = pd.Index(cells["cell_key"].to_numpy(dtype=str))
    return cov


# --- regression models ------------------------------------------------------------------------


@dataclass
class RegPred:
    mean: FloatArray
    sd: dict[str, FloatArray] = field(default_factory=dict)
    info: dict[str, Any] = field(default_factory=dict)


def _alpha(n_tracks: FloatArray) -> FloatArray:
    from decibreath.ml import interpolate

    return np.asarray(
        interpolate.CROWD_BASE_VAR + interpolate.CROWD_TRACK_VAR / np.maximum(n_tracks, 1),
        dtype=float,
    )


def _white_level(kernel: Any) -> float:
    return float(kernel.get_params().get("k2__noise_level", 0.0))


def _global_mean(train: CellSet, n_test: int) -> RegPred:
    m = float(train.y.mean())
    sd = float(train.y.std(ddof=1)) if len(train) > 1 else 0.0
    return RegPred(np.full(n_test, m), {"obs": np.full(n_test, sd * np.sqrt(1 + 1 / len(train)))})


def numpy_models(
    train: CellSet, test: CellSet, inner_groups: NDArray[np.str_], seed: int
) -> dict[str, RegPred]:
    xy, y, txy = train.xy_km, train.y, test.xy_km
    out: dict[str, RegPred] = {"global_mean": _global_mean(train, len(test))}
    out["idw"] = RegPred(ec.idw_predict(xy, y, txy, k=IDW_K, power=IDW_POWER))

    h, h_scores = ec.inner_cv_select(
        NW_BANDWIDTHS_KM,
        inner_groups,
        len(y),
        lambda tr, te, c: ec.nw_predict(xy[tr], y[tr], xy[te], c),
        y,
        k=INNER_FOLDS,
        seed=seed,
    )
    out["nw"] = RegPred(ec.nw_predict(xy, y, txy, h), info={"bandwidth_km": h})

    vg = ec.fit_kriging_params(xy, y)
    km, kvl, kvo = ec.ordinary_kriging(xy, y, txy, vg)
    out["kriging"] = RegPred(
        km, {"obs": np.sqrt(kvo), "latent": np.sqrt(kvl)}, {"variogram": vg.as_dict()}
    )

    def ridge_cv(tr: NDArray[np.int64], te: NDArray[np.int64], lam: float) -> FloatArray:
        return ec.predict_ridge(ec.fit_ridge(train.cov[tr], y[tr], lam), train.cov[te])[0]

    lam, _ = ec.inner_cv_select(
        RIDGE_LAMBDAS, inner_groups, len(y), ridge_cv, y, k=INNER_FOLDS, seed=seed
    )
    ridge = ec.fit_ridge(train.cov, y, lam)
    lm, lv = ec.predict_ridge(ridge, test.cov)
    out["lur"] = RegPred(lm, {"obs": np.sqrt(lv)}, {"lambda": lam})

    resid = y - ec.predict_ridge(ridge, train.cov)[0]
    rvg = ec.fit_kriging_params(xy, resid)
    rm, _rvl, rvo = ec.ordinary_kriging(xy, resid, txy, rvg)
    out["lur_kriging"] = RegPred(lm + rm, {"obs": np.sqrt(rvo)}, {"variogram": rvg.as_dict()})
    out["nw"].info["inner_mse"] = h_scores
    return out


def _gp_current(train: CellSet, test: CellSet, day_surface: Any | None) -> RegPred:
    from decibreath.ml import interpolate

    surface = day_surface or interpolate.fit(
        interpolate.Observations.crowd(train.x_m, train.y_m, train.y, train.n_tracks),
        seed=GP_SEED,
    )
    mean, std = surface.predict(test.x_m, test.y_m)
    white = _white_level(surface.gp.kernel_)
    return RegPred(
        mean,
        {
            "deployed": std,
            "latent": np.sqrt(np.maximum(std**2 - white, 0.0)),
            "plus_alpha": np.sqrt(std**2 + _alpha(test.n_tracks)),
        },
        {"kernel": surface.kernel_repr, "white_db2": round(white, 3)},
    )


def _gp_no_alpha(train: CellSet, test: CellSet) -> RegPred:
    from sklearn.gaussian_process import GaussianProcessRegressor

    from decibreath.ml import interpolate

    prior = float(train.y.mean())
    gp = GaussianProcessRegressor(
        interpolate.default_kernel(), n_restarts_optimizer=2, random_state=GP_SEED
    )
    gp.fit(train.xy_km, train.y - prior)
    m, s = gp.predict(test.xy_km, return_std=True)
    white = _white_level(gp.kernel_)
    return RegPred(
        m + prior,
        {"deployed": s, "latent": np.sqrt(np.maximum(s**2 - white, 0.0))},
        {"kernel": str(gp.kernel_), "white_db2": round(white, 3)},
    )


def _gp_no_white(train: CellSet, test: CellSet) -> RegPred:
    from sklearn.gaussian_process import GaussianProcessRegressor

    from decibreath.ml import interpolate

    a_tr = _alpha(train.n_tracks)
    prior = float(np.average(train.y, weights=1.0 / a_tr))
    gp = GaussianProcessRegressor(
        interpolate.default_kernel().k1,  # C·Matérn: the production kernel minus WhiteKernel
        alpha=a_tr,
        n_restarts_optimizer=2,
        random_state=GP_SEED,
    )
    gp.fit(train.xy_km, train.y - prior)
    m, s = gp.predict(test.xy_km, return_std=True)
    return RegPred(
        m + prior,
        {"latent": s, "plus_alpha": np.sqrt(s**2 + _alpha(test.n_tracks))},
        {"kernel": str(gp.kernel_)},
    )


def gp_models(
    train: CellSet, test: CellSet, wanted: frozenset[str], day_surface: Any | None
) -> tuple[dict[str, RegPred], dict[str, str]]:
    """GP family, each variant fitted (and allowed to fail) on its own: (predictions, failures).

    gp_current is ml.interpolate.fit itself (or the identical surface that
    ml.pipeline.fit_surfaces already fitted for the HDBSCAN run in the same fold)."""
    fitters: dict[str, Any] = {
        "gp_current": lambda: _gp_current(train, test, day_surface),
        "gp_no_alpha": lambda: _gp_no_alpha(train, test),
        "gp_no_white": lambda: _gp_no_white(train, test),
    }
    out: dict[str, RegPred] = {}
    failed: dict[str, str] = {}
    for name in [m for m in REGRESSION_MODELS if m in wanted]:
        if len(train) < MIN_TRAIN_GP:
            failed[name] = f"fewer than {MIN_TRAIN_GP} training cells"
            continue
        try:
            out[name] = fitters[name]()
        except (ValueError, np.linalg.LinAlgError) as exc:
            failed[name] = str(exc)
    return out, failed


# --- hotspots (production method) -------------------------------------------------------------


def hotspot_area(
    train_cells: pd.DataFrame, cell_m: float
) -> tuple[BaseGeometry, dict[str, Any], dict[str, Any]]:
    """(union of hotspot footprints, surfaces fitted on the way, info) — the steps of
    ml.validation._model, minus the database."""
    from decibreath.ml import hotspots, pipeline

    surfaces = pipeline.fit_surfaces(train_cells, with_bands=False)
    resolved = pipeline.resolve_levels(train_cells, surfaces)
    usable, _feats, labels, prob = pipeline.detect(resolved, hotspots.HotspotParams())
    summary = hotspots.summarise(usable, labels, prob)
    hot = (
        sorted(summary.loc[hotspots.is_hotspot(summary), "cluster"].tolist())
        if len(summary)
        else []
    )
    fps = [hotspots.footprint(usable.loc[labels == k, ["x", "y"]].to_numpy(), cell_m) for k in hot]
    info = {"n_clusters": len(summary), "n_hotspots": len(hot)}
    return (unary_union(fps) if fps else Polygon()), dict(surfaces), info


# --- one fold ---------------------------------------------------------------------------------


@dataclass
class FoldSpec:
    fold: int
    train_cells: pd.DataFrame
    test_cells: pd.DataFrame
    test_group: dict[str, str]  # cell_key → bootstrap group
    inner_block_m: float


def run_fold(
    spec: FoldSpec,
    period: str,
    cov_table: pd.DataFrame,
    reg_models: tuple[str, ...],
    cls_models: frozenset[str],
    cell_m: float,
    seed: int,
) -> tuple[dict[str, NDArray[Any]], dict[str, Any]] | None:
    train = cellset(spec.train_cells, period, cov_table)
    test = cellset(spec.test_cells, period, cov_table)
    if len(test) == 0 or len(train) < MIN_TRAIN_CELLS:
        return None
    inner = ec.block_ids(train.x_m, train.y_m, spec.inner_block_m)
    info: dict[str, Any] = {"fold": spec.fold, "n_train": len(train), "n_test": len(test)}

    area: BaseGeometry = Polygon()
    day_surface = None
    if "hdbscan" in cls_models:
        try:
            area, surfaces, hinfo = hotspot_area(spec.train_cells, cell_m)
            info["hdbscan"] = hinfo
            day_surface = surfaces.get("day") if period == "day" else None
        except ValueError as exc:  # too few usable cells for HDBSCAN
            info["hdbscan"] = {"failed": str(exc)}

    preds = numpy_models(train, test, inner, seed)
    wanted = frozenset(reg_models) & GP_MODELS
    if wanted:
        gp_preds, gp_failed = gp_models(train, test, wanted, day_surface)
        preds.update(gp_preds)
        if gp_failed:
            info["gp_failed"] = gp_failed
    fallback = preds["global_mean"]
    for m in reg_models:
        if m not in preds:  # GP could not be fitted: score the fold as the global mean
            info.setdefault("fallback_to_global_mean", []).append(m)
            gm_sd = fallback.sd["obs"]
            preds[m] = RegPred(fallback.mean, dict.fromkeys(_SD_VARIANTS.get(m, ()), gm_sd))
    info["models"] = {m: preds[m].info for m in reg_models if preds[m].info}

    out: dict[str, NDArray[Any]] = {
        "key": test.key,
        "group": np.array([spec.test_group.get(k, k) for k in test.key], dtype=str),
        "fold": np.full(len(test), spec.fold),
        "obs": test.y,
        "n_tracks": test.n_tracks,
        "limit": test.limit,
        "zone": test.zone,
        "x": test.x_m,
        "y": test.y_m,
        # measured (day or night) by a training track; always False under spatial blocks
        "seen_in_train": np.isin(test.key, spec.train_cells["cell_key"].to_numpy(dtype=str)),
    }
    for m in reg_models:
        out[f"mean:{m}"] = preds[m].mean
        for variant, sd in preds[m].sd.items():
            out[f"sd:{m}[{variant}]"] = sd

    if not cls_models:
        return out, info
    margin_obs = test.y - test.limit
    train_margin = train.y - train.limit
    own = dict(zip(train.key, train_margin, strict=True))
    inside = (
        contains_xy(area, test.x_m, test.y_m) if not area.is_empty else np.zeros(len(test), bool)
    )
    xy = train.xy_km
    for mg in MARGINS_DB:
        tag = f"{mg:g}"
        out[f"truth:{tag}"] = margin_obs >= mg
        out[f"pred:{tag}:flag_all"] = np.ones(len(test), bool)
        for m in reg_models:
            margin_pred = preds[m].mean - test.limit
            out[f"pred:{tag}:thr_{m}"] = margin_pred >= mg
            out[f"score:{tag}:thr_{m}"] = margin_pred
        ind = (train_margin >= mg).astype(float)

        def kde_cv(
            tr: NDArray[np.int64], te: NDArray[np.int64], c: float, ind: FloatArray = ind
        ) -> FloatArray:
            return ec.nw_predict(xy[tr], ind[tr], xy[te], c)

        h, _ = ec.inner_cv_select(
            NW_BANDWIDTHS_KM,
            inner,
            len(ind),
            kde_cv,
            ind,
            k=INNER_FOLDS,
            seed=seed,
        )
        p = ec.nw_predict(xy, ind, test.xy_km, h)
        out[f"pred:{tag}:kde_exceed"] = p >= 0.5
        out[f"score:{tag}:kde_exceed"] = p
        if "hdbscan" in cls_models:
            out[f"pred:{tag}:hdbscan"] = np.asarray(inside, dtype=bool)
        if "threshold_own_cell" in cls_models:  # day level vs day limit only (see MODEL_NOTES)
            out[f"pred:{tag}:threshold_own_cell"] = np.array(
                [k in own and own[k] >= mg for k in test.key], dtype=bool
            )
    return out, info


_SD_VARIANTS = {
    "global_mean": ("obs",),
    "kriging": ("obs", "latent"),
    "lur": ("obs",),
    "lur_kriging": ("obs",),
    "gp_current": ("deployed", "latent", "plus_alpha"),
    "gp_no_alpha": ("deployed", "latent"),
    "gp_no_white": ("latent", "plus_alpha"),
}


def concat_folds(parts: list[dict[str, NDArray[Any]]]) -> dict[str, NDArray[Any]]:
    keys = list(parts[0])
    for p in parts[1:]:
        if set(p) != set(keys):
            raise RuntimeError("folds produced different prediction columns")
    return {k: np.concatenate([p[k] for p in parts]) for k in keys}


# --- scoring ----------------------------------------------------------------------------------


def score(
    c: dict[str, NDArray[Any]], n_boot: int, seed: int
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Metrics with bootstrap CIs (JSON block) and the raw replicates (for paired tests)."""
    obs = c["obs"].astype(float)
    groups = c["group"].astype(str)
    w = ec.bootstrap_weights(groups, n_boot, seed)
    block: dict[str, Any] = {
        "n_cells": len(obs),
        "n_bootstrap_groups": len(np.unique(groups)),
        "regression": {},
        "calibration": {},
    }
    reps: dict[str, Any] = {"reg": {}, "cls": {}}
    for key in [k for k in c if k.startswith("mean:")]:
        m = key[5:]
        mean = c[key].astype(float)
        pt = ec.regression_metrics(mean, obs)
        bs = ec.regression_metrics(mean, obs, w)
        block["regression"][m] = {
            k: ec.summarise(float(pt[k][0]), bs[k]) for k in ("rmse", "mae", "bias")
        }
        reps["reg"][m] = {**bs, "point": {k: float(pt[k][0]) for k in pt}}
    for key in [k for k in c if k.startswith("sd:")]:
        name = key[3:]
        m = name.split("[")[0]
        sd = c[key].astype(float)
        mean = c[f"mean:{m}"].astype(float)
        cpt = ec.calibration(obs, mean, sd)
        cbs = ec.calibration(obs, mean, sd, w)
        block["calibration"][name] = {
            "coverage": {
                lev: ec.summarise(float(cpt["coverage"][lev][0]), cbs["coverage"][lev])
                for lev in cpt["coverage"]
            },
            "mean_width_db": {
                lev: ec.rnd(float(cpt["width_db"][lev][0]), 2) for lev in cpt["width_db"]
            },
            "pit_counts": cpt["pit_counts"],
            "crps_db": ec.summarise(float(cpt["crps"][0]), cbs["crps"]),
            "mean_sd_db": ec.rnd(float(cpt["mean_sd_db"][0]), 2),
        }
    truths = [k for k in c if k.startswith("truth:")]
    if truths:
        block["classification"] = {}
    for tkey in truths:
        tag = tkey.split(":")[1]
        truth = c[tkey].astype(bool)
        single_class = ((w @ truth) == 0) | ((w @ ~truth) == 0)
        cls: dict[str, Any] = {
            "base_rate": ec.summarise(float(truth.mean()), (w @ truth) / w.sum(axis=1)),
            "n_positive": int(truth.sum()),
            "n_negative": int((~truth).sum()),
            "n_groups_with_negative": len(np.unique(groups[~truth])),
            # replicates whose resampled truth has one class: MCC and balanced accuracy are
            # undefined there for every model, so they drop out of all CIs together (paired)
            "n_bootstrap_reps_single_class": int(single_class.sum()),
            "models": {},
        }
        reps["cls"][tag] = {}
        for pkey in [k for k in c if k.startswith(f"pred:{tag}:")]:
            m = pkey.split(":", 2)[2]
            pred = c[pkey].astype(bool)
            kpt = ec.classification_metrics(pred, truth)
            kbs: dict[str, Any] = dict(ec.classification_metrics(pred, truth, w))
            entry: dict[str, Any] = {
                k: ec.summarise(float(kpt[k][0]), kbs[k]) for k in kpt if k != "base_rate"
            }
            entry["n_flagged"] = int(pred.sum())
            skey = f"score:{tag}:{m}"
            if skey in c:
                s = c[skey].astype(float)
                ap_boot = np.array([ec.average_precision(s, truth, row) for row in w])
                entry["auprc"] = ec.summarise(ec.average_precision(s, truth), ap_boot)
                kbs["auprc"] = ap_boot
            cls["models"][m] = entry
            kbs["point"] = {k: float(v[0]) for k, v in kpt.items()}
            reps["cls"][tag][m] = kbs
        cls["n_cells"] = len(truth)
        block["classification"][f"margin_{tag}db"] = cls
    return block, reps


def paired(a: FloatArray, b: FloatArray, pa: float, pb: float) -> dict[str, Any]:
    """Point and 95% CI of a − b over the shared bootstrap replicates."""
    return ec.summarise(pa - pb, np.asarray(a) - np.asarray(b))


def compare(d: dict[str, Any], higher_is_better: bool) -> str:
    lo, hi = d["ci95"]
    if lo is None or hi is None:
        return "undefined"
    if higher_is_better:
        return "better" if lo > 0 else ("worse" if hi < 0 else "not distinguishable")
    return "better" if hi < 0 else ("worse" if lo > 0 else "not distinguishable")


# --- schemes ----------------------------------------------------------------------------------


def spatial_folds(cells: pd.DataFrame, block_m: float, k: int, seed: int) -> Iterator[FoldSpec]:
    blocks = ec.block_ids(cells["x"].to_numpy(), cells["y"].to_numpy(), block_m)
    folds = ec.group_folds(blocks, k, seed)
    group = dict(zip(cells["cell_key"], blocks, strict=True))
    for f in np.unique(folds):
        yield FoldSpec(
            int(f),
            cells[folds != f].reset_index(drop=True),
            cells[folds == f].reset_index(drop=True),
            group,
            block_m,
        )


def track_folds(
    prepared: pd.DataFrame, ctx: ed.CityContext, period: str, k: int, seed: int
) -> Iterator[FoldSpec]:
    sizes = prepared.groupby("track").size()
    tracks = sizes.index.to_numpy(dtype=str)
    folds = ec.group_folds(tracks, k, seed, sizes={str(t): float(n) for t, n in sizes.items()})
    fold_of = dict(zip(tracks, folds, strict=True))
    tf = prepared["track"].map(fold_of).to_numpy()
    for f in np.unique(folds):
        tr, te = prepared[tf != f], prepared[tf == f]
        yield FoldSpec(
            int(f),
            ed.build_cells(tr, ctx),
            ed.build_cells(te, ctx),
            ed.dominant_track(te, period),
            INNER_BLOCK_M,
        )


def temporal_split(prepared: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame, str]:
    """ml.validation.temporal_holdout: tracks split at the median first-seen time."""
    first_seen = prepared.groupby("track")["t"].min().sort_values(kind="stable")
    cutoff = first_seen.iloc[len(first_seen) // 2]
    train_tracks = set(first_seen[first_seen < cutoff].index)
    is_train = prepared["track"].isin(train_tracks).to_numpy()
    return prepared[is_train], prepared[~is_train], str(cutoff.date())


def temporal_folds(prepared: pd.DataFrame, ctx: ed.CityContext, period: str) -> Iterator[FoldSpec]:
    tr, te, _ = temporal_split(prepared)
    yield FoldSpec(
        0,
        ed.build_cells(tr, ctx),
        ed.build_cells(te, ctx),
        ed.dominant_track(te, period),
        INNER_BLOCK_M,
    )


@dataclass
class SchemeResult:
    block: dict[str, Any]
    reps: dict[str, Any]
    collected: dict[str, NDArray[Any]]


def subset(c: dict[str, NDArray[Any]], mask: NDArray[np.bool_]) -> dict[str, NDArray[Any]]:
    return {k: v[mask] for k, v in c.items()}


def fold_diagnostics(infos: list[dict[str, Any]], reg_models: tuple[str, ...]) -> dict[str, Any]:
    """Counts over folds: GP variants scored as the global mean, failed HDBSCAN fits, and
    variogram fits that are not estimates (pure-nugget fallback or a parameter on a bound)."""
    fallback = {m: 0 for m in reg_models if m in GP_MODELS}
    for i in infos:
        for m in i.get("fallback_to_global_mean", []):
            fallback[m] = fallback.get(m, 0) + 1
    vg: dict[str, Any] = {}
    for m in ("kriging", "lur_kriging"):
        fits = [(i.get("models") or {}).get(m, {}).get("variogram") for i in infos]
        fits = [f for f in fits if f]
        if not fits:
            continue
        bounds: dict[str, int] = {}
        for f in fits:
            for b in f.get("at_bound", []):
                bounds[b] = bounds.get(b, 0) + 1
        vg[m] = {
            "n_folds": len(fits),
            "not_fitted": sum(1 for f in fits if not f.get("fitted", True)),
            "any_parameter_at_bound": sum(1 for f in fits if f.get("at_bound")),
            "at_bound": dict(sorted(bounds.items())),
        }
    out: dict[str, Any] = {"fallback_folds": fallback, "variogram_fits": vg}
    if any("hdbscan" in i for i in infos):
        out["hdbscan_failed_folds"] = sum(1 for i in infos if "failed" in i.get("hdbscan", {}))
    return out


def run_scheme(
    name: str,
    folds: list[FoldSpec],
    period: str,
    cov_table: pd.DataFrame,
    reg_models: tuple[str, ...],
    cls_models: frozenset[str],
    cfg: Config,
    cell_m: float,
    n_boot: int | None = None,
    unseen_subset: bool = False,
) -> SchemeResult | None:
    """Run and score the folds. With `unseen_subset` (track-based schemes) the held-out cells
    that no training track measured are also scored on their own (`unseen_cells`)."""
    t0 = time.perf_counter()
    parts, infos = [], []
    for spec in folds:
        res = run_fold(spec, period, cov_table, reg_models, cls_models, cell_m, cfg.seed)
        if res is None:
            continue
        parts.append(res[0])
        infos.append(res[1])
        log.info(
            "  %s %s fold %d: %d train / %d test cells (%.0fs)",
            name,
            period,
            spec.fold,
            res[1]["n_train"],
            res[1]["n_test"],
            time.perf_counter() - t0,
        )
    if not parts:
        return None
    c = concat_folds(parts)
    nb = cfg.n_boot if n_boot is None else n_boot
    block, reps = score(c, nb, cfg.seed)
    block["n_folds_scored"] = len(parts)
    block.update(fold_diagnostics(infos, reg_models))
    if unseen_subset:
        unseen = ~c["seen_in_train"].astype(bool)
        block["unseen_cells"] = (
            score(subset(c, unseen), nb, cfg.seed)[0] if unseen.any() else {"n_cells": 0}
        )
    block["folds"] = infos
    block["runtime_s"] = round(time.perf_counter() - t0, 1)
    return SchemeResult(block, reps, c)


# --- verdict ----------------------------------------------------------------------------------


def _cls_complexity(m: str) -> float:
    if m.startswith("thr_"):
        return 2 + REG_COMPLEXITY.get(m[4:], 9) / 10
    return CLS_COMPLEXITY_EXTRA.get(m, 9)


def _fmt(d: dict[str, Any] | None, digits: int = 2) -> str:
    """'value (95% CI lo to hi)' for verdict sentences; numbers come from the computed block."""
    if not d or d.get("value") is None:
        return "n/a"
    lo, hi = d.get("ci95") or [None, None]
    text = f"{d['value']:.{digits}f}"
    if lo is not None and hi is not None:
        text += f" (95% CI {lo:.{digits}f} to {hi:.{digits}f})"
    return text


def regression_verdict(reps: dict[str, Any]) -> dict[str, Any]:
    """RULES regression_selection and versus_global_mean."""
    point = {m: r["point"]["rmse"] for m, r in reps.items()}
    m_low = min(point, key=lambda m: (point[m], REG_COMPLEXITY.get(m, 9)))
    diffs = {m: paired(reps[m]["rmse"], reps[m_low]["rmse"], point[m], point[m_low]) for m in point}
    not_worse = [m for m in point if m == m_low or compare(diffs[m], False) != "worse"]
    sel = min(not_worse, key=lambda m: (REG_COMPLEXITY.get(m, 9), point[m]))

    def rmse(m: str) -> dict[str, Any]:
        return ec.summarise(point[m], reps[m]["rmse"])

    out: dict[str, Any] = {
        "lowest_rmse_model": m_low,
        "lowest_rmse": rmse(m_low),
        "not_shown_worse_than_lowest": sorted(not_worse, key=lambda m: REG_COMPLEXITY.get(m, 9)),
        "simplest_not_worse": sel,
        "simplest_not_worse_rmse": rmse(sel),
        "rmse_minus_lowest": diffs,
    }
    if "gp_current" in reps:
        out["gp_current_rmse"] = rmse("gp_current")
        out["gp_current_minus_lowest_rmse"] = diffs["gp_current"]
        out["gp_current_vs_lowest"] = compare(diffs["gp_current"], False)
    if "global_mean" in reps:
        vs: dict[str, Any] = {}
        for m in point:
            if m == "global_mean":
                continue
            d = paired(reps[m]["rmse"], reps["global_mean"]["rmse"], point[m], point["global_mean"])
            vs[m] = {**d, "model_is": compare(d, False)}
        out["rmse_minus_global_mean"] = vs
        out["better_than_global_mean"] = sorted(
            (m for m, d in vs.items() if d["model_is"] == "better"),
            key=lambda m: REG_COMPLEXITY.get(m, 9),
        )
        out["worse_than_global_mean"] = sorted(
            (m for m, d in vs.items() if d["model_is"] == "worse"),
            key=lambda m: REG_COMPLEXITY.get(m, 9),
        )
    return out


def negatives_ok(counts: dict[str, Any]) -> bool:
    return (
        int(counts.get("n_negative") or 0) >= MIN_NEGATIVES
        and int(counts.get("n_groups_with_negative") or 0) >= MIN_NEGATIVE_GROUPS
    )


def classification_verdict(
    reps: dict[str, Any], counts: dict[str, Any], level_selected: str | None
) -> dict[str, Any]:
    """RULES classification_selection, minimum_negatives and hdbscan_comparators.

    `counts` is the scored margin block (n_negative, n_groups_with_negative, …);
    `level_selected` is the regression rule's selection, which fixes the thresholded comparator
    before any classification result is looked at."""
    out: dict[str, Any] = {
        "n_negative": counts.get("n_negative"),
        "n_groups_with_negative": counts.get("n_groups_with_negative"),
        "n_positive": counts.get("n_positive"),
        "n_bootstrap_reps_single_class": counts.get("n_bootstrap_reps_single_class"),
        "minimum": {"negatives": MIN_NEGATIVES, "groups_with_negative": MIN_NEGATIVE_GROUPS},
    }
    if not negatives_ok(counts):
        out["insufficient_negatives"] = True
        out["simplest_not_worse"] = INSUFFICIENT_NEGATIVES
        return out
    out["insufficient_negatives"] = False
    point = {m: r["point"]["mcc"] for m, r in reps.items() if np.isfinite(r["point"]["mcc"])}
    if not point:  # no positives: MCC undefined for every model
        out["simplest_not_worse"] = "undefined (single-class truth)"
        return out
    m_high = max(point, key=lambda m: (point[m], -_cls_complexity(m)))
    not_worse = [
        m
        for m in point
        if m == m_high
        or compare(paired(reps[m]["mcc"], reps[m_high]["mcc"], point[m], point[m_high]), True)
        != "worse"
    ]
    sel = min(not_worse, key=lambda m: (_cls_complexity(m), -point[m]))
    out |= {
        "highest_mcc_model": m_high,
        "highest_mcc": ec.summarise(point[m_high], reps[m_high]["mcc"]),
        "not_shown_worse_than_highest": sorted(not_worse, key=_cls_complexity),
        "simplest_not_worse": sel,
        "simplest_not_worse_mcc": ec.summarise(point[sel], reps[sel]["mcc"]),
    }

    def vs_hdbscan(ref: str) -> dict[str, Any]:
        h, o = reps["hdbscan"], reps[ref]
        block: dict[str, Any] = {"comparator": ref}
        for metric in ("f1", "mcc", "balanced_accuracy"):
            d = paired(h[metric], o[metric], h["point"][metric], o["point"][metric])
            block[metric] = {**d, "hdbscan_is": compare(d, True)}
        return block

    thr_sel = f"thr_{level_selected}" if level_selected else None
    out["thr_level_selected"] = thr_sel
    if "hdbscan" in reps:
        pre = {"flag_all": "flag_all", "thr_gp_current": "thr_gp_current"}
        if thr_sel and thr_sel in reps:
            pre["thr_level_selected"] = thr_sel
        for key, ref in pre.items():
            if ref in reps:
                out[f"hdbscan_minus_{key}"] = vs_hdbscan(ref)
    thr = [m for m in point if m.startswith("thr_")]
    if thr:
        post = max(thr, key=lambda m: (point[m], -_cls_complexity(m)))
        ph: dict[str, Any] = {
            "label": "post hoc, descriptive: chosen by max MCC on the same held-out cells",
            "model": post,
        }
        if "hdbscan" in reps:
            ph["hdbscan_minus"] = vs_hdbscan(post)
        out["post_hoc_max_mcc_thresholded"] = ph
    return out


def _family_is_obs_level(name: str) -> bool:
    variant = name.split("[", 1)[1].rstrip("]") if "[" in name else ""
    return variant in OBS_LEVEL_FAMILIES or name in OBS_LEVEL_EXTRA


def calibration_verdict(block: dict[str, Any]) -> dict[str, Any]:
    rows = {}
    for name, cal in block.items():
        cov = cal["coverage"]["0.9"]
        lo, hi = cov["ci95"]
        rows[name] = {
            "coverage_90": cov["value"],
            "ci95": cov["ci95"],
            "calibrated_at_90": bool(lo is not None and lo <= 0.9 <= hi),
            "crps_db": cal["crps_db"]["value"],
            "observation_level": _family_is_obs_level(name),
        }
    valid = {k: v for k, v in rows.items() if v["crps_db"] is not None and v["observation_level"]}
    best = min(valid, key=lambda k: valid[k]["crps_db"]) if valid else None
    return {
        "by_interval_family": rows,
        "lowest_crps_observation_level": best,
        "crps_compared_over": sorted(valid),
    }


def _calibrated_word(row: dict[str, Any]) -> str:
    return "calibrated" if row["calibrated_at_90"] else "not calibrated"


def _coverage_text(row: dict[str, Any]) -> str:
    return _fmt({"value": row["coverage_90"], "ci95": row["ci95"]}, 3)


def recommendation(city: str, v: dict[str, Any]) -> list[str]:
    """Plain sentences derived only from the verdict fields (no numbers typed by hand)."""
    out = []
    reg = v.get("regression_day")
    if reg:
        sel, low = reg["simplest_not_worse"], reg["lowest_rmse_model"]
        line = (
            f"{city}: day level — lowest RMSE '{low}' {_fmt(reg.get('lowest_rmse'))} dB; simplest "
            f"model not shown worse than it (pre-declared rule; not an equivalence test): '{sel}' "
            f"{_fmt(reg.get('simplest_not_worse_rmse'))} dB"
        )
        if "gp_current_vs_lowest" in reg and low != "gp_current":
            line += (
                f"; GP as deployed {_fmt(reg.get('gp_current_rmse'))} dB, relative to "
                f"'{low}': {reg['gp_current_vs_lowest']}"
            )
        if "better_than_global_mean" in reg:
            better = reg["better_than_global_mean"]
            if better:
                line += (
                    "; models with lower RMSE than the training mean (paired CI excludes 0): "
                    + ", ".join(f"'{m}'" for m in better)
                )
            elif reg.get("worse_than_global_mean"):
                line += (
                    "; no spatial model has lower RMSE than the training mean (paired CI); "
                    "worse than it: " + ", ".join(f"'{m}'" for m in reg["worse_than_global_mean"])
                )
            else:
                line += "; no spatial model is distinguishable from the training mean"
        out.append(line + ".")
    cls = v.get("classification_day_3db")
    if cls:
        counts = (
            f"{cls.get('n_negative')} held-out cells below limit + 3 dB in "
            f"{cls.get('n_groups_with_negative')} bootstrap groups"
        )
        if cls.get("insufficient_negatives"):
            out.append(
                f"{city}: exceedance (+3 dB) — insufficient negatives ({counts}; the pre-declared "
                f"minimum is {MIN_NEGATIVES} in {MIN_NEGATIVE_GROUPS}): no model selection and no "
                "HDBSCAN comparison is claimed."
            )
        else:
            line = (
                f"{city}: exceedance (+3 dB; {counts}) — highest MCC '{cls['highest_mcc_model']}' "
                f"{_fmt(cls.get('highest_mcc'), 3)}; simplest model not shown worse than it: "
                f"'{cls['simplest_not_worse']}' {_fmt(cls.get('simplest_not_worse_mcc'), 3)}"
            )
            hf = cls.get("hdbscan_minus_flag_all")
            if hf:
                line += (
                    f"; HDBSCAN vs flag-all: F1 {hf['f1']['hdbscan_is']}, "
                    f"MCC {hf['mcc']['hdbscan_is']}"
                )
            hg = cls.get("hdbscan_minus_thr_gp_current")
            if hg:
                line += f"; HDBSCAN vs thresholded deployed GP: MCC {hg['mcc']['hdbscan_is']}"
            hs = cls.get("hdbscan_minus_thr_level_selected")
            if hs and hs["comparator"] != "thr_gp_current":
                line += (
                    f"; HDBSCAN vs thresholded level-selected model ('{hs['comparator']}'): "
                    f"MCC {hs['mcc']['hdbscan_is']}"
                )
            out.append(line + ".")
    cal = v.get("calibration_day")
    if cal:
        fams = cal["by_interval_family"]
        pa, dep = fams.get("gp_current[plus_alpha]"), fams.get("gp_current[deployed]")
        if pa:
            line = (
                f"{city}: the GP's model-consistent 90% interval for a new measured cell "
                f"(σ² = deployed σ² + α) is {_calibrated_word(pa)} (coverage "
                f"{_coverage_text(pa)})"
            )
            if dep:
                line += (
                    "; the deployed σ alone (the map's mask), used as a predictor of a new phone "
                    f"measurement, is {_calibrated_word(dep)} (coverage {_coverage_text(dep)})"
                )
            line += (
                "; lowest CRPS among observation-level interval families: "
                f"'{cal['lowest_crps_observation_level']}'"
            )
            out.append(line + ".")
    return out


# --- one city ---------------------------------------------------------------------------------


def data_summary(pts: pd.DataFrame, cells: pd.DataFrame) -> dict[str, Any]:
    per_track = pts.groupby("track").size().sort_values(ascending=False)
    day = cells[cells["laeq_day"].notna()]
    return {
        "n_points": len(pts),
        "n_tracks": len(per_track),
        "top5_track_share_of_samples": round(float(per_track.iloc[:5].sum() / len(pts)), 3),
        "n_cells": len(cells),
        "n_cells_day": len(day),
        "n_cells_night": int(cells["laeq_night"].notna().sum()),
        "share_day_cells_single_track": round(float((day["tracks_day"] == 1).mean()), 3),
        "median_tracks_per_day_cell": float(day["tracks_day"].median()),
    }


def legacy_temporal_check(
    prepared: pd.DataFrame, ctx: ed.CityContext, reference: dict[str, Any] | None
) -> dict[str, Any]:
    """Re-run ml.validation.temporal_holdout's three F1 numbers without the database."""
    from decibreath.ml import baseline
    from decibreath.ml.metrics import precision_recall

    tr, te, cutoff = temporal_split(prepared)
    train_cells = ed.build_cells(tr, ctx)
    test_cells = ed.build_cells(te, ctx)
    area, _s, _i = hotspot_area(train_cells, ctx.grid.cell_m)
    truth = baseline.flag_cells(test_cells, 3.0)
    x, y = test_cells["x"].to_numpy(), test_cells["y"].to_numpy()
    pred_cluster = contains_xy(area, x, y) if not area.is_empty else np.zeros(len(x), bool)
    base_flag = set(train_cells.loc[baseline.flag_cells(train_cells), "cell_key"])
    pred_thr = test_cells["cell_key"].isin(base_flag).to_numpy()
    got = {
        "cutoff": cutoff,
        "test_cells": len(test_cells),
        "base_rate_exceeding": round(float(truth.mean()), 3),
        "clustering_f1": precision_recall(np.asarray(pred_cluster, bool), truth)["f1"],
        "threshold_f1": precision_recall(pred_thr, truth)["f1"],
        "flag_all_f1": precision_recall(np.ones(len(truth), bool), truth)["f1"],
    }
    out: dict[str, Any] = {"computed": got}
    if reference:
        ref = {
            "cutoff": reference.get("cutoff"),
            "test_cells": reference.get("test_cells"),
            "base_rate_exceeding": reference.get("base_rate_exceeding"),
            "clustering_f1": (reference.get("clustering") or {}).get("f1"),
            "threshold_f1": (reference.get("threshold") or {}).get("f1"),
            "flag_all_f1": (reference.get("flag_all") or {}).get("f1"),
        }
        out["results_json"] = ref
        out["matches"] = got == ref
    return out


def failure_cases(
    c: dict[str, NDArray[Any]], model: str, ctx: ed.CityContext
) -> list[dict[str, Any]]:
    err = c[f"mean:{model}"].astype(float) - c["obs"].astype(float)
    order = np.argsort(-np.abs(err), kind="stable")[:WORST_N]
    lon, lat = ctx.grid.to_lonlat(c["x"][order].astype(float), c["y"][order].astype(float))
    return [
        {
            "lat": round(float(la), 3),
            "lon": round(float(lo), 3),
            "observed_db": round(float(c["obs"][i]), 1),
            "predicted_db": round(float(c[f"mean:{model}"][i]), 1),
            "error_db": round(float(err[i]), 1),
            "n_tracks": int(c["n_tracks"][i]),
            "zone": str(c["zone"][i]),
            "block": str(c["group"][i]),
        }
        for i, la, lo in zip(order, lat, lon, strict=True)
    ]


def sparse_curves(
    prepared: pd.DataFrame,
    ctx: ed.CityContext,
    cov_table: pd.DataFrame,
    level_selected: str,
    cfg: Config,
) -> dict[str, Any]:
    """Primary scheme rerun on random subsets of whole tracks (point estimates per repeat).

    Exceedance comparators are the pre-declared ones (flag-all, the thresholded deployed GP and
    the thresholded regression-selected model), never a model picked by MCC."""
    reg_models = tuple(dict.fromkeys(["global_mean", level_selected, "gp_current"]))
    cls_models = tuple(
        dict.fromkeys(["hdbscan", "flag_all", "thr_gp_current", f"thr_{level_selected}"])
    )
    tracks = np.array(sorted(prepared["track"].unique().tolist()), dtype=str)
    rows = []
    for frac in (*cfg.sparse_fractions, 1.0):
        repeats = 1 if frac == 1.0 else cfg.sparse_repeats
        for rep in range(repeats):
            rng = np.random.default_rng(cfg.seed + 1000 * rep + round(frac * 100))
            keep = (
                tracks
                if frac == 1.0
                else rng.choice(tracks, size=max(2, round(frac * len(tracks))), replace=False)
            )
            sub = prepared[prepared["track"].isin(set(keep.tolist()))]
            cells = ed.build_cells(sub, ctx)
            folds = list(spatial_folds(cells, cfg.primary_block_m, cfg.n_folds, cfg.seed))
            res = run_scheme(
                f"sparse{frac:g}#{rep}",
                folds,
                "day",
                cov_table,
                reg_models,
                frozenset({"hdbscan"}),
                cfg,
                ctx.grid.cell_m,
                n_boot=1,
            )
            if res is None:
                continue
            cls = res.reps["cls"].get(f"{PRIMARY_MARGIN_DB:g}", {})
            row: dict[str, Any] = {
                "fraction_tracks": frac,
                "repeat": rep,
                "n_tracks": len(keep),
                "share_samples": round(len(sub) / len(prepared), 3),
                "n_day_cells": res.block["n_cells"],
                "rmse": {m: ec.rnd(res.reps["reg"][m]["point"]["rmse"]) for m in reg_models},
            }
            for m in cls_models:
                if m in cls:
                    row.setdefault("f1", {})[m] = ec.rnd(cls[m]["point"]["f1"])
                    row.setdefault("mcc", {})[m] = ec.rnd(cls[m]["point"]["mcc"])
            rows.append(row)
    curve: dict[str, Any] = {}
    for frac in (*cfg.sparse_fractions, 1.0):
        sel = [r for r in rows if r["fraction_tracks"] == frac]
        if not sel:
            continue
        agg: dict[str, Any] = {"n_repeats": len(sel)}
        for metric in ("rmse", "f1", "mcc"):
            models = sorted({m for r in sel for m in r.get(metric, {})})
            agg[metric] = {
                m: ec.rnd(
                    float(
                        np.nanmean(
                            [np.nan if r[metric].get(m) is None else r[metric][m] for r in sel]
                        )
                    )
                )
                for m in models
            }
        curve[f"{frac:g}"] = agg
    return {
        "models": {
            "regression": list(reg_models),
            "classification": list(cls_models),
            "classification_margin_db": PRIMARY_MARGIN_DB,
        },
        "scheme": f"spatial_block_{int(cfg.primary_block_m)}m",
        "track_subsample_seed": f"{cfg.seed} + 1000·repeat + round(100·fraction)",
        "mean_over_repeats": curve,
        "runs": rows,
    }


def evaluate_city(
    city_id: str,
    pts: pd.DataFrame,
    ctx: ed.CityContext,
    cfg: Config,
    reference: dict[str, Any] | None = None,
) -> dict[str, Any]:
    t_city = time.perf_counter()
    prepared = ed.prepare(pts, ctx)
    cells = ed.build_cells(prepared, ctx)
    cov_table = covariate_table(cells, ctx)
    out: dict[str, Any] = {"data": data_summary(pts, cells)}
    out["data"]["covariates"] = list(cov_table.columns)
    out["data"]["osm_layers"] = ctx.layers

    check = ed.headline_counts(cells)
    rc: dict[str, Any] = {"computed": check}
    if reference and "headline" in reference:
        h = reference["headline"]
        ref = {
            "n_cells_measured": h.get("n_cells_measured"),
            **{
                p: {k: (h.get(p) or {}).get(k) for k in ("n_measured_cells", "n_over_limit")}
                for p in ("day", "night")
            },
        }
        rc["results_json"] = ref
        rc["matches"] = check == ref
    out["reproduction_check"] = rc
    log.info(
        "%s reproduction check: computed %s; results.json %s; match=%s",
        city_id,
        check,
        rc.get("results_json"),
        rc.get("matches"),
    )

    day = cellset(cells, "day", cov_table)
    vg = ec.fit_kriging_params(day.xy_km, day.y)
    lags, gam, cnt = ec.empirical_variogram(day.xy_km, day.y)
    out["variogram_day_all_cells"] = {
        **vg.as_dict(),
        "empirical": [
            {"lag_km": round(float(a), 3), "semivariance_db2": round(float(b), 2), "pairs": int(n)}
            for a, b, n in zip(lags, gam, cnt, strict=True)
        ],
    }

    all_reg = REGRESSION_MODELS
    cls_spatial = frozenset({"hdbscan"})
    cls_track = frozenset({"hdbscan", "threshold_own_cell"})
    cell_m = ctx.grid.cell_m
    schemes: dict[str, Any] = {}
    results: dict[str, SchemeResult] = {}

    primary = f"spatial_block_{int(cfg.primary_block_m)}m"
    for bm in (cfg.primary_block_m, *cfg.sensitivity_blocks_m):
        name = f"spatial_block_{int(bm)}m"
        log.info("%s: %s", city_id, name)
        folds = list(spatial_folds(cells, bm, cfg.n_folds, cfg.seed))
        res = run_scheme(name, folds, "day", cov_table, all_reg, cls_spatial, cfg, cell_m)
        if res is None:
            continue
        results[name] = res
        schemes[name] = {
            "kind": "spatial_block",
            "block_m": bm,
            "n_blocks": len(
                np.unique(ec.block_ids(cells["x"].to_numpy(), cells["y"].to_numpy(), bm))
            ),
            "day": res.block,
        }
        if bm == cfg.primary_block_m:
            night = run_scheme(name, folds, "night", cov_table, all_reg, frozenset(), cfg, cell_m)
            if night is not None:
                night.block["tiny_n_warning"] = (
                    f"only {night.block['n_cells']} held-out cells have a measured night level; "
                    "treat every night number as indicative"
                )
                schemes[name]["night"] = night.block

    log.info("%s: leave-track-out", city_id)
    tf = list(track_folds(prepared, ctx, "day", cfg.n_folds, cfg.seed))
    res = run_scheme(
        "track", tf, "day", cov_table, all_reg, cls_track, cfg, cell_m, unseen_subset=True
    )
    if res is not None:
        results["track_group_kfold"] = res
        schemes["track_group_kfold"] = {
            "kind": "track",
            "n_tracks": int(prepared["track"].nunique()),
            "day": res.block,
        }

    log.info("%s: temporal split", city_id)
    tmp = list(temporal_folds(prepared, ctx, "day"))
    res = run_scheme(
        "temporal", tmp, "day", cov_table, all_reg, cls_track, cfg, cell_m, unseen_subset=True
    )
    if res is not None:
        results["temporal"] = res
        schemes["temporal"] = {
            "kind": "temporal",
            "cutoff": temporal_split(prepared)[2],
            "day": res.block,
        }
    out["schemes"] = schemes

    verdict: dict[str, Any] = {"scheme": primary}
    if primary in results:
        p = results[primary]
        verdict["regression_day"] = regression_verdict(p.reps["reg"])
        sel = verdict["regression_day"]["simplest_not_worse"]
        for tag, key in (
            (f"{PRIMARY_MARGIN_DB:g}", "classification_day_3db"),
            ("0", "classification_day_0db"),
        ):
            if tag in p.reps["cls"]:
                verdict[key] = classification_verdict(
                    p.reps["cls"][tag], p.block["classification"][f"margin_{tag}db"], sel
                )
        verdict["calibration_day"] = calibration_verdict(p.block["calibration"])
        out["failure_cases"] = {
            "model": sel,
            "model_role": "simplest model not shown worse than the lowest-RMSE model",
            "scheme": primary,
            "worst_cells": failure_cases(p.collected, sel, ctx),
        }
        if cfg.sparse_repeats > 0:
            log.info("%s: sparse-data degradation", city_id)
            out["sparse_data"] = sparse_curves(prepared, ctx, cov_table, sel, cfg)
    verdict["other_schemes"] = {}
    for name, r in results.items():
        if name == primary:
            continue
        rv = regression_verdict(r.reps["reg"])
        row = {
            "regression_day_simplest_not_worse": rv["simplest_not_worse"],
            "regression_day_lowest_rmse": rv["lowest_rmse_model"],
            "regression_day_better_than_global_mean": rv.get("better_than_global_mean"),
        }
        tag = f"{PRIMARY_MARGIN_DB:g}"
        if tag in r.reps["cls"]:
            cv = classification_verdict(
                r.reps["cls"][tag],
                r.block["classification"][f"margin_{tag}db"],
                rv["simplest_not_worse"],
            )
            row["classification_day_3db_simplest_not_worse"] = cv["simplest_not_worse"]
        verdict["other_schemes"][name] = row
    verdict["recommendation"] = recommendation(
        CITIES[city_id].name if city_id in CITIES else city_id, verdict
    )
    out["verdict"] = verdict

    if cfg.legacy_check:
        try:
            out["legacy_temporal_check"] = legacy_temporal_check(
                prepared, ctx, (reference or {}).get("temporal_holdout")
            )
        except ValueError as exc:
            out["legacy_temporal_check"] = {"failed": str(exc)}
    out["runtime_s"] = round(time.perf_counter() - t_city, 1)
    return out


# --- provenance and driver --------------------------------------------------------------------


def _package_version(dist: str) -> str:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return "not installed"


def provenance(hashes: dict[str, str], cfg: Config) -> dict[str, Any]:
    sha = os.environ.get("DECIBREATH_GIT_SHA") or os.environ.get("GITHUB_SHA")
    source = (
        "DECIBREATH_GIT_SHA"
        if os.environ.get("DECIBREATH_GIT_SHA")
        else ("GITHUB_SHA" if sha else "not set (DECIBREATH_GIT_SHA / GITHUB_SHA)")
    )
    return {
        "code_version": {"git_sha": sha or "unknown", "source": source},
        "python": platform.python_version(),
        "packages": {p: _package_version(p) for p in PACKAGES},
        "snapshots": dict(sorted(hashes.items())),
        "snapshots_verified_against": "data/snapshots/manifest.json",
        "crowd_source": "noisecapture-india (snapshot files only; no app contributions)",
        "config": {**asdict(cfg), "gp_seed": GP_SEED},
    }


def _load_city(data_dir: Path, city_id: str) -> tuple[pd.DataFrame, ed.CityContext, dict[str, str]]:
    snap = data_dir / "snapshots"
    manifest: dict[str, Any] = json.loads((snap / "manifest.json").read_text("utf-8"))
    hashes = ed.verify_files(snap, manifest, ed.city_snapshot_files(snap, city_id))
    pts = ed.load_points(snap, city_id, manifest)
    ctx = ed.load_city_context(snap, CITIES[city_id])
    return pts, ctx, hashes


def _city_job(
    args: tuple[str, str, Config, dict[str, Any] | None],
) -> tuple[str, dict[str, Any], dict[str, str]]:
    city_id, data_dir, cfg, reference = args
    _setup_logging()
    pts, ctx, hashes = _load_city(Path(data_dir), city_id)
    return city_id, evaluate_city(city_id, pts, ctx, cfg, reference), hashes


def _jsonable(o: Any) -> Any:
    if isinstance(o, dict):
        return {str(k): _jsonable(v) for k, v in o.items()}
    if isinstance(o, list | tuple):
        return [_jsonable(v) for v in o]
    if isinstance(o, np.bool_):
        return bool(o)
    if isinstance(o, np.integer):
        return int(o)
    if isinstance(o, np.floating):
        return ec.rnd(float(o), 4)
    if isinstance(o, float):
        return ec.rnd(o, 4)
    return o


def overall_verdict(cities: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {"per_city": {}, "recommendation": []}
    for cid, c in cities.items():
        v = c.get("verdict", {})
        reg = v.get("regression_day", {})
        cls = v.get("classification_day_3db", {})

        def word(key: str, metric: str, cls: dict[str, Any] = cls) -> str | None:
            return ((cls.get(key) or {}).get(metric) or {}).get("hdbscan_is")

        out["per_city"][cid] = {
            "name": CITIES[cid].name if cid in CITIES else cid,
            "level_simplest_not_worse": reg.get("simplest_not_worse"),
            "level_lowest_rmse": reg.get("lowest_rmse_model"),
            "level_better_than_global_mean": reg.get("better_than_global_mean"),
            "exceedance_simplest_not_worse_3db": cls.get("simplest_not_worse"),
            "exceedance_insufficient_negatives": cls.get("insufficient_negatives"),
            "exceedance_n_negative": cls.get("n_negative"),
            "exceedance_n_groups_with_negative": cls.get("n_groups_with_negative"),
            "hdbscan_vs_flag_all_f1": word("hdbscan_minus_flag_all", "f1"),
            "hdbscan_vs_flag_all_mcc": word("hdbscan_minus_flag_all", "mcc"),
            "hdbscan_vs_thr_gp_current_mcc": word("hdbscan_minus_thr_gp_current", "mcc"),
            "hdbscan_vs_thr_level_selected_mcc": word("hdbscan_minus_thr_level_selected", "mcc"),
        }
        out["recommendation"] += v.get("recommendation", [])
    out["actions"] = actions(out["per_city"])
    return out


def actions(per_city: dict[str, dict[str, Any]]) -> list[str]:
    """What to keep and what to change, chosen by fixed conditions on the verdict fields."""
    if not per_city:
        return []
    out = []

    def names(rows: list[dict[str, Any]]) -> str:
        return ", ".join(str(r.get("name")) for r in rows)

    rows = list(per_city.values())
    scored = [r for r in rows if r.get("exceedance_insufficient_negatives") is False]
    short = [r for r in rows if r.get("exceedance_insufficient_negatives") is not False]
    if short:
        out.append(
            f"Make no exceedance-detector claim (HDBSCAN or otherwise) for {names(short)}: too few "
            f"held-out cells below limit + 3 dB (pre-declared minimum {MIN_NEGATIVES} in "
            f"{MIN_NEGATIVE_GROUPS} bootstrap groups)."
        )
    if scored and not any(r.get("hdbscan_vs_flag_all_f1") == "better" for r in scored):
        out.append(
            "Do not present HDBSCAN hotspots as a better exceedance detector than flagging every "
            f"measured street: they do not beat flag-all on F1 in {names(scored)}. Keep clusters "
            "as a ranking and communication layer (which contiguous loud areas to survey "
            "first), and report exceedance per cell."
        )
    not_adding = [
        r
        for r in scored
        if not (
            r.get("hdbscan_vs_flag_all_mcc") == "better"
            and r.get("hdbscan_vs_thr_gp_current_mcc") in ("better", "not distinguishable")
            and r.get("hdbscan_vs_thr_level_selected_mcc", "not distinguishable")
            in ("better", "not distinguishable", None)
        )
    ]
    if not_adding:
        out.append(
            f"In {names(not_adding)} HDBSCAN does not beat flag-all on MCC while matching the "
            "pre-declared thresholded level surfaces (deployed GP; regression-selected model): "
            "use a thresholded level surface (or flag-all) for exceedance claims there."
        )
    sel = {str(r["level_simplest_not_worse"]) for r in rows if r.get("level_simplest_not_worse")}
    low = {str(r["level_lowest_rmse"]) for r in rows if r.get("level_lowest_rmse")}
    if sel and "gp_current" not in sel:
        gp_low = "gp_current" in low
        out.append(
            "In no city is the production GP the simplest model not shown worse than the "
            f"lowest-RMSE model (selected: {', '.join(sorted(sel))}; lowest RMSE: "
            f"{', '.join(sorted(low))}"
            + (
                "; where the GP has the lowest RMSE, the simpler model was only not shown "
                "worse than it"
                if gp_low
                else ""
            )
            + "); keep it only if its uncertainty output is needed and its calibration below is "
            "acceptable."
        )
    flat = [r for r in rows if r.get("level_better_than_global_mean") == []]
    if flat:
        out.append(
            f"In {names(flat)} no model has a lower day RMSE than the city-wide training mean "
            "with a paired CI excluding 0 under spatial-block CV: the held-out data do not show "
            "that the level map predicts unmeasured streets better than that constant."
        )
    return out


def run(
    data_dir: Path, out_path: Path, cfg: Config, cities: list[str], jobs: int = 1
) -> dict[str, Any]:
    results_path = data_dir / "validation" / "results.json"
    reference: dict[str, Any] = (
        json.loads(results_path.read_text("utf-8")).get("cities", {})
        if results_path.exists()
        else {}
    )
    args = [(c, str(data_dir), cfg, reference.get(c)) for c in cities]
    city_out: dict[str, Any] = {}
    hashes: dict[str, str] = {}
    t0 = time.perf_counter()
    if jobs > 1 and len(cities) > 1:
        with ProcessPoolExecutor(
            max_workers=min(jobs, len(cities)), mp_context=get_context("spawn")
        ) as ex:
            done = list(ex.map(_city_job, args))
    else:
        done = [_city_job(a) for a in args]
    for cid, res, h in done:
        city_out[cid] = res
        hashes.update(h)
    doc = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "provenance": provenance(hashes, cfg),
        "method": {
            "tasks": {
                "level_regression": "predict a held-out 150 m cell's measured LAeq (track-weighted "
                "energetic mean, as ml/aggregate.py); day primary, night where measured",
                "exceedance": "held-out cell's measured day LAeq − zone limit ≥ margin "
                f"(margins {list(MARGINS_DB)} dB; truth is one noisy phone-based measurement)",
            },
            "schemes": {
                "spatial_block": f"square UTM blocks; {cfg.n_folds}-fold over blocks (balanced, "
                f"seed {cfg.seed}); every cell of a block is held out together. Primary "
                f"{cfg.primary_block_m:g} m (≥ the HDBSCAN spatial scale of 1 km, ~7 cells); "
                f"sensitivity {list(cfg.sensitivity_blocks_m)} m",
                "track_group_kfold": f"{cfg.n_folds}-fold over phone tracks (balanced by "
                "samples); train cells from the other tracks' points, test cells from the held-out "
                "tracks' points only",
                "temporal": "ml.validation split: tracks first seen before the median first-seen "
                "time train, the rest test",
            },
            "bootstrap": f"{cfg.n_boot} percentile-bootstrap replicates over blocks (spatial) or "
            f"each test cell's dominant track (track-based), seed {cfg.seed}; identical "
            "replicates across models, so differences are paired",
            "models": MODEL_NOTES,
            "rules": RULES,
            "metric_conventions": "precision undefined (null) with no flagged cells; MCC = 0 for "
            "a constant predictor when both classes are present, undefined (null) when the "
            "held-out truth has one class; bootstrap replicates with one-class truth are dropped "
            "for every model alike (count per margin: n_bootstrap_reps_single_class); AUPRC = "
            "step-wise average precision, only for models with a score; CRPS for a Gaussian "
            "predictive distribution",
            "unseen_cells": "track-based schemes also score the held-out cells that no training "
            "track measured (unseen_cells); under spatial blocks every held-out cell is unseen",
        },
        "cities": city_out,
        "verdict": overall_verdict(city_out),
        "runtime_s": round(time.perf_counter() - t0, 1),
    }
    doc = _jsonable(doc)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return doc


def _setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(processName)s %(message)s", force=True
    )
    logging.getLogger("decibreath.ml.pipeline").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Deci-Breath M3 model evaluation")
    ap.add_argument("--data-dir", type=Path, default=Path("data"))
    ap.add_argument("--out", type=Path, default=Path("data/validation/evaluation.json"))
    ap.add_argument("--cities", default=",".join(CITIES))
    ap.add_argument("--bootstrap", type=int, default=N_BOOT)
    ap.add_argument("--sparse-repeats", type=int, default=SPARSE_REPEATS)
    ap.add_argument("--folds", type=int, default=N_FOLDS)
    ap.add_argument("--jobs", type=int, default=1, help="cities evaluated in parallel")
    ap.add_argument(
        "--quick",
        action="store_true",
        help="smoke run: 50 bootstraps, no block-size sensitivity, one sparse fraction",
    )
    args = ap.parse_args(argv)
    _setup_logging()
    cfg = Config(n_boot=args.bootstrap, n_folds=args.folds, sparse_repeats=args.sparse_repeats)
    if args.quick:  # smoke run: every code path, a fraction of the work
        cfg = replace(
            cfg, n_boot=50, sensitivity_blocks_m=(), sparse_fractions=(0.5,), sparse_repeats=1
        )
    cities = [c.strip() for c in args.cities.split(",") if c.strip()]
    doc = run(args.data_dir, args.out, cfg, cities, args.jobs)
    print(f"wrote {args.out} in {doc['runtime_s']} s")
    failed = False
    for cid, c in doc["cities"].items():
        rc = c["reproduction_check"]
        print(
            f"[{cid}] reproduction check vs results.json headline: match={rc.get('matches')} computed={rc['computed']}"
        )
        lt = c.get("legacy_temporal_check", {})
        print(
            f"[{cid}] legacy temporal holdout check: match={lt.get('matches')} computed={lt.get('computed')}"
        )
        failed |= rc.get("matches") is False
        for line in c["verdict"].get("recommendation", []):
            print(f"[{cid}] {line}")
    if failed:
        print("REPRODUCTION CHECK FAILED: cells differ from results.json headline", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
