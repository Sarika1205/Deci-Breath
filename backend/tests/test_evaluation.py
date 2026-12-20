"""decibreath.analysis (M3 evaluation): pure tests with known answers, no database.

Everything except the last test runs without scikit-learn; the last one runs the real
evaluation end to end on Chennai in quick mode and is skipped where scikit-learn cannot load.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from decibreath.analysis import eval_core as ec
from decibreath.analysis import eval_data as ed
from decibreath.analysis import evaluation as ev
from decibreath.cities import CITIES

REPO = Path(__file__).resolve().parents[2]
DATA = REPO / "data"


# --- grouping ---------------------------------------------------------------------------------


def test_block_ids_floor_to_squares() -> None:
    x = np.array([0.0, 999.9, 1000.0, -0.1, 2500.0])
    y = np.array([0.0, 999.9, 0.0, 0.0, 1999.0])
    assert ec.block_ids(x, y, 1000.0).tolist() == ["0:0", "0:0", "1:0", "-1:0", "2:1"]
    assert ec.block_ids(x, y, 500.0).tolist() == ["0:0", "1:1", "2:0", "-1:0", "5:3"]


def test_group_folds_keeps_groups_together_and_balances() -> None:
    groups = np.array([f"g{i % 7}" for i in range(70)])  # 7 groups of 10
    folds = ec.group_folds(groups, 3, seed=1)
    for g in np.unique(groups):
        assert len(set(folds[groups == g].tolist())) == 1
    sizes = np.bincount(folds)
    assert sizes.tolist() == sorted(sizes.tolist(), reverse=True) or sizes.max() - sizes.min() <= 10
    assert sizes.max() - sizes.min() <= 10
    assert np.array_equal(folds, ec.group_folds(groups, 3, seed=1))  # deterministic
    assert set(ec.group_folds(groups, 50, seed=1).tolist()) == set(range(7))  # k capped


def test_group_folds_uses_size_weights() -> None:
    groups = np.array(["big", "a", "b", "c"])
    folds = ec.group_folds(groups, 2, seed=0, sizes={"big": 10, "a": 1, "b": 1, "c": 1})
    assert folds[0] != folds[1] == folds[2] == folds[3]


# --- predictors -------------------------------------------------------------------------------


def test_idw_known_weights_and_coincident_point() -> None:
    xy = np.array([[0.0, 0.0], [2.0, 0.0]])
    y = np.array([10.0, 20.0])
    # at x = 0.5: distances 0.5 and 1.5 → weights 4 and 4/9 → (40 + 80/9) / (40/9)
    pred = ec.idw_predict(xy, y, np.array([[0.5, 0.0]]), k=2, power=2)
    assert pred[0] == pytest.approx((4 * 10 + 4 / 9 * 20) / (4 + 4 / 9))
    assert ec.idw_predict(xy, y, np.array([[2.0, 0.0]]), k=2)[0] == pytest.approx(20, abs=1e-4)
    # k larger than the training set is capped
    assert ec.idw_predict(xy, y, np.array([[1.0, 0.0]]), k=8)[0] == pytest.approx(15)


def test_nadaraya_watson_limits() -> None:
    xy = np.array([[0.0, 0.0], [1.0, 0.0], [5.0, 0.0]])
    y = np.array([50.0, 60.0, 90.0])
    assert ec.nw_predict(xy, y, np.array([[2.5, 0.0]]), h_km=1e4)[0] == pytest.approx(y.mean())
    assert ec.nw_predict(xy, y, np.array([[0.0, 0.0]]), h_km=0.01)[0] == pytest.approx(50)
    # far from all data the estimate tends to the nearest cell instead of 0/0
    assert ec.nw_predict(xy, y, np.array([[100.0, 0.0]]), h_km=0.1)[0] == pytest.approx(90)


def test_inner_cv_select_picks_lowest_error() -> None:
    n = 40
    groups = np.array([f"b{i // 4}" for i in range(n)])
    target = np.zeros(n)

    def fit_predict(tr: np.ndarray, te: np.ndarray, c: float) -> np.ndarray:
        return np.full(len(te), c)

    best, scores = ec.inner_cv_select([3.0, -0.5, 1.0], groups, n, fit_predict, target)
    assert best == -0.5
    assert scores["-0.5"] == pytest.approx(0.25)


# --- variogram and kriging --------------------------------------------------------------------


def test_empirical_variogram_on_a_line() -> None:
    xy = np.array([[0.0, 0.0], [0.1, 0.0], [0.3, 0.0]])
    y = np.array([0.0, 2.0, 4.0])
    lags, gam, cnt = ec.empirical_variogram(xy, y, edges=(0.0, 0.15, 0.25, 0.35))
    # pairs: 0.1 km (½·4 = 2), 0.2 km (½·4 = 2), 0.3 km (½·16 = 8)
    assert cnt.tolist() == [1, 1, 1]
    assert lags == pytest.approx([0.1, 0.2, 0.3])
    assert gam == pytest.approx([2.0, 2.0, 8.0])


def test_fit_variogram_recovers_exponential_model() -> None:
    truth = ec.Variogram(nugget=5.0, psill=40.0, range_km=0.6)
    lags = np.linspace(0.1, 4.0, 20)
    vg = ec.fit_variogram(lags, truth.gamma(lags), np.full(20, 100), variance=45.0)
    assert vg.fitted
    assert vg.nugget == pytest.approx(5.0, abs=0.05)
    assert vg.psill == pytest.approx(40.0, rel=0.01)
    assert vg.range_km == pytest.approx(0.6, rel=0.01)
    assert vg.at_bound == ()
    assert vg.as_dict()["at_bound"] == []
    assert not ec.fit_variogram(lags[:2], truth.gamma(lags[:2]), np.ones(2, int), 45.0).fitted


def test_fit_variogram_flags_bounds_and_caps_range_at_largest_lag() -> None:
    lags = np.linspace(0.1, 1.0, 10)
    # no nugget, and a range far beyond the data's lags: both end on a bound
    truth = ec.Variogram(nugget=0.0, psill=40.0, range_km=8.0)
    vg = ec.fit_variogram(lags, truth.gamma(lags), np.full(10, 100), variance=45.0)
    assert vg.range_km <= 1.0 + 1e-9
    assert "range_upper" in vg.at_bound
    assert "nugget_lower" in vg.at_bound
    assert vg.as_dict()["at_bound"] == list(vg.at_bound)


def test_ordinary_kriging_properties() -> None:
    rng = np.random.default_rng(0)
    xy = rng.uniform(0, 3, size=(30, 2))
    vg = ec.Variogram(nugget=4.0, psill=30.0, range_km=0.5)
    # weights sum to one → a constant field is reproduced exactly everywhere
    mean, vl, vo = ec.ordinary_kriging(xy, np.full(30, 70.0), rng.uniform(0, 3, (5, 2)), vg)
    assert mean == pytest.approx(np.full(5, 70.0))
    assert vo == pytest.approx(vl + 4.0)
    assert (vl >= 0).all()
    # far from every datum: mean → the (GLS) mean, latent variance → sill + mean uncertainty
    y = rng.normal(60, 5, 30)
    far_mean, far_vl, _ = ec.ordinary_kriging(xy, y, np.array([[500.0, 500.0]]), vg)
    assert far_vl[0] > 30.0
    assert min(y) < far_mean[0] < max(y)
    # pure nugget: OK reduces to the sample mean with variance nugget / n
    flat = ec.Variogram(nugget=9.0, psill=0.0, range_km=1.0)
    m0, vl0, vo0 = ec.ordinary_kriging(xy, y, xy[:2], flat)
    assert m0 == pytest.approx(np.full(2, y.mean()))
    assert vl0 == pytest.approx(np.full(2, 9.0 / 30))
    assert vo0 == pytest.approx(np.full(2, 9.0 / 30 + 9.0))


# --- land-use regression ----------------------------------------------------------------------


def test_ridge_recovers_linear_model_and_drops_constant_columns() -> None:
    rng = np.random.default_rng(1)
    x = np.column_stack([rng.normal(size=200), rng.normal(size=200), np.ones(200)])
    y = 60 + 3 * x[:, 0] - 2 * x[:, 1] + rng.normal(0, 0.1, 200)
    m = ec.fit_ridge(x, y, lam=1e-6)
    assert m.keep.tolist() == [True, True, False]
    mean, var = ec.predict_ridge(m, np.array([[1.0, 1.0, 1.0]]))
    assert mean[0] == pytest.approx(61.0, abs=0.05)
    assert m.sigma2 == pytest.approx(0.01, rel=0.3)
    assert var[0] > m.sigma2
    # exact ridge predictive variance: σ²·(1 + 1/n + zᵀA⁻¹ZᵀZA⁻¹z)
    lam = 50.0
    r = ec.fit_ridge(x, y, lam)
    z_tr = (x[:, r.keep] - r.mean) / r.scale
    a_inv = np.linalg.inv(z_tr.T @ z_tr + lam * np.eye(2))
    z0 = (np.array([[2.0, -1.0, 1.0]])[:, r.keep] - r.mean) / r.scale
    expected = r.sigma2 * (1 + 1 / 200 + (z0 @ a_inv @ z_tr.T @ z_tr @ a_inv @ z0.T).item())
    assert ec.predict_ridge(r, np.array([[2.0, -1.0, 1.0]]))[1][0] == pytest.approx(expected)
    # the sandwich is smaller than the old A⁻¹ leverage term whenever λ > 0
    old = r.sigma2 * (1 + 1 / 200 + (z0 @ a_inv @ z0.T).item())
    assert expected < old
    # heavy shrinkage → the intercept (training mean)
    big = ec.fit_ridge(x, y, lam=1e9)
    assert ec.predict_ridge(big, x[:3])[0] == pytest.approx(np.full(3, y.mean()), abs=1e-3)


# --- metrics ----------------------------------------------------------------------------------


def test_regression_metrics_known_values_and_weights() -> None:
    pred = np.array([1.0, 2.0, 3.0])
    obs = np.array([1.0, 0.0, 6.0])
    m = ec.regression_metrics(pred, obs)
    assert m["rmse"][0] == pytest.approx(np.sqrt((0 + 4 + 9) / 3))
    assert m["mae"][0] == pytest.approx(5 / 3)
    assert m["bias"][0] == pytest.approx((0 + 2 - 3) / 3)
    w = np.array([[0.0, 2.0, 0.0], [1.0, 1.0, 1.0]])
    mw = ec.regression_metrics(pred, obs, w)
    assert mw["rmse"].tolist() == pytest.approx([2.0, np.sqrt(13 / 3)])


def test_classification_metrics_known_confusion() -> None:
    truth = np.array([1, 1, 1, 1, 0, 0, 0, 0, 0, 0], bool)
    pred = np.array([1, 1, 1, 0, 1, 0, 0, 0, 0, 0], bool)  # tp 3, fn 1, fp 1, tn 5
    m = {k: float(v[0]) for k, v in ec.classification_metrics(pred, truth).items()}
    assert m["precision"] == pytest.approx(0.75)
    assert m["recall"] == pytest.approx(0.75)
    assert m["f1"] == pytest.approx(0.75)
    assert m["balanced_accuracy"] == pytest.approx((0.75 + 5 / 6) / 2)
    assert m["mcc"] == pytest.approx((3 * 5 - 1 * 1) / np.sqrt(4 * 4 * 6 * 6))
    assert m["base_rate"] == pytest.approx(0.4)


def test_flag_all_and_flag_none_conventions() -> None:
    truth = np.array([1, 1, 1, 0], bool)
    flag_all = {
        k: float(v[0]) for k, v in ec.classification_metrics(np.ones(4, bool), truth).items()
    }
    assert flag_all["precision"] == pytest.approx(0.75)
    assert flag_all["f1"] == pytest.approx(2 * 0.75 / 1.75)  # = 2b / (1 + b)
    assert flag_all["mcc"] == 0.0
    assert flag_all["balanced_accuracy"] == pytest.approx(0.5)
    none = ec.classification_metrics(np.zeros(4, bool), truth)
    assert np.isnan(none["precision"][0])
    assert none["recall"][0] == 0.0


def test_average_precision_matches_reference_example() -> None:
    # scikit-learn's documented example: average_precision_score → 0.8333…
    truth = np.array([0, 0, 1, 1], bool)
    score = np.array([0.1, 0.4, 0.35, 0.8])
    assert ec.average_precision(score, truth) == pytest.approx(0.8333333)
    assert ec.average_precision(np.array([3.0, 2.0, 1.0]), np.array([1, 1, 0], bool)) == 1.0
    assert np.isnan(ec.average_precision(score, np.zeros(4, bool)))
    # ties form one threshold: all-equal scores give the base rate
    assert ec.average_precision(np.ones(4), truth) == pytest.approx(0.5)
    # integer weights equal repetition
    w = np.array([2.0, 1.0, 1.0, 3.0])
    rep = np.repeat(np.arange(4), w.astype(int))
    assert ec.average_precision(score, truth, w) == pytest.approx(
        ec.average_precision(score[rep], truth[rep])
    )


def test_bootstrap_weights_resample_whole_groups() -> None:
    groups = np.array(["a", "a", "b", "c", "c", "c"])
    w = ec.bootstrap_weights(groups, 200, seed=3)
    assert w.shape == (200, 6)
    assert np.array_equal(w[:, 0], w[:, 1])
    assert np.array_equal(w[:, 3], w[:, 5])
    # three groups drawn per replicate
    draws = w[:, 0] + w[:, 2] + w[:, 3]
    assert (draws == 3).all()
    assert np.array_equal(w, ec.bootstrap_weights(groups, 200, seed=3))


def test_summarise_percentile_ci_and_nan_handling() -> None:
    s = ec.summarise(0.5, np.r_[np.arange(101) / 100, np.nan])
    assert s["value"] == 0.5
    assert s["ci95"] == [0.025, 0.975]
    assert s["n_reps"] == 101
    assert ec.summarise(float("nan"), np.array([np.nan])) == {
        "value": None,
        "ci95": [None, None],
        "n_reps": 0,
    }


# --- calibration ------------------------------------------------------------------------------


def test_calibration_coverage_pit_and_crps() -> None:
    rng = np.random.default_rng(7)
    obs = rng.normal(0, 2, 20000)
    cal = ec.calibration(obs, np.zeros_like(obs), np.full_like(obs, 2.0))
    for lev in ("0.5", "0.8", "0.9", "0.95"):
        assert cal["coverage"][lev][0] == pytest.approx(float(lev), abs=0.01)
    assert cal["width_db"]["0.95"][0] == pytest.approx(2 * 1.959964 * 2.0)
    assert sum(cal["pit_counts"]) == 20000
    assert max(cal["pit_counts"]) - min(cal["pit_counts"]) < 300  # flat PIT
    # CRPS of N(0, σ²) at its mean: σ·(2φ(0) − 1/√π)
    at_mean = ec.crps_gaussian(np.zeros(1), np.zeros(1), np.full(1, 2.0))[0]
    assert at_mean == pytest.approx(2 * (2 / np.sqrt(2 * np.pi) - 1 / np.sqrt(np.pi)))
    # intervals that are too narrow under-cover
    narrow = ec.calibration(obs, np.zeros_like(obs), np.full_like(obs, 1.0))
    assert narrow["coverage"]["0.9"][0] < 0.7


# --- verdict rules ----------------------------------------------------------------------------


def _reps(values: dict[str, float], spread: float = 0.01, key: str = "rmse") -> dict:
    rng = np.random.default_rng(0)
    noise = rng.normal(0, spread, 500)
    return {m: {key: v + noise, "point": {key: v}} for m, v in values.items()}


def test_regression_verdict_selects_simplest_not_worse_and_reports_lowest() -> None:
    reps = _reps({"global_mean": 10.0, "idw": 8.0, "kriging": 8.0, "gp_current": 7.99})
    # shared replicate noise → paired differences are exact: gp is lower by 0.01 only
    reps["idw"]["rmse"] = reps["idw"]["rmse"] + np.random.default_rng(1).normal(0, 0.05, 500)
    v = ev.regression_verdict(reps)
    assert "best" not in v
    assert v["lowest_rmse_model"] == "gp_current"
    assert v["lowest_rmse"]["value"] == pytest.approx(7.99)
    assert v["lowest_rmse"]["ci95"][0] is not None
    assert v["simplest_not_worse"] == "idw"
    assert v["simplest_not_worse_rmse"]["value"] == pytest.approx(8.0)
    assert "global_mean" not in v["not_shown_worse_than_lowest"]
    # every model is compared with the training mean explicitly
    assert set(v["rmse_minus_global_mean"]) == {"idw", "kriging", "gp_current"}
    assert v["better_than_global_mean"] == ["idw", "kriging", "gp_current"]
    assert v["gp_current_vs_lowest"] == "not distinguishable"  # it is the lowest itself
    line = ev.recommendation("X", {"regression_day": v})[0]
    assert "lowest RMSE 'gp_current' 7.99" in line
    assert "simplest model not shown worse than it" in line and "'idw' 8.00" in line
    assert "lower RMSE than the training mean" in line
    assert "distinguishable from the training mean" not in line


def test_no_spatial_model_sentence_only_when_none_is_better_than_mean() -> None:
    rng = np.random.default_rng(2)
    reps = {
        m: {"rmse": v + rng.normal(0, 0.5, 500), "point": {"rmse": v}}
        for m, v in {"global_mean": 8.0, "idw": 7.9, "gp_current": 8.1}.items()
    }
    v = ev.regression_verdict(reps)
    assert v["simplest_not_worse"] == "global_mean"
    assert v["lowest_rmse_model"] == "idw"
    assert v["better_than_global_mean"] == []
    line = ev.recommendation("X", {"regression_day": v})[0]
    assert "no spatial model is distinguishable from the training mean" in line
    assert "lowest RMSE 'idw'" in line  # the lowest-RMSE model is always shown with its CI
    row = {"name": "X", "level_simplest_not_worse": "global_mean", "level_lowest_rmse": "idw"}
    acts = ev.actions({"x": {**row, "level_better_than_global_mean": []}})
    assert any("do not show that the level map predicts unmeasured streets" in a for a in acts)
    assert not any("not supported" in a for a in acts)
    # global_mean selected, but some model is better than the mean → no such sentence
    acts = ev.actions({"x": {**row, "level_better_than_global_mean": ["idw"]}})
    assert not any("unmeasured streets" in a for a in acts)


def _cls_reps(spec: dict[str, tuple[float, float]], n: int = 300) -> dict:
    rng = np.random.default_rng(0)
    reps = {}
    for m, (f1, mcc) in spec.items():
        reps[m] = {
            "f1": f1 + rng.normal(0, 0.01, n),
            "mcc": mcc + rng.normal(0, 0.01, n),
            "balanced_accuracy": 0.5 + mcc / 2 + rng.normal(0, 0.01, n),
            "point": {"f1": f1, "mcc": mcc, "balanced_accuracy": 0.5 + mcc / 2},
        }
    return reps


ENOUGH = {"n_negative": 40, "n_groups_with_negative": 12, "n_positive": 400}


def test_classification_verdict_uses_predeclared_comparators() -> None:
    reps = _cls_reps(
        {
            "flag_all": (0.95, 0.0),
            "thr_idw": (0.9, 0.3),  # highest MCC on the held-out cells: post hoc only
            "thr_gp_current": (0.93, 0.04),
            "thr_global_mean": (0.95, 0.0),
            "hdbscan": (0.3, 0.05),
        }
    )
    v = ev.classification_verdict(reps, ENOUGH, "global_mean")
    assert v["simplest_not_worse"] == "thr_idw"
    assert v["highest_mcc_model"] == "thr_idw"
    assert v["hdbscan_minus_flag_all"]["f1"]["hdbscan_is"] == "worse"
    assert v["hdbscan_minus_flag_all"]["mcc"]["hdbscan_is"] == "better"
    assert v["hdbscan_minus_thr_gp_current"]["comparator"] == "thr_gp_current"
    assert v["hdbscan_minus_thr_gp_current"]["mcc"]["hdbscan_is"] == "not distinguishable"
    # the thresholded comparator is fixed by the regression rule, not chosen by MCC
    assert v["hdbscan_minus_thr_level_selected"]["comparator"] == "thr_global_mean"
    assert v["hdbscan_minus_thr_level_selected"]["mcc"]["hdbscan_is"] == "better"
    post = v["post_hoc_max_mcc_thresholded"]
    assert post["model"] == "thr_idw" and "post hoc, descriptive" in post["label"]
    assert post["hdbscan_minus"]["mcc"]["hdbscan_is"] == "worse"
    assert "best_thresholded_regression" not in v and "hdbscan_minus_best_thresholded" not in v
    line = ev.recommendation("X", {"classification_day_3db": v})[0]
    assert "40 held-out cells below limit + 3 dB in 12 bootstrap groups" in line
    assert "thresholded deployed GP: MCC not distinguishable" in line
    assert "('thr_global_mean'): MCC better" in line
    assert "thr_idw'): MCC" not in line
    row = {
        "name": "X",
        "exceedance_insufficient_negatives": False,
        "hdbscan_vs_flag_all_f1": "worse",
        "hdbscan_vs_flag_all_mcc": "better",
        "hdbscan_vs_thr_gp_current_mcc": "not distinguishable",
        "hdbscan_vs_thr_level_selected_mcc": "better",
        "level_simplest_not_worse": "idw",
        "level_lowest_rmse": "gp_current",
        "level_better_than_global_mean": ["idw"],
    }
    acts = ev.actions({"x": row})
    assert any("Do not present HDBSCAN" in a for a in acts)
    assert not any("HDBSCAN does not beat flag-all on MCC" in a for a in acts)
    assert any("production GP the simplest model not shown worse" in a for a in acts)
    acts = ev.actions({"x": {**row, "hdbscan_vs_thr_gp_current_mcc": "worse"}})
    assert any("HDBSCAN does not beat flag-all on MCC" in a for a in acts)


def test_classification_verdict_insufficient_negatives_suppresses_claims() -> None:
    reps = _cls_reps({"flag_all": (0.95, 0.0), "thr_idw": (0.9, 0.3), "hdbscan": (0.3, 0.05)})
    for counts in (
        {"n_negative": 9, "n_groups_with_negative": 9, "n_positive": 300},
        {"n_negative": 50, "n_groups_with_negative": 4, "n_positive": 300},
    ):
        v = ev.classification_verdict(reps, counts, "idw")
        assert v["insufficient_negatives"] is True
        assert v["simplest_not_worse"] == ev.INSUFFICIENT_NEGATIVES
        assert not [k for k in v if k.startswith("hdbscan_minus")]
        line = ev.recommendation("X", {"classification_day_3db": v})[0]
        assert "insufficient negatives" in line
        assert (
            f"{counts['n_negative']} held-out cells below limit + 3 dB in "
            f"{counts['n_groups_with_negative']} bootstrap groups" in line
        )
        assert "HDBSCAN vs" not in line
    row = {
        "name": "X",
        "exceedance_insufficient_negatives": True,
        "hdbscan_vs_flag_all_f1": None,
        "level_simplest_not_worse": "gp_current",
    }
    acts = ev.actions({"x": row})
    assert any("Make no exceedance-detector claim" in a for a in acts)
    assert not any("Do not present HDBSCAN" in a or "on MCC" in a for a in acts)
    ok = ev.classification_verdict(reps, ENOUGH, "idw")
    assert ok["insufficient_negatives"] is False


def test_calibration_uses_plus_alpha_and_observation_level_crps() -> None:
    def fam(cov: float, lo: float, hi: float, crps: float) -> dict:
        return {"coverage": {"0.9": {"value": cov, "ci95": [lo, hi]}}, "crps_db": {"value": crps}}

    block = {
        "gp_current[latent]": fam(0.4, 0.3, 0.5, 1.0),  # lowest CRPS but latent: excluded
        "gp_current[deployed]": fam(0.7, 0.6, 0.8, 2.0),  # not observation-level for gp_current
        "gp_current[plus_alpha]": fam(0.9, 0.85, 0.95, 3.0),
        "gp_no_alpha[deployed]": fam(0.8, 0.7, 0.88, 2.5),
        "kriging[obs]": fam(0.88, 0.8, 0.93, 2.8),
        "kriging[latent]": fam(0.5, 0.4, 0.6, 1.5),
    }
    v = ev.calibration_verdict(block)
    assert "lowest_crps" not in v
    assert v["lowest_crps_observation_level"] == "gp_no_alpha[deployed]"
    assert v["crps_compared_over"] == [
        "gp_current[plus_alpha]",
        "gp_no_alpha[deployed]",
        "kriging[obs]",
    ]
    line = ev.recommendation("X", {"calibration_day": v})[0]
    assert "model-consistent 90% interval for a new measured cell" in line
    assert "is calibrated (coverage 0.900 (95% CI 0.850 to 0.950))" in line
    assert "used as a predictor of a new phone measurement, is not calibrated" in line
    assert "'gp_no_alpha[deployed]'" in line


# --- MCC, counts and paired dropping ----------------------------------------------------------


def test_mcc_undefined_for_single_class_truth() -> None:
    truth = np.ones(4, bool)
    m = ec.classification_metrics(np.array([1, 0, 1, 1], bool), truth)
    assert np.isnan(m["mcc"][0])
    assert np.isnan(ec.classification_metrics(np.ones(4, bool), np.zeros(4, bool))["mcc"][0])
    # constant prediction with both classes present is still 0
    both = np.array([1, 1, 0, 0], bool)
    assert ec.classification_metrics(np.ones(4, bool), both)["mcc"][0] == 0.0


def _collected(n_groups: int = 8, per: int = 5, seed: int = 0) -> dict:
    rng = np.random.default_rng(seed)
    n = n_groups * per
    obs = rng.normal(60, 5, n)
    truth = np.ones(n, bool)
    truth[:3] = False  # all negatives in group g0
    return {
        "obs": obs,
        "group": np.array([f"g{i // per}" for i in range(n)]),
        "mean:global_mean": np.full(n, 60.0),
        "mean:idw": obs + rng.normal(0, 1, n),
        "truth:3": truth,
        "pred:3:flag_all": np.ones(n, bool),
        "pred:3:hdbscan": rng.random(n) < 0.5,
    }


def test_score_records_negative_counts_and_drops_single_class_replicates_for_all() -> None:
    block, reps = ev.score(_collected(), n_boot=200, seed=1)
    cls = block["classification"]["margin_3db"]
    assert cls["n_negative"] == 3
    assert cls["n_positive"] == 37
    assert cls["n_groups_with_negative"] == 1
    # replicates that miss group g0 have no negatives; P(miss) = (7/8)^8 ≈ 0.34
    single = cls["n_bootstrap_reps_single_class"]
    assert 30 < single < 110
    for m in ("flag_all", "hdbscan"):
        mcc = reps["cls"]["3"][m]["mcc"]
        assert int(np.isnan(mcc).sum()) == single
        assert cls["models"][m]["mcc"]["n_reps"] == 200 - single
    # the same replicates are missing for every model → the paired difference uses the rest
    d = ev.paired(
        reps["cls"]["3"]["hdbscan"]["mcc"],
        reps["cls"]["3"]["flag_all"]["mcc"],
        reps["cls"]["3"]["hdbscan"]["point"]["mcc"],
        0.0,
    )
    assert d["n_reps"] == 200 - single
    assert ev.classification_verdict(reps["cls"]["3"], cls, "idw")["insufficient_negatives"]


# --- folds: GP variants, diagnostics, unseen cells --------------------------------------------


def _cells(keys: list[str], xs: list[float], levels: list[float]) -> "ev.pd.DataFrame":
    return ev.pd.DataFrame(
        {
            "cell_key": keys,
            "x": xs,
            "y": [0.0] * len(keys),
            "laeq_day": levels,
            "tracks_day": [1] * len(keys),
            "laeq_night": [np.nan] * len(keys),
            "tracks_night": [0] * len(keys),
            "zone": ["residential"] * len(keys),
        }
    )


def test_gp_variants_fail_independently(monkeypatch: pytest.MonkeyPatch) -> None:
    train = ev.cellset(
        _cells(list("abcdef"), [0, 150, 300, 450, 600, 750], [60.0] * 6),
        "day",
        ev.pd.DataFrame({"c": [0.0] * 6}, index=list("abcdef")),
    )
    test = train

    def ok(*_a: object) -> ev.RegPred:
        return ev.RegPred(np.zeros(len(test)), {"latent": np.ones(len(test))})

    def boom(*_a: object) -> ev.RegPred:
        raise ValueError("no convergence")

    monkeypatch.setattr(ev, "_gp_current", ok)
    monkeypatch.setattr(ev, "_gp_no_alpha", boom)
    monkeypatch.setattr(ev, "_gp_no_white", ok)
    preds, failed = ev.gp_models(train, test, ev.GP_MODELS, None)
    assert set(preds) == {"gp_current", "gp_no_white"}
    assert failed == {"gp_no_alpha": "no convergence"}
    small = ev.cellset(
        _cells(list("abc"), [0, 150, 300], [60.0] * 3),
        "day",
        ev.pd.DataFrame({"c": [0.0] * 3}, index=list("abc")),
    )
    preds, failed = ev.gp_models(small, small, ev.GP_MODELS, None)
    assert preds == {} and set(failed) == ev.GP_MODELS


def test_fold_diagnostics_counts_fallbacks_and_bound_fits() -> None:
    infos = [
        {
            "fallback_to_global_mean": ["gp_no_alpha"],
            "hdbscan": {"failed": "too few"},
            "models": {"kriging": {"variogram": {"fitted": True, "at_bound": ["nugget_lower"]}}},
        },
        {
            "fallback_to_global_mean": ["gp_no_alpha", "gp_current"],
            "hdbscan": {"n_clusters": 2},
            "models": {
                "kriging": {"variogram": {"fitted": False, "at_bound": []}},
                "lur_kriging": {"variogram": {"fitted": True, "at_bound": []}},
            },
        },
    ]
    d = ev.fold_diagnostics(infos, ev.REGRESSION_MODELS)
    assert d["fallback_folds"] == {"gp_no_white": 0, "gp_no_alpha": 2, "gp_current": 1}
    assert d["hdbscan_failed_folds"] == 1
    assert d["variogram_fits"]["kriging"] == {
        "n_folds": 2,
        "not_fitted": 1,
        "any_parameter_at_bound": 1,
        "at_bound": {"nugget_lower": 1},
    }
    assert d["variogram_fits"]["lur_kriging"]["any_parameter_at_bound"] == 0


def test_track_scheme_scores_unseen_cells_separately() -> None:
    rng = np.random.default_rng(4)
    n_tr = 30
    tr_keys = [f"t{i}" for i in range(n_tr)]
    train = _cells(tr_keys, [150.0 * i for i in range(n_tr)], list(rng.normal(65, 3, n_tr)))
    # held-out cells: 4 also measured by training tracks, 6 measured only by test tracks
    te_keys = tr_keys[:4] + [f"u{i}" for i in range(6)]
    test = _cells(
        te_keys,
        [150.0 * i for i in range(4)] + [150.0 * (40 + i) for i in range(6)],
        list(rng.normal(65, 3, 10)),
    )
    cov = ev.pd.DataFrame(
        {"c": rng.normal(size=n_tr + 6)}, index=tr_keys + [f"u{i}" for i in range(6)]
    )
    spec = ev.FoldSpec(0, train, test, {k: f"track{i % 5}" for i, k in enumerate(te_keys)}, 1000.0)
    reg = ("global_mean", "idw", "nw", "kriging", "lur", "lur_kriging")
    cfg = ev.Config(n_boot=20)
    res = ev.run_scheme(
        "track",
        [spec],
        "day",
        cov,
        reg,
        frozenset({"threshold_own_cell"}),
        cfg,
        150.0,
        unseen_subset=True,
    )
    assert res is not None
    assert res.collected["seen_in_train"].tolist() == [True] * 4 + [False] * 6
    unseen = res.block["unseen_cells"]
    assert unseen["n_cells"] == 6
    assert set(unseen["regression"]) == set(reg)
    # own-cell threshold can never flag a cell no training track measured
    assert unseen["classification"]["margin_3db"]["models"]["threshold_own_cell"]["n_flagged"] == 0
    assert res.block["fallback_folds"] == {}
    assert "kriging" in res.block["variogram_fits"]
    spatial = ev.run_scheme("s", [spec], "day", cov, reg, frozenset(), cfg, 150.0)
    assert spatial is not None and "unseen_cells" not in spatial.block


def test_compare_words() -> None:
    assert ev.compare({"ci95": [0.1, 0.2]}, True) == "better"
    assert ev.compare({"ci95": [-0.1, 0.2]}, True) == "not distinguishable"
    assert ev.compare({"ci95": [0.1, 0.2]}, False) == "worse"
    assert ev.compare({"ci95": [None, None]}, False) == "undefined"


# --- snapshot data (real files, no scikit-learn) ----------------------------------------------


def test_snapshot_cells_reproduce_results_json_headline() -> None:
    snap = DATA / "snapshots"
    manifest = json.loads((snap / "manifest.json").read_text("utf-8"))
    results = json.loads((DATA / "validation" / "results.json").read_text("utf-8"))
    ed.verify_files(snap, manifest, ed.city_snapshot_files(snap, "chennai"))
    pts = ed.load_points(snap, "chennai", manifest)
    ctx = ed.load_city_context(snap, CITIES["chennai"])
    prepared = ed.prepare(pts, ctx)
    cells = ed.build_cells(prepared, ctx)
    got = ed.headline_counts(cells)
    ref = results["cities"]["chennai"]["headline"]
    assert got["n_cells_measured"] == ref["n_cells_measured"]
    for period in ("day", "night"):
        for key in ("n_measured_cells", "n_over_limit"):
            assert got[period][key] == ref[period][key]
    cov = ev.covariate_table(cells, ctx)
    assert len(cov) == len(cells)
    assert {"log_dist_major_road_m", "landuse_commercial", "silence_zone"} <= set(cov.columns)
    assert np.isfinite(cov.to_numpy()).all()
    dom = ed.dominant_track(prepared, "day")
    day_keys = set(cells.loc[cells["laeq_day"].notna(), "cell_key"])
    assert set(dom) == day_keys


def test_verify_files_rejects_a_wrong_hash(tmp_path: Path) -> None:
    (tmp_path / "noisecapture_x.csv.gz").write_bytes(b"abc")
    manifest = {"noisecapture": {"x": {"sha256": "0" * 64}}}
    with pytest.raises(RuntimeError, match="do not match"):
        ed.verify_files(tmp_path, manifest, ["noisecapture_x.csv.gz"])


# --- end to end (needs scikit-learn; runs on CI) ----------------------------------------------


def test_evaluation_quick_run_end_to_end(tmp_path: Path) -> None:
    try:  # a plain importorskip("sklearn") passes where only its compiled parts are blocked
        from sklearn.cluster import HDBSCAN  # noqa: F401
        from sklearn.gaussian_process import GaussianProcessRegressor  # noqa: F401
    except ImportError as exc:
        pytest.skip(f"scikit-learn unavailable: {exc}")
    out = tmp_path / "evaluation.json"
    code = ev.main(
        [
            "--data-dir",
            str(DATA),
            "--out",
            str(out),
            "--cities",
            "chennai",
            "--quick",
            "--folds",
            "3",
        ]
    )
    assert code == 0
    doc = json.loads(out.read_text("utf-8"))
    city = doc["cities"]["chennai"]
    assert city["reproduction_check"]["matches"] is True
    legacy = city["legacy_temporal_check"]
    for key in ("cutoff", "test_cells", "base_rate_exceeding", "threshold_f1", "flag_all_f1"):
        assert legacy["computed"][key] == legacy["results_json"][key]
    primary = city["schemes"]["spatial_block_1000m"]["day"]
    assert set(primary["regression"]) == set(ev.REGRESSION_MODELS)
    assert "hdbscan" in primary["classification"]["margin_3db"]["models"]
    assert "gp_current[deployed]" in primary["calibration"]
    reg_v = city["verdict"]["regression_day"]
    assert reg_v["simplest_not_worse"] in ev.REGRESSION_MODELS
    assert reg_v["lowest_rmse_model"] in ev.REGRESSION_MODELS
    assert set(reg_v["rmse_minus_global_mean"]) == set(ev.REGRESSION_MODELS) - {"global_mean"}
    cls_v = city["verdict"]["classification_day_3db"]
    assert isinstance(cls_v["n_negative"], int) and "insufficient_negatives" in cls_v
    m3 = primary["classification"]["margin_3db"]
    assert {"n_negative", "n_groups_with_negative", "n_bootstrap_reps_single_class"} <= set(m3)
    assert set(primary["fallback_folds"]) == set(ev.GP_MODELS)
    assert "kriging" in primary["variogram_fits"]
    cal_v = city["verdict"]["calibration_day"]
    assert not any("[latent]" in f for f in cal_v["crps_compared_over"])
    for scheme in ("track_group_kfold", "temporal"):
        assert "n_cells" in city["schemes"][scheme]["day"]["unseen_cells"]
    assert "spatial_block_1000m" not in city["verdict"]["other_schemes"]
    sparse_cls = city["sparse_data"]["models"]["classification"]
    assert "thr_gp_current" in sparse_cls and f"thr_{reg_v['simplest_not_worse']}" in sparse_cls
    assert len(city["failure_cases"]["worst_cells"]) == ev.WORST_N
    assert "0.5" in city["sparse_data"]["mean_over_repeats"]
    assert doc["provenance"]["snapshots"]
