"""Model evaluation (milestone M3): stronger baselines, spatial-block CV, calibration, verdict.

    python -m maunam.analysis.evaluation --data-dir data --out data/validation/evaluation.json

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

Pre-declared decision rules (RULES below) pick the best model per task and city; the verdict
block applies them mechanically.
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

from maunam.analysis import eval_core as ec
from maunam.analysis import eval_data as ed
from maunam.cities import CITIES

log = logging.getLogger("maunam.evaluation")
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
PACKAGES = ("numpy", "scipy", "scikit-learn", "pandas", "shapely", "pyproj", "maunam")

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
    f"{list(RIDGE_LAMBDAS)}. Roads and land use exist only in the Chennai snapshot",
    "lur_kriging": "LUR plus ordinary kriging of its training residuals (regression kriging)",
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
    "threshold_own_cell": "legacy baseline (track-based splits only): flag the held-out cell if "
    "its own training-period measurement exceeds limit + margin",
}

RULES = {
    "primary_scheme": "spatial_block_1000m (k-fold over 1 km blocks); others are sensitivity",
    "regression_best": (
        "Day level, primary scheme. Let m* be the model with the lowest RMSE. A model is 'not "
        "worse' than m* if the 95% paired-bootstrap CI of RMSE(model) − RMSE(m*) includes 0. "
        "Best = the simplest not-worse model (complexity order: global_mean < idw < nw < "
        "kriging < lur < lur_kriging < GP variants < gp_current); ties by RMSE."
    ),
    "classification_best": (
        "Day exceedance at +3 dB, primary scheme. Primary metric MCC (robust to the ~0.9 "
        "base rate; flag-all scores 0). Same tie rule as regression on the paired MCC "
        "difference; complexity order flag_all < own-cell threshold < thresholded regression "
        "(by regression complexity) < kde_exceed < hdbscan."
    ),
    "beats": (
        "Model A beats model B on a metric if the 95% paired-bootstrap CI of A − B lies "
        "entirely above 0 (below 0 for RMSE); 'worse' if entirely on the other side; "
        "otherwise 'not distinguishable'."
    ),
    "calibration": (
        "A predictive interval family is called calibrated at 90% if the 95% CI of its "
        "empirical 90% coverage contains 0.90."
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
    from maunam.ml import interpolate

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


def gp_models(
    train: CellSet, test: CellSet, wanted: frozenset[str], day_surface: Any | None
) -> dict[str, RegPred]:
    """GP family. gp_current is ml.interpolate.fit itself (or the identical surface that
    ml.pipeline.fit_surfaces already fitted for the HDBSCAN run in the same fold)."""
    from sklearn.gaussian_process import GaussianProcessRegressor

    from maunam.ml import interpolate

    out: dict[str, RegPred] = {}
    if len(train) < MIN_TRAIN_GP:
        return out
    a_tr, a_te = _alpha(train.n_tracks), _alpha(test.n_tracks)
    xy, txy = train.xy_km, test.xy_km
    if "gp_current" in wanted:
        surface = day_surface or interpolate.fit(
            interpolate.Observations.crowd(train.x_m, train.y_m, train.y, train.n_tracks),
            seed=GP_SEED,
        )
        mean, std = surface.predict(test.x_m, test.y_m)
        white = _white_level(surface.gp.kernel_)
        out["gp_current"] = RegPred(
            mean,
            {
                "deployed": std,
                "latent": np.sqrt(np.maximum(std**2 - white, 0.0)),
                "plus_alpha": np.sqrt(std**2 + a_te),
            },
            {"kernel": surface.kernel_repr, "white_db2": round(white, 3)},
        )
    if "gp_no_alpha" in wanted:
        prior = float(train.y.mean())
        gp = GaussianProcessRegressor(
            interpolate.default_kernel(), n_restarts_optimizer=2, random_state=GP_SEED
        )
        gp.fit(xy, train.y - prior)
        m, s = gp.predict(txy, return_std=True)
        white = _white_level(gp.kernel_)
        out["gp_no_alpha"] = RegPred(
            m + prior,
            {"deployed": s, "latent": np.sqrt(np.maximum(s**2 - white, 0.0))},
            {"kernel": str(gp.kernel_), "white_db2": round(white, 3)},
        )
    if "gp_no_white" in wanted:
        prior = float(np.average(train.y, weights=1.0 / a_tr))
        gp = GaussianProcessRegressor(
            interpolate.default_kernel().k1,  # C·Matérn: the production kernel minus WhiteKernel
            alpha=a_tr,
            n_restarts_optimizer=2,
            random_state=GP_SEED,
        )
        gp.fit(xy, train.y - prior)
        m, s = gp.predict(txy, return_std=True)
        out["gp_no_white"] = RegPred(
            m + prior,
            {"latent": s, "plus_alpha": np.sqrt(s**2 + a_te)},
            {"kernel": str(gp.kernel_)},
        )
    return out


# --- hotspots (production method) -------------------------------------------------------------


def hotspot_area(
    train_cells: pd.DataFrame, cell_m: float
) -> tuple[BaseGeometry, dict[str, Any], dict[str, Any]]:
    """(union of hotspot footprints, surfaces fitted on the way, info) — the steps of
    ml.validation._model, minus the database."""
    from maunam.ml import hotspots, pipeline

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
        try:
            preds.update(gp_models(train, test, wanted, day_surface))
        except (ValueError, np.linalg.LinAlgError) as exc:
            info["gp_failed"] = str(exc)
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
        if "threshold_own_cell" in cls_models:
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
        cls: dict[str, Any] = {
            "base_rate": ec.summarise(float(truth.mean()), (w @ truth) / w.sum(axis=1)),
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
) -> SchemeResult | None:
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
    block, reps = score(c, cfg.n_boot if n_boot is None else n_boot, cfg.seed)
    block["n_folds_scored"] = len(parts)
    block["folds"] = infos
    block["runtime_s"] = round(time.perf_counter() - t0, 1)
    return SchemeResult(block, reps, c)


# --- verdict ----------------------------------------------------------------------------------


def _cls_complexity(m: str) -> float:
    if m.startswith("thr_"):
        return 2 + REG_COMPLEXITY.get(m[4:], 9) / 10
    return CLS_COMPLEXITY_EXTRA.get(m, 9)


def regression_verdict(reps: dict[str, Any]) -> dict[str, Any]:
    point = {m: r["point"]["rmse"] for m, r in reps.items()}
    m_low = min(point, key=lambda m: (point[m], REG_COMPLEXITY.get(m, 9)))
    diffs = {m: paired(reps[m]["rmse"], reps[m_low]["rmse"], point[m], point[m_low]) for m in point}
    not_worse = [m for m in point if m == m_low or compare(diffs[m], False) != "worse"]
    best = min(not_worse, key=lambda m: (REG_COMPLEXITY.get(m, 9), point[m]))
    out: dict[str, Any] = {
        "lowest_rmse_model": m_low,
        "not_worse_than_lowest": sorted(not_worse, key=lambda m: REG_COMPLEXITY.get(m, 9)),
        "best": best,
        "rmse_minus_lowest": diffs,
    }
    for ref in ("gp_current", "global_mean"):
        if ref in reps and ref != best:
            d = paired(reps[ref]["rmse"], reps[best]["rmse"], point[ref], point[best])
            out[f"{ref}_minus_best_rmse"] = d
            out[f"best_vs_{ref}"] = compare(
                paired(reps[best]["rmse"], reps[ref]["rmse"], point[best], point[ref]), False
            )
    return out


def classification_verdict(reps: dict[str, Any]) -> dict[str, Any]:
    point = {m: r["point"]["mcc"] for m, r in reps.items()}
    m_high = max(point, key=lambda m: (point[m], -_cls_complexity(m)))
    not_worse = [
        m
        for m in point
        if m == m_high
        or compare(paired(reps[m]["mcc"], reps[m_high]["mcc"], point[m], point[m_high]), True)
        != "worse"
    ]
    best = min(not_worse, key=lambda m: (_cls_complexity(m), -point[m]))
    thr = [m for m in point if m.startswith("thr_")]
    best_thr = max(thr, key=lambda m: (point[m], -_cls_complexity(m))) if thr else None
    out: dict[str, Any] = {
        "highest_mcc_model": m_high,
        "not_worse_than_highest": sorted(not_worse, key=_cls_complexity),
        "best": best,
        "best_thresholded_regression": best_thr,
    }
    if "hdbscan" in reps:
        h = reps["hdbscan"]
        for ref in [r for r in ("flag_all", best_thr) if r]:
            o = reps[ref]
            block = {}
            for metric in ("f1", "mcc", "balanced_accuracy"):
                d = paired(h[metric], o[metric], h["point"][metric], o["point"][metric])
                block[metric] = {**d, "hdbscan_is": compare(d, True)}
            out[f"hdbscan_minus_{'flag_all' if ref == 'flag_all' else 'best_thresholded'}"] = block
    return out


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
        }
    valid = {k: v for k, v in rows.items() if v["crps_db"] is not None}
    best = min(valid, key=lambda k: valid[k]["crps_db"]) if valid else None
    return {"by_interval_family": rows, "lowest_crps": best}


def recommendation(city: str, v: dict[str, Any]) -> list[str]:
    """Plain sentences derived only from the verdict fields (no numbers typed by hand)."""
    out = []
    reg = v.get("regression_day")
    if reg:
        best = reg["best"]
        line = f"{city}: level surface — best by the pre-declared rule is '{best}'"
        if best != "gp_current" and "best_vs_gp_current" in reg:
            line += f"; current GP relative to it (RMSE): {_inv(reg['best_vs_gp_current'])}"
        if "best_vs_global_mean" in reg:
            line += f"; '{best}' relative to the global mean (RMSE): {reg['best_vs_global_mean']}"
        elif best == "global_mean":
            line += "; no spatial model is distinguishable from predicting the training mean"
        out.append(line + ".")
    cls = v.get("classification_day_3db")
    if cls:
        line = f"{city}: exceedance (+3 dB) — best by MCC rule is '{cls['best']}'"
        hf = cls.get("hdbscan_minus_flag_all")
        if hf:
            line += (
                f"; HDBSCAN vs flag-all: F1 {hf['f1']['hdbscan_is']}, MCC {hf['mcc']['hdbscan_is']}"
            )
        hb = cls.get("hdbscan_minus_best_thresholded")
        if hb:
            line += (
                f"; HDBSCAN vs best thresholded regression ('{cls['best_thresholded_regression']}'):"
                f" MCC {hb['mcc']['hdbscan_is']}, F1 {hb['f1']['hdbscan_is']}"
            )
        out.append(line + ".")
    cal = v.get("calibration_day")
    if cal:
        gp = cal["by_interval_family"].get("gp_current[deployed]")
        if gp:
            state = "calibrated" if gp["calibrated_at_90"] else "not calibrated"
            out.append(
                f"{city}: the deployed GP σ (the map's mask) is {state} at 90% "
                f"(lowest CRPS: '{cal['lowest_crps']}')."
            )
    return out


def _inv(word: str) -> str:
    return {"better": "worse", "worse": "better"}.get(word, word)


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
    from maunam.ml import baseline
    from maunam.ml.metrics import precision_recall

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
    best_reg: str,
    best_thr: str | None,
    cfg: Config,
) -> dict[str, Any]:
    """Primary scheme rerun on random subsets of whole tracks (point estimates per repeat)."""
    extra = [best_thr[4:]] if best_thr and best_thr.startswith("thr_") else []
    reg_models = tuple(dict.fromkeys(["global_mean", best_reg, "gp_current", *extra]))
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
            for m in [x for x in ("hdbscan", "flag_all", best_thr, "thr_gp_current") if x]:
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
        "models": {"regression": list(reg_models), "classification_margin_db": PRIMARY_MARGIN_DB},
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
    res = run_scheme("track", tf, "day", cov_table, all_reg, cls_track, cfg, cell_m)
    if res is not None:
        results["track_group_kfold"] = res
        schemes["track_group_kfold"] = {
            "kind": "track",
            "n_tracks": int(prepared["track"].nunique()),
            "day": res.block,
        }

    log.info("%s: temporal split", city_id)
    tmp = list(temporal_folds(prepared, ctx, "day"))
    res = run_scheme("temporal", tmp, "day", cov_table, all_reg, cls_track, cfg, cell_m)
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
        tag = f"{PRIMARY_MARGIN_DB:g}"
        if tag in p.reps["cls"]:
            verdict["classification_day_3db"] = classification_verdict(p.reps["cls"][tag])
        if "0" in p.reps["cls"]:
            verdict["classification_day_0db"] = classification_verdict(p.reps["cls"]["0"])
        verdict["calibration_day"] = calibration_verdict(p.block["calibration"])
        best = verdict["regression_day"]["best"]
        out["failure_cases"] = {
            "model": best,
            "scheme": primary,
            "worst_cells": failure_cases(p.collected, best, ctx),
        }
        if cfg.sparse_repeats > 0:
            log.info("%s: sparse-data degradation", city_id)
            out["sparse_data"] = sparse_curves(
                prepared,
                ctx,
                cov_table,
                best,
                (verdict.get("classification_day_3db") or {}).get("best_thresholded_regression"),
                cfg,
            )
    verdict["other_schemes"] = {
        name: {"regression_day_best": regression_verdict(r.reps["reg"])["best"]}
        | (
            {"classification_day_3db_best": classification_verdict(r.reps["cls"]["3"])["best"]}
            if "3" in r.reps["cls"]
            else {}
        )
        for name, r in results.items()
        if name != primary
    }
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
    sha = os.environ.get("MAUNAM_GIT_SHA") or os.environ.get("GITHUB_SHA")
    source = (
        "MAUNAM_GIT_SHA"
        if os.environ.get("MAUNAM_GIT_SHA")
        else ("GITHUB_SHA" if sha else "not set (MAUNAM_GIT_SHA / GITHUB_SHA)")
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
    hdb_beats_flag_all = []
    for cid, c in cities.items():
        v = c.get("verdict", {})
        reg = v.get("regression_day", {})
        cls = v.get("classification_day_3db", {})
        hf = cls.get("hdbscan_minus_flag_all", {})
        hb = cls.get("hdbscan_minus_best_thresholded", {})
        out["per_city"][cid] = {
            "best_level_model": reg.get("best"),
            "best_exceedance_model_3db": cls.get("best"),
            "hdbscan_vs_flag_all_f1": (hf.get("f1") or {}).get("hdbscan_is"),
            "hdbscan_vs_flag_all_mcc": (hf.get("mcc") or {}).get("hdbscan_is"),
            "hdbscan_vs_best_thresholded_mcc": (hb.get("mcc") or {}).get("hdbscan_is"),
        }
        hdb_beats_flag_all.append((hf.get("f1") or {}).get("hdbscan_is") == "better")
        out["recommendation"] += v.get("recommendation", [])
    out["hdbscan_beats_flag_all_on_f1_in_every_city"] = bool(hdb_beats_flag_all) and all(
        hdb_beats_flag_all
    )
    out["actions"] = actions(out["per_city"])
    return out


def actions(per_city: dict[str, dict[str, Any]]) -> list[str]:
    """What to keep and what to change, chosen by fixed conditions on the verdict fields."""
    if not per_city:
        return []
    rows = per_city.values()
    out = []
    hdb_adds = [
        r["hdbscan_vs_flag_all_mcc"] == "better"
        and r["hdbscan_vs_best_thresholded_mcc"] in ("better", "not distinguishable")
        for r in rows
    ]
    if not any(r["hdbscan_vs_flag_all_f1"] == "better" for r in rows):
        out.append(
            "Do not present HDBSCAN hotspots as a better exceedance detector than flagging every "
            "measured street: in no city do they beat flag-all on F1. Keep clusters as a "
            "ranking and communication layer (which contiguous loud areas to survey first), "
            "and report exceedance per cell."
        )
    if not all(hdb_adds):
        out.append(
            "Where HDBSCAN does not beat both flag-all and the best thresholded regression on "
            "MCC, use the thresholded level surface (or flag-all) for exceedance claims."
        )
    bests = {r["best_level_model"] for r in rows}
    if bests and "gp_current" not in bests:
        out.append(
            "The production GP is not the best level model by the pre-declared rule in any "
            f"city (best: {', '.join(sorted(b for b in bests if b))}); keep it only if its "
            "uncertainty output is needed and its calibration below is acceptable."
        )
    if "global_mean" in bests:
        out.append(
            "In at least one city no spatial model is distinguishable from the training mean "
            "under spatial-block CV: maps of unmeasured streets there are not supported by "
            "the data."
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
            "a constant predictor; AUPRC = step-wise average precision, only for models with a "
            "score; CRPS for a Gaussian predictive distribution",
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
    logging.getLogger("maunam.ml.pipeline").setLevel(logging.WARNING)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Maunam M3 model evaluation")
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
