"""Numerical building blocks of the model evaluation: grouping, baselines, kriging, metrics.

numpy/scipy only (no scikit-learn), so every function here is unit-tested on any machine.
Coordinates are kilometres unless a name says otherwise; levels are dB.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.optimize import least_squares
from scipy.spatial import cKDTree
from scipy.spatial.distance import cdist, pdist
from scipy.stats import norm

FloatArray = NDArray[np.float64]
BoolArray = NDArray[np.bool_]
NOMINAL_LEVELS = (0.5, 0.8, 0.9, 0.95)
PIT_BINS = 10
# Lag bins for the empirical semivariogram (km). Fine at short range, where data along walked
# routes are dense; capped at 5 km, beyond which few pairs share a route.
LAG_EDGES_KM = (0.0, 0.2, 0.4, 0.6, 0.8, 1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 4.0, 5.0)
RANGE_MIN_KM = 0.05
BOUND_RTOL = 1e-3  # a fitted parameter within 0.1% of its box width of a bound is "at the bound"


# --- grouping ---------------------------------------------------------------------------------


def block_ids(x_m: FloatArray, y_m: FloatArray, block_m: float) -> NDArray[np.str_]:
    """Square block of side `block_m` (metres, same UTM frame as the 150 m grid) per point."""
    bx = np.floor(np.asarray(x_m) / block_m).astype(np.int64)
    by = np.floor(np.asarray(y_m) / block_m).astype(np.int64)
    return np.array([f"{a}:{b}" for a, b in zip(bx, by, strict=True)], dtype=str)


def group_folds(
    groups: Sequence[str] | NDArray[np.str_],
    k: int,
    seed: int,
    sizes: dict[str, float] | None = None,
) -> NDArray[np.int64]:
    """Fold index (0..k-1) per element; every member of a group lands in the same fold.

    Groups are shuffled with `seed`, then placed largest-first into the currently lightest
    fold (ties: lowest fold index), so folds are balanced by size and reproducible. Size is
    the number of elements in the group unless `sizes` gives another weight (e.g. samples).
    """
    g = np.asarray(groups, dtype=str)
    uniq, inv, counts = np.unique(g, return_inverse=True, return_counts=True)
    k = max(1, min(k, len(uniq)))
    weight = np.array(
        [
            sizes[str(u)] if sizes is not None else float(c)
            for u, c in zip(uniq, counts, strict=True)
        ]
    )
    perm = np.random.default_rng(seed).permutation(len(uniq))
    order = perm[np.argsort(-weight[perm], kind="stable")]
    load = np.zeros(k)
    fold_of_group = np.zeros(len(uniq), dtype=np.int64)
    for gi in order:
        f = int(np.argmin(load))
        fold_of_group[gi] = f
        load[f] += weight[gi]
    return fold_of_group[inv]


# --- simple spatial predictors ----------------------------------------------------------------


def idw_predict(
    train_xy: FloatArray,
    y: FloatArray,
    test_xy: FloatArray,
    k: int = 8,
    power: float = 2.0,
    min_dist_km: float = 0.001,
) -> FloatArray:
    """Inverse-distance weighting over the k nearest training cells (no radius cap, so every
    held-out cell gets a prediction; distances floored at 1 m so a coincident cell dominates)."""
    k = min(k, len(y))
    dist, idx = cKDTree(train_xy).query(test_xy, k=k)
    dist = np.asarray(dist, dtype=float).reshape(len(test_xy), k)
    idx = np.asarray(idx, dtype=np.int64).reshape(len(test_xy), k)
    w = 1.0 / np.power(np.maximum(dist, min_dist_km), power)
    return np.asarray((w * y[idx]).sum(axis=1) / w.sum(axis=1), dtype=float)


def nw_predict(train_xy: FloatArray, y: FloatArray, test_xy: FloatArray, h_km: float) -> FloatArray:
    """Nadaraya–Watson kernel smoother with a Gaussian kernel of bandwidth `h_km`.

    Weights are normalised per test point before exponentiation (log-sum-exp), so far from all
    data the estimate tends to the nearest cells' values instead of underflowing to 0/0.
    """
    d2 = cdist(test_xy, train_xy, "sqeuclidean")
    logw = -d2 / (2.0 * h_km * h_km)
    logw -= logw.max(axis=1, keepdims=True)
    w = np.exp(logw)
    return np.asarray(w @ y / w.sum(axis=1), dtype=float)


def inner_cv_select(
    candidates: Sequence[float],
    groups: NDArray[np.str_],
    n: int,
    fit_predict: Callable[[NDArray[np.int64], NDArray[np.int64], float], FloatArray],
    target: FloatArray,
    k: int = 5,
    seed: int = 0,
) -> tuple[float, dict[str, float]]:
    """Pick the candidate with the lowest mean squared error under grouped k-fold CV of the
    training data only (ties → the earlier candidate). Returns (best, {candidate: MSE})."""
    folds = group_folds(groups, k, seed)
    scores: dict[str, float] = {}
    best, best_mse = candidates[0], np.inf
    if len(np.unique(folds)) < 2:
        return best, scores
    for cand in candidates:
        sq = np.zeros(n)
        for f in np.unique(folds):
            te = np.flatnonzero(folds == f)
            tr = np.flatnonzero(folds != f)
            sq[te] = (fit_predict(tr, te, cand) - target[te]) ** 2
        mse = float(sq.mean())
        scores[f"{cand:g}"] = mse
        if mse < best_mse - 1e-12:
            best, best_mse = cand, mse
    return best, scores


# --- variogram and ordinary kriging -----------------------------------------------------------


@dataclass(frozen=True)
class Variogram:
    """Exponential model γ(h) = nugget + psill·(1 − exp(−h / range_km)), h > 0."""

    nugget: float
    psill: float
    range_km: float
    fitted: bool = True
    # parameters that ended on a bound of the fit, e.g. ("nugget_lower", "range_upper")
    at_bound: tuple[str, ...] = ()

    def gamma(self, h: FloatArray) -> FloatArray:
        return np.asarray(
            self.nugget + self.psill * (1.0 - np.exp(-np.asarray(h) / self.range_km)), dtype=float
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "model": "exponential",
            "nugget_db2": round(self.nugget, 3),
            "partial_sill_db2": round(self.psill, 3),
            "range_km": round(self.range_km, 4),
            "practical_range_km": round(3.0 * self.range_km, 3),
            "fitted": self.fitted,
            "at_bound": list(self.at_bound),
        }


def empirical_variogram(
    xy: FloatArray, y: FloatArray, edges: Sequence[float] = LAG_EDGES_KM
) -> tuple[FloatArray, FloatArray, NDArray[np.int64]]:
    """(mean lag, semivariance, pair count) per non-empty lag bin."""
    d = pdist(xy)
    sv = 0.5 * pdist(y.reshape(-1, 1), "sqeuclidean")
    e = np.asarray(edges, dtype=float)
    keep = (d > 0) & (d <= e[-1])
    b = np.digitize(d[keep], e[1:-1], right=True)
    nb = len(e) - 1
    counts = np.bincount(b, minlength=nb)
    lag_sum = np.bincount(b, weights=d[keep], minlength=nb)
    sv_sum = np.bincount(b, weights=sv[keep], minlength=nb)
    ok = counts > 0
    return lag_sum[ok] / counts[ok], sv_sum[ok] / counts[ok], counts[ok].astype(np.int64)


def fit_variogram(
    lags: FloatArray, gamma: FloatArray, counts: NDArray[np.int64], variance: float
) -> Variogram:
    """Weighted least squares (weights √pairs) of the exponential model, bounded to
    nugget, sill ∈ [0, 2·var] and range ∈ [0.05 km, largest lag]: a range beyond the data's
    lags is not identified. Parameters that end on a bound are listed in `at_bound` (such a fit
    is a boundary solution, not an estimate). Falls back to pure nugget (no spatial structure)
    when there are fewer than 3 lag bins or the optimiser fails."""
    var = max(float(variance), 1e-6)
    if len(lags) < 3:
        return Variogram(var, 0.0, 1.0, fitted=False)
    w = np.sqrt(counts.astype(float))
    lower = np.array([0.0, 0.0, RANGE_MIN_KM])
    upper = np.array([2 * var, 2 * var, max(float(np.max(lags)), 2 * RANGE_MIN_KM)])

    def resid(p: FloatArray) -> FloatArray:
        return np.asarray(w * (p[0] + p[1] * (1.0 - np.exp(-lags / p[2])) - gamma), dtype=float)

    try:
        sol = least_squares(
            resid,
            x0=np.array([0.3 * var, 0.7 * var, float(np.clip(0.5, lower[2], upper[2]))]),
            bounds=(lower, upper),
        )
    except (ValueError, np.linalg.LinAlgError):
        return Variogram(var, 0.0, 1.0, fitted=False)
    if not sol.success:
        return Variogram(var, 0.0, 1.0, fitted=False)
    nugget, psill, rng = (float(v) for v in sol.x)
    tol = BOUND_RTOL * (upper - lower)
    hit = tuple(
        f"{name}_{side}"
        for name, x, lo, hi, t in zip(
            ("nugget", "psill", "range"), sol.x, lower, upper, tol, strict=True
        )
        for side, on in (("lower", x <= lo + t), ("upper", x >= hi - t))
        if on
    )
    return Variogram(nugget, psill, rng, at_bound=hit)


def ordinary_kriging(
    train_xy: FloatArray, y: FloatArray, test_xy: FloatArray, vg: Variogram
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Ordinary kriging in covariance form, nugget treated as measurement error.

    Returns (mean, variance of the latent level, variance of a new measured cell value =
    latent + nugget). The data covariance carries the nugget on its diagonal; the
    test–data covariance does not, so a test cell that coincides with a training cell is
    smoothed, not copied.
    """
    n = len(y)
    nugget = max(vg.nugget, 1e-6)
    cov_d = vg.psill * np.exp(-cdist(train_xy, train_xy) / vg.range_km) + nugget * np.eye(n)
    c0 = vg.psill * np.exp(-cdist(train_xy, test_xy) / vg.range_km)
    a = np.zeros((n + 1, n + 1))
    a[:n, :n] = cov_d
    a[:n, n] = 1.0
    a[n, :n] = 1.0
    rhs = np.vstack([c0, np.ones((1, c0.shape[1]))])
    sol = np.linalg.solve(a, rhs)
    lam, mu = sol[:n], sol[n]
    mean = lam.T @ y
    var_latent = np.maximum(vg.psill - np.sum(lam * c0, axis=0) - mu, 0.0)
    return (
        np.asarray(mean, dtype=float),
        np.asarray(var_latent, dtype=float),
        np.asarray(var_latent + nugget, dtype=float),
    )


def fit_kriging_params(xy: FloatArray, y: FloatArray) -> Variogram:
    lags, gam, cnt = empirical_variogram(xy, y)
    return fit_variogram(lags, gam, cnt, float(np.var(y, ddof=1)) if len(y) > 1 else 1.0)


# --- ridge land-use regression ----------------------------------------------------------------


@dataclass(frozen=True)
class RidgeModel:
    keep: BoolArray
    mean: FloatArray
    scale: FloatArray
    coef: FloatArray
    intercept: float
    sigma2: float
    a_inv: FloatArray
    coef_cov: FloatArray  # Cov(coef) / σ² = A⁻¹ZᵀZA⁻¹, A = ZᵀZ + λI
    n: int
    lam: float


def fit_ridge(x: FloatArray, y: FloatArray, lam: float) -> RidgeModel:
    """Ridge on standardised predictors with an unpenalised intercept. Residual variance uses
    the effective degrees of freedom (1 + trace of the ridge hat matrix). The coefficient
    covariance is the exact ridge sandwich σ²·A⁻¹ZᵀZA⁻¹ (bias from shrinkage not included)."""
    x = np.asarray(x, dtype=float).reshape(len(y), -1)
    sd = x.std(axis=0) if x.shape[1] else np.zeros(0)
    keep = sd > 1e-9
    mu = x.mean(axis=0)[keep] if x.shape[1] else np.zeros(0)
    scale = sd[keep]
    z = (x[:, keep] - mu) / scale if keep.any() else np.zeros((len(y), 0))
    ybar = float(y.mean())
    p = z.shape[1]
    a_inv = np.linalg.inv(z.T @ z + lam * np.eye(p)) if p else np.zeros((0, 0))
    coef_cov = a_inv @ (z.T @ z) @ a_inv if p else np.zeros((0, 0))
    coef = a_inv @ z.T @ (y - ybar) if p else np.zeros(0)
    fitted = ybar + z @ coef
    df = 1.0 + (float(np.trace(z @ a_inv @ z.T)) if p else 0.0)
    rss = float(np.sum((y - fitted) ** 2))
    sigma2 = rss / max(len(y) - df, 1.0)
    return RidgeModel(keep, mu, scale, coef, ybar, sigma2, a_inv, coef_cov, len(y), lam)


def predict_ridge(m: RidgeModel, x: FloatArray) -> tuple[FloatArray, FloatArray]:
    """(mean, predictive variance of a new measured cell): σ²·(1 + 1/n + zᵀA⁻¹ZᵀZA⁻¹z).

    1 = new residual, 1/n = intercept (the training mean; independent of the coefficients
    because Z is centred), last term = ridge coefficient variance at z."""
    x = np.asarray(x, dtype=float).reshape(len(x), -1)
    if not m.keep.any():
        return np.full(len(x), m.intercept), np.full(len(x), m.sigma2 * (1 + 1 / m.n))
    z = (x[:, m.keep] - m.mean) / m.scale
    lev = np.einsum("ij,jk,ik->i", z, m.coef_cov, z)
    return m.intercept + z @ m.coef, m.sigma2 * (1.0 + 1.0 / m.n + lev)


# --- metrics (weighted, vectorised over bootstrap replicates) ---------------------------------


def _2d(w: FloatArray | None, n: int) -> FloatArray:
    if w is None:
        return np.ones((1, n))
    w = np.asarray(w, dtype=float)
    return w.reshape(1, n) if w.ndim == 1 else w


def regression_metrics(
    pred: FloatArray, obs: FloatArray, w: FloatArray | None = None
) -> dict[str, FloatArray]:
    """RMSE, MAE and bias (mean of prediction − observation) per row of weights `w`."""
    e = np.asarray(pred, dtype=float) - np.asarray(obs, dtype=float)
    ww = _2d(w, len(e))
    tot = ww.sum(axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return {
            "rmse": np.sqrt(ww @ (e * e) / tot),
            "mae": ww @ np.abs(e) / tot,
            "bias": ww @ e / tot,
        }


def classification_metrics(
    pred: BoolArray, truth: BoolArray, w: FloatArray | None = None
) -> dict[str, FloatArray]:
    """Precision, recall, F1, balanced accuracy, MCC and base rate per row of weights.

    Undefined values are NaN (precision with no predicted positives, recall with no actual
    positives, balanced accuracy when either class is absent). MCC is NaN when the truth has a
    single class (tn + fp = 0 or tp + fn = 0: no model can be told apart from a constant), and
    0 when only the prediction is constant (both classes present), the usual convention.
    """
    p = np.asarray(pred, dtype=bool)
    t = np.asarray(truth, dtype=bool)
    ww = _2d(w, len(t))
    tp = ww @ (p & t).astype(float)
    fp = ww @ (p & ~t).astype(float)
    fn = ww @ (~p & t).astype(float)
    tn = ww @ (~p & ~t).astype(float)
    with np.errstate(invalid="ignore", divide="ignore"):
        precision = np.where(tp + fp > 0, tp / (tp + fp), np.nan)
        recall = np.where(tp + fn > 0, tp / (tp + fn), np.nan)
        tnr = np.where(tn + fp > 0, tn / (tn + fp), np.nan)
        f1 = np.where(2 * tp + fp + fn > 0, 2 * tp / (2 * tp + fp + fn), np.nan)
        denom = np.sqrt((tp + fp) * (tp + fn) * (tn + fp) * (tn + fn))
        mcc = np.where(denom > 0, (tp * tn - fp * fn) / np.where(denom > 0, denom, 1.0), 0.0)
        mcc = np.where((tn + fp > 0) & (tp + fn > 0), mcc, np.nan)
        base = (tp + fn) / (tp + fp + fn + tn)
    return {
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "balanced_accuracy": (recall + tnr) / 2.0,
        "mcc": mcc,
        "base_rate": base,
    }


def average_precision(score: FloatArray, truth: BoolArray, w: FloatArray | None = None) -> float:
    """Area under the precision–recall curve as the step sum Σ (R_k − R_{k−1})·P_k over
    distinct score thresholds (the definition scikit-learn uses). NaN without positives."""
    s = np.asarray(score, dtype=float)
    t = np.asarray(truth, dtype=bool)
    ww = np.ones(len(t)) if w is None else np.asarray(w, dtype=float)
    pos = float(ww[t].sum())
    if pos <= 0:
        return float("nan")
    order = np.argsort(-s, kind="stable")
    s, t, ww = s[order], t[order], ww[order]
    tp = np.cumsum(ww * t)
    fp = np.cumsum(ww * ~t)
    last = np.r_[np.flatnonzero(np.diff(s) != 0), len(s) - 1]  # end of each tie group
    tp, fp = tp[last], fp[last]
    with np.errstate(invalid="ignore", divide="ignore"):
        prec = np.where(tp + fp > 0, tp / (tp + fp), 0.0)
    rec = tp / pos
    return float(np.sum(np.diff(np.r_[0.0, rec]) * prec))


def bootstrap_weights(groups: NDArray[np.str_], n_boot: int, seed: int) -> FloatArray:
    """(n_boot, n) weights: each row counts how often each element's group was drawn when the
    groups are resampled with replacement. Same groups + seed → same rows (paired tests)."""
    uniq, inv = np.unique(np.asarray(groups, dtype=str), return_inverse=True)
    rng = np.random.default_rng(seed)
    draws = rng.integers(0, len(uniq), size=(n_boot, len(uniq)))
    counts = np.zeros((n_boot, len(uniq)))
    np.add.at(counts, (np.repeat(np.arange(n_boot), len(uniq)), draws.ravel()), 1.0)
    return counts[:, inv]


def summarise(point: float, reps: FloatArray, digits: int = 3) -> dict[str, Any]:
    """{"value", "ci95": [2.5th, 97.5th percentile of replicates], "n_reps"} — NaN → None."""
    r = np.asarray(reps, dtype=float)
    r = r[np.isfinite(r)]
    ci: list[float | None] = [None, None]
    if len(r):
        ci = [rnd(float(np.percentile(r, 2.5)), digits), rnd(float(np.percentile(r, 97.5)), digits)]
    return {
        "value": rnd(point, digits),
        "ci95": ci,
        "n_reps": len(r),
    }


def rnd(x: float | None, digits: int = 3) -> float | None:
    if x is None or not np.isfinite(x):
        return None
    return round(float(x), digits)


# --- calibration ------------------------------------------------------------------------------


def crps_gaussian(obs: FloatArray, mu: FloatArray, sd: FloatArray) -> FloatArray:
    """Continuous ranked probability score of N(mu, sd²) at obs (closed form)."""
    s = np.maximum(np.asarray(sd, dtype=float), 1e-9)
    z = (np.asarray(obs) - np.asarray(mu)) / s
    return np.asarray(
        s * (z * (2 * norm.cdf(z) - 1) + 2 * norm.pdf(z) - 1 / np.sqrt(np.pi)), dtype=float
    )


def calibration(
    obs: FloatArray,
    mu: FloatArray,
    sd: FloatArray,
    w: FloatArray | None = None,
    levels: Sequence[float] = NOMINAL_LEVELS,
) -> dict[str, Any]:
    """Empirical coverage and mean width of central Gaussian intervals, PIT histogram counts
    (10 equal bins), mean CRPS and mean predictive sd, per row of weights."""
    o, m = np.asarray(obs, dtype=float), np.asarray(mu, dtype=float)
    s = np.maximum(np.asarray(sd, dtype=float), 1e-9)
    ww = _2d(w, len(o))
    tot = ww.sum(axis=1)
    z = np.abs(o - m) / s
    out: dict[str, Any] = {"coverage": {}, "width_db": {}}
    for lev in levels:
        q = float(norm.ppf(0.5 + lev / 2))
        out["coverage"][f"{lev:g}"] = ww @ (z <= q).astype(float) / tot
        out["width_db"][f"{lev:g}"] = ww @ (2 * q * s) / tot
    pit = norm.cdf((o - m) / s)
    bins = np.minimum((pit * PIT_BINS).astype(int), PIT_BINS - 1)
    out["pit_counts"] = [int(c) for c in np.bincount(bins, minlength=PIT_BINS)]
    out["crps"] = ww @ crps_gaussian(o, m, s) / tot
    out["mean_sd_db"] = ww @ s / tot
    return out
