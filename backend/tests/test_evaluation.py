"""maunam.analysis (M3 evaluation): pure tests with known answers, no database.

Everything except the last test runs without scikit-learn; the last one runs the real
evaluation end to end on Chennai in quick mode and is skipped where scikit-learn cannot load.
"""

import json
from pathlib import Path

import numpy as np
import pytest

from maunam.analysis import eval_core as ec
from maunam.analysis import eval_data as ed
from maunam.analysis import evaluation as ev
from maunam.cities import CITIES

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
    assert not ec.fit_variogram(lags[:2], truth.gamma(lags[:2]), np.ones(2, int), 45.0).fitted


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


def test_regression_verdict_prefers_simpler_model_when_not_worse() -> None:
    reps = _reps({"global_mean": 10.0, "idw": 8.0, "kriging": 8.0, "gp_current": 7.99})
    # shared replicate noise → paired differences are exact: gp is lower by 0.01 only
    reps["idw"]["rmse"] = reps["idw"]["rmse"] + np.random.default_rng(1).normal(0, 0.05, 500)
    v = ev.regression_verdict(reps)
    assert v["lowest_rmse_model"] == "gp_current"
    assert v["best"] == "idw"
    assert "global_mean" not in v["not_worse_than_lowest"]
    assert v["best_vs_global_mean"] == "better"


def test_classification_verdict_flags_hdbscan_comparisons() -> None:
    reps = {}
    rng = np.random.default_rng(0)
    for m, (f1, mcc) in {
        "flag_all": (0.95, 0.0),
        "thr_idw": (0.9, 0.3),
        "hdbscan": (0.3, 0.05),
    }.items():
        reps[m] = {
            "f1": f1 + rng.normal(0, 0.01, 300),
            "mcc": mcc + rng.normal(0, 0.01, 300),
            "balanced_accuracy": 0.5 + mcc / 2 + rng.normal(0, 0.01, 300),
            "point": {"f1": f1, "mcc": mcc, "balanced_accuracy": 0.5 + mcc / 2},
        }
    v = ev.classification_verdict(reps)
    assert v["best"] == "thr_idw"
    assert v["hdbscan_minus_flag_all"]["f1"]["hdbscan_is"] == "worse"
    assert v["hdbscan_minus_flag_all"]["mcc"]["hdbscan_is"] == "better"
    assert v["hdbscan_minus_best_thresholded"]["mcc"]["hdbscan_is"] == "worse"
    acts = ev.actions(
        {
            "x": {
                "best_level_model": "idw",
                "best_exceedance_model_3db": v["best"],
                "hdbscan_vs_flag_all_f1": "worse",
                "hdbscan_vs_flag_all_mcc": "better",
                "hdbscan_vs_best_thresholded_mcc": "worse",
            }
        }
    )
    assert any("Do not present HDBSCAN" in a for a in acts)
    assert any("production GP is not the best" in a for a in acts)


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
    assert city["verdict"]["regression_day"]["best"] in ev.REGRESSION_MODELS
    assert len(city["failure_cases"]["worst_cells"]) == ev.WORST_N
    assert "0.5" in city["sparse_data"]["mean_over_repeats"]
    assert doc["provenance"]["snapshots"]
