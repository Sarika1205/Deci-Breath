"""Selection-bias analysis (M2): estimators on synthetic data with known answers, bootstrap
determinism, and the analysis module's replicas checked against the production code.

Pure tests: no database, no scikit-learn. Run alone with
    python -m pytest tests/test_selection_bias.py --noconftest
"""

import gzip
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from decibreath.analysis import selection_bias as sb
from decibreath.cities import CITIES
from decibreath.legal import ZoneClass, period_of
from decibreath.ml import aggregate
from decibreath.ml.grid import MetricGrid
from decibreath.ml.zoning import assign_zones

GRID = MetricGrid(32644)


# --- post-stratification ------------------------------------------------------------------------


def test_post_stratification_known_answer() -> None:
    # Stratum A: 600 cells, sampled 10 of which 9 over. Stratum B: 300 cells, sampled 40 of which
    # 10 over. Stratum C: 100 cells, never sampled.
    strata = np.array([0] * 600 + [1] * 300 + [2] * 100)
    sampled = np.zeros(1000, bool)
    over = np.zeros(1000, bool)
    sampled[:10] = True
    over[:9] = True
    sampled[600:640] = True
    over[600:610] = True
    ps = sb.post_stratify(strata, ["A", "B", "C"], sampled, over)
    assert ps.estimate == pytest.approx((600 * 0.9 + 300 * 0.25) / 900)
    assert ps.unestimable_share == pytest.approx(0.1)
    lo, hi = ps.bounds
    assert lo == pytest.approx(ps.estimate * 0.9)
    assert hi == pytest.approx(ps.estimate * 0.9 + 0.1)
    assert ps.n_estimable == 2
    # naive is pulled towards the over-sampled, quieter stratum B
    assert sb.naive_share(sampled, over) == pytest.approx(19 / 50)
    weights = {r["stratum"]: r["weight"] for r in ps.table}
    # weights are relative to the ESTIMABLE population and sample, not the whole population
    assert weights["A"] == pytest.approx((600 / 900) / (10 / 50), abs=1e-3)
    assert weights["C"] is None
    assert ps.unsampled_share == pytest.approx(0.1)
    assert [r["estimable"] for r in ps.table] == [True, True, False]
    assert not ps.failed


def test_post_stratification_weights_reproduce_the_estimate() -> None:
    # Σ_h w_h · (over in h) / Σ_h w_h · n_h over estimable strata equals the estimate.
    rng = np.random.default_rng(11)
    strata = rng.integers(0, 4, 2000)
    sampled = rng.random(2000) < 0.05
    sampled[strata == 3] = False
    sampled[np.flatnonzero(strata == 2)[:3]] = True  # stratum 2: thin
    sampled[np.flatnonzero(strata == 2)[3:]] = False
    over = rng.random(2000) < 0.6
    ps = sb.post_stratify(strata, list("abcd"), sampled, over)
    rows = [r for r in ps.table if r["estimable"]]
    num = sum(r["weight"] * r["sampled_over"] for r in rows)
    den = sum(r["weight"] * r["sampled_cells"] for r in rows)
    assert num / den == pytest.approx(ps.estimate, abs=1e-3)
    assert den == pytest.approx(sum(r["sampled_cells"] for r in rows), rel=1e-3)


def test_thin_stratum_is_unestimable_and_widens_the_bounds() -> None:
    # Stratum T holds a quarter of the population but only one sampled cell (over). With the
    # minimum of 5 it must not carry that quarter: it is left out and covered by the bounds.
    strata = np.array([0] * 750 + [1] * 250)
    sampled = np.zeros(1000, bool)
    over = np.zeros(1000, bool)
    sampled[:50] = True
    over[:40] = True
    sampled[750] = over[750] = True
    ps = sb.post_stratify(strata, ["S", "T"], sampled, over)
    assert sb.MIN_STRATUM_N == 5
    assert ps.estimate == pytest.approx(0.8)
    assert ps.unestimable_share == pytest.approx(0.25)
    assert ps.unsampled_share == 0.0
    assert ps.bounds == pytest.approx((0.8 * 0.75, 0.8 * 0.75 + 0.25))
    assert {r["stratum"]: r["weight"] for r in ps.table}["T"] is None
    # min_n=1 restores the old behaviour, where the single cell stands for the whole stratum
    old = sb.post_stratify(strata, ["S", "T"], sampled, over, min_n=1)
    assert old.estimate == pytest.approx(0.75 * 0.8 + 0.25 * 1.0)
    assert old.bounds[0] == pytest.approx(old.bounds[1])


def test_fixed_estimable_set_fails_when_a_stratum_empties() -> None:
    strata = np.array([0] * 10 + [1] * 10)
    over = np.ones(20, bool)
    fixed = np.array([True, True])
    one = np.zeros(20, bool)
    one[[0, 10]] = True  # one sampled cell in each: still usable under a fixed set
    ps = sb.post_stratify(strata, ["a", "b"], one, over, estimable=fixed)
    assert not ps.failed and ps.estimate == pytest.approx(1.0)
    none_in_b = np.zeros(20, bool)
    none_in_b[:5] = True
    ps = sb.post_stratify(strata, ["a", "b"], none_in_b, over, estimable=fixed)
    assert ps.failed and np.isnan(ps.estimate)


def test_nothing_estimable_gives_trivial_bounds() -> None:
    strata = np.array([0] * 10 + [1] * 10)
    sampled = np.zeros(20, bool)
    sampled[[0, 1, 10]] = True
    ps = sb.post_stratify(strata, ["a", "b"], sampled, sampled.copy())
    assert np.isnan(ps.estimate)
    assert ps.unestimable_share == 1.0
    assert ps.bounds == (0.0, 1.0)


def test_collapse_strata_merges_thin_bands_within_a_category() -> None:
    # 4 bands × 2 categories, codes a*2 + b. Category 0: sampled 1, 42, 82, 120 → {0,1},{2},{3}.
    # Category 1: 0, 3, 1, 0 → total 4 < 5: one unestimable group.
    labels = [f"b{a} × c{b}" for a in range(4) for b in range(2)]
    n_h = np.array([1, 0, 42, 3, 82, 1, 120, 0])
    group, glabels = sb.collapse_strata(n_h, (4, 2), labels)
    assert glabels == ["b0 + b1 × c0", "b2 × c0", "b3 × c0", "b0 + b1 + b2 + b3 × c1"]
    assert group.tolist() == [0, 3, 0, 3, 1, 3, 2, 3]
    # a short tail joins the previous group
    group, glabels = sb.collapse_strata(np.array([6, 2, 1]), (3, 1), ["x × c", "y × c", "z × c"])
    assert glabels == ["x + y + z × c"] and group.tolist() == [0, 0, 0]
    group, glabels = sb.collapse_strata(
        np.array([3, 3, 9, 1]), (4, 1), [f"{k} × c" for k in "wxyz"]
    )
    assert glabels == ["w + x × c", "y + z × c"]


def test_post_stratification_equals_naive_under_proportional_sampling() -> None:
    strata = np.repeat([0, 1, 2], 100)
    sampled = np.tile(np.arange(100) < 20, 3)
    rng = np.random.default_rng(0)
    over = rng.random(300) < 0.7
    ps = sb.post_stratify(strata, ["a", "b", "c"], sampled, over)
    assert ps.estimate == pytest.approx(sb.naive_share(sampled, over))
    assert ps.unestimable_share == 0.0


# --- logistic regression and IPW ----------------------------------------------------------------


def test_logistic_recovers_coefficients() -> None:
    rng = np.random.default_rng(1)
    n = 20000
    z = rng.normal(size=n)
    x = np.column_stack([np.ones(n), z])
    p = 1 / (1 + np.exp(-(-1.0 + 1.5 * z)))
    y = (rng.random(n) < p).astype(float)
    beta, converged = sb.fit_logistic(x, y, ridge=0.0)
    assert converged
    assert beta == pytest.approx([-1.0, 1.5], abs=0.08)


def test_ipw_removes_selection_bias_on_synthetic_population() -> None:
    # Cells near a road are loud (80% over) and far cells quiet (20% over); 50/50 population.
    # Near cells are sampled 10× as often, so the naive share is badly biased upwards.
    rng = np.random.default_rng(2)
    n = 40000
    near = rng.random(n) < 0.5
    over = np.where(near, rng.random(n) < 0.8, rng.random(n) < 0.2)
    p_sample = np.where(near, 0.10, 0.01)
    sampled = rng.random(n) < p_sample
    truth = float(over.mean())
    design = np.column_stack([np.ones(n), (near - near.mean()) / near.std()])
    naive = sb.naive_share(sampled, over)
    res = sb.ipw_share(design, sampled, over, ridge=0.0, trim_pct=100.0)
    assert naive > truth + 0.15
    assert res.estimate == pytest.approx(truth, abs=0.03)
    # the fitted propensities match the two true sampling rates
    assert res.propensity[near].mean() == pytest.approx(0.10, abs=0.01)
    assert res.propensity[~near].mean() == pytest.approx(0.01, abs=0.003)
    # post-stratifying on the same variable gives the same answer
    ps = sb.post_stratify(near.astype(np.int64), ["far", "near"], sampled, over)
    assert ps.estimate == pytest.approx(truth, abs=0.03)


def test_untrimmed_ipw_is_the_plain_hajek_estimate() -> None:
    rng = np.random.default_rng(12)
    n = 4000
    z = rng.normal(size=n)
    sampled = rng.random(n) < 1 / (1 + np.exp(-(-2.5 + 1.5 * z)))
    over = rng.random(n) < 1 / (1 + np.exp(-z))
    design = np.column_stack([np.ones(n), z])
    res = sb.ipw_share(design, sampled, over, trim_pct=99.0)
    w = 1 / res.propensity[sampled]
    y = over[sampled]
    assert res.estimate_untrimmed == pytest.approx((w * y).sum() / w.sum())
    assert res.ess_untrimmed == pytest.approx(w.sum() ** 2 / (w**2).sum())
    full = sb.ipw_share(design, sampled, over, trim_pct=100.0)
    assert full.estimate == pytest.approx(full.estimate_untrimmed)


def test_kish_ess_and_wilson() -> None:
    assert sb.kish_ess(np.array([10, 10, 10, 10])) == pytest.approx(4.0)
    assert sb.kish_ess(np.array([100, 1, 1, 0])) == pytest.approx(102**2 / 10002)
    assert np.isnan(sb.kish_ess(np.array([0, 0])))
    lo, hi = sb.wilson(0.5, 100)
    assert (lo, hi) == pytest.approx((0.4038, 0.5962), abs=1e-4)
    lo, hi = sb.wilson(1.0, 20)
    assert hi == pytest.approx(1.0) and lo == pytest.approx(20 / (20 + sb.WILSON_Z**2))
    assert all(np.isnan(v) for v in sb.wilson(0.5, float("nan")))


def test_ipw_trimming_caps_weights() -> None:
    rng = np.random.default_rng(3)
    n = 5000
    z = rng.normal(size=n)
    sampled = rng.random(n) < 1 / (1 + np.exp(-(-3 + 2 * z)))
    over = rng.random(n) < 0.5
    design = np.column_stack([np.ones(n), z])
    res = sb.ipw_share(design, sampled, over, trim_pct=99.0)
    w = 1 / res.propensity[sampled]
    assert res.cap == pytest.approx(np.percentile(w, 99))
    assert res.max_weight == pytest.approx(res.cap)
    assert res.n_trimmed == int((w > res.cap).sum()) >= 1


# --- cell levels: the bootstrap rebuild vs the production aggregation ----------------------------


def _synthetic_points(seed: int = 4) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    rows = []
    x0, y0 = GRID.to_xy(np.array([80.25]), np.array([13.05]))
    for k in range(8):
        n = int(rng.integers(15, 60))
        start = pd.Timestamp("2022-03-01 05:30", tz=sb.TZ) + pd.Timedelta(hours=int(k * 3))
        xs = x0[0] + np.cumsum(rng.normal(20, 30, n))
        ys = y0[0] + np.cumsum(rng.normal(5, 30, n))
        lon, lat = GRID.to_lonlat(xs, ys)
        for m in range(n):
            rows.append(
                {
                    "lon": float(lon[m]),
                    "lat": float(lat[m]),
                    "t": start + pd.Timedelta(minutes=5 * m),
                    "laeq": float(rng.normal(68, 8)),
                    "track": f"t{k}",
                }
            )
    return pd.DataFrame(rows)


def _index(cells: pd.DataFrame) -> dict[str, int]:
    return {key: n for n, key in enumerate(sorted(cells["cell_key"]))}


def test_track_cell_rebuild_matches_aggregate_cells() -> None:
    prepared = aggregate.prepare_points(_synthetic_points(), GRID)
    cells = aggregate.aggregate_cells(prepared, GRID).set_index("cell_key")
    index = _index(cells.reset_index())
    tc = sb.track_cells(prepared, index)
    day, night = sb.cell_levels(tc, np.ones(len(tc.tracks), np.int64), len(index))
    keys = sorted(index)
    assert np.allclose(day, cells.loc[keys, "laeq_day"].to_numpy(), equal_nan=True, atol=1e-9)
    assert np.allclose(night, cells.loc[keys, "laeq_night"].to_numpy(), equal_nan=True, atol=1e-9)
    assert (~np.isnan(night)).any() and (~np.isnan(day)).any()


def test_multiplicity_equals_renamed_copies_without_new_track_ids() -> None:
    """A track drawn twice weighs like two groups in aggregate_cells (validation.py's renamed
    copies), but the rebuild never creates new track ids."""
    pts = _synthetic_points()
    prepared = aggregate.prepare_points(pts, GRID)
    index = _index(aggregate.aggregate_cells(prepared, GRID))
    tc = sb.track_cells(prepared, index)
    mult = np.array([2, 0, 1, 3, 0, 1, 1, 0], dtype=np.int64)
    day, night = sb.cell_levels(tc, mult, len(index))
    copies = pd.concat(
        [
            pts[pts["track"] == t].assign(track=f"{t}#{c}")
            for t, m in zip(tc.tracks.tolist(), mult.tolist(), strict=True)
            for c in range(m)
        ],
        ignore_index=True,
    )
    ref = aggregate.aggregate_cells(aggregate.prepare_points(copies, GRID), GRID)
    ref = ref.set_index("cell_key").reindex(sorted(index))
    assert np.allclose(day, ref["laeq_day"].to_numpy(), equal_nan=True, atol=1e-9)
    assert np.allclose(night, ref["laeq_night"].to_numpy(), equal_nan=True, atol=1e-9)
    assert len(tc.tracks) == pts["track"].nunique()


def test_over_limit_rule_rounds_then_strict() -> None:
    lvl = np.array([55.04, 55.05, 55.06, 54.9, np.nan])
    lim = np.full(5, 55.0)
    assert sb.over_limit(np.nan_to_num(lvl, nan=-np.inf), lim).tolist() == [
        False,
        False,  # rounds (half to even) to 55.0, not > 55
        True,
        False,
        False,
    ]


# --- data-loading replicas ------------------------------------------------------------------------


def test_load_points_replicates_db_path(tmp_path: Path) -> None:
    path = tmp_path / "nc.csv.gz"
    with gzip.open(path, "wt", encoding="utf-8") as fh:
        fh.write("track,time,lat,lon,laeq,accuracy,speed\n")
        fh.write("20,2021-01-01T22:00:00+05:30,13.0,80.2,60.5,5,0\n")
        fh.write("10,2021-01-01T05:59:59+05:30,13.0,80.2,61.0,5,0\n")
        fh.write("10,2021-01-01T00:29:59+00:00,13.0,80.2,62.0,5,0\n")
    df = sb.load_points(path)
    assert df["track"].tolist() == ["10", "10", "20"]
    assert str(df["t"].dt.tz) == sb.TZ
    prepared = aggregate.prepare_points(df, GRID)
    # aggregate's vectorised period equals legal.period_of on the same local times
    assert prepared["period"].tolist() == [period_of(t.to_pydatetime()) for t in df["t"]]
    assert prepared["period"].tolist() == ["night", "night", "night"]


def test_covariates_land_use_uses_zoning_precedence() -> None:
    # Two overlapping polygons: industrial must win over residential, as in ml/zoning.py.
    landuse = [
        (box(0, 0, 1000, 1000), ZoneClass.residential),
        (box(0, 0, 400, 400), ZoneClass.industrial),
    ]
    layers = sb.Layers(
        roads=[],
        landuse=landuse,
        poi_xy=np.array([[75.0, 75.0], [2000.0, 2000.0]]),
        sensitive_xy=np.array([[2000.0, 2000.0]]),
        has_roads=False,
        has_landuse=True,
    )
    i = np.array([0, 5, 13], dtype=np.int64)
    j = np.array([0, 5, 13], dtype=np.int64)
    cov = sb.covariates(i, j, GRID, layers)
    assert cov["landuse"].tolist() == ["industrial", "residential", "none"]
    ref = assign_zones(cov["x"].to_numpy(), cov["y"].to_numpy(), layers.sensitive_xy, landuse)
    assert cov["zone"].tolist() == [z.value for z in ref.zone]
    assert cov["zone"].tolist()[2] == "silence"  # centre (2025, 2025) within 100 m of a school
    assert cov["poi_count"].tolist() == [1, 0, 1]


def test_sea_mask_only_removes_cells_beyond_mapped_land() -> None:
    # Land features up to x = 3000 in every row; with a one-cell margin, centres up to x = 3150
    # stay and anything further east is sea.
    feats = np.array([[3000.0, y] for y in range(0, 3000, 150)])
    cx = np.array([2925.0, 3075.0, 3225.0, 3375.0, 100.0])
    cy = np.full(5, 1500.0)
    mask = sb.sea_mask(cx, cy, feats, 150.0)
    assert mask.tolist() == [False, False, True, True, False]
    # rows far from any feature are never masked
    assert not sb.sea_mask(np.array([9e9]), np.array([9e6]), feats, 150.0).any()


def test_bbox_population_centres_inside_bbox() -> None:
    city = CITIES["chennai"]
    grid = MetricGrid(city.utm_epsg)
    i, j = sb.bbox_cells(city, grid)
    lon, lat = grid.to_lonlat((i + 0.5) * grid.cell_m, (j + 0.5) * grid.cell_m)
    w, s, e, n = city.bbox
    assert ((lon >= w) & (lon <= e) & (lat >= s) & (lat <= n)).all()
    assert len(set(zip(i.tolist(), j.tolist(), strict=True))) == len(i)


# --- bootstrap determinism ------------------------------------------------------------------------


def _tiny_city() -> sb.CityData:
    pts = _synthetic_points(seed=5)
    prepared = aggregate.prepare_points(pts, GRID)
    cells = aggregate.aggregate_cells(prepared, GRID)
    i0, j0 = int(cells["i"].min()) - 5, int(cells["j"].min()) - 5
    gi, gj = np.meshgrid(np.arange(i0, i0 + 40), np.arange(j0, j0 + 40), indexing="ij")
    layers = sb.Layers([], [], np.empty((0, 2)), np.empty((0, 2)), False, False)
    cov = sb.covariates(gi.ravel().astype(np.int64), gj.ravel().astype(np.int64), GRID, layers)
    cov["dist_poi_m"] = np.hypot(cov["x"] - cov["x"].mean(), cov["y"] - cov["y"].mean())
    index = {k: n for n, k in enumerate(cov["cell_key"])}
    tc = sb.track_cells(prepared, index)
    limits = {p: np.full(len(cov), 55.0 if p == "day" else 45.0) for p in sb.PERIODS}
    design, names = sb.design_matrix(cov, False, False)
    codes, labels, desc, shape = sb.strata_codes(cov, False)
    return sb.CityData(
        CITIES["chennai"], cov, tc, limits, design, names, codes, labels, desc, shape
    )


def test_bootstrap_is_deterministic_for_a_seed() -> None:
    cd = _tiny_city()
    a = sb.bootstrap(cd, 15, seed=7)
    b = sb.bootstrap(cd, 15, seed=7)
    c = sb.bootstrap(cd, 15, seed=8)
    assert all(
        np.array_equal(np.asarray(a[p][k]), np.asarray(b[p][k]), equal_nan=True)
        for p in a
        for k in a[p]
    )
    assert not np.array_equal(np.asarray(a["day"]["n_sampled"]), np.asarray(c["day"]["n_sampled"]))
    assert len(a["day"]["naive"]) == 15


def test_estimate_once_with_unit_multiplicity_is_the_full_sample() -> None:
    cd = _tiny_city()
    est = sb.estimate_once(cd, np.ones(len(cd.tc.tracks), np.int64))
    day, _ = sb.cell_levels(cd.tc, np.ones(len(cd.tc.tracks), np.int64), len(cd.cov))
    sampled = ~np.isnan(day)
    assert est["day"]["n_sampled"] == sampled.sum()
    over = (np.round(day[sampled], 1) > 55.0).mean()
    assert est["day"]["naive"] == pytest.approx(over)


def test_manifest_hashes_mirror_validation_layout() -> None:
    manifest = {
        "osm": {"files": {"osm_x.geojson": "a"}},
        "noisecapture": {"retrieved_at": "z", "chennai": {"sha256": "b"}},
    }
    assert sb.manifest_hashes(manifest) == {
        "osm_x.geojson": "a",
        "noisecapture_chennai.csv.gz": "b",
    }


# --- strata codes ---------------------------------------------------------------------------------


def _cov_for_codes() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "road_band": ["0-50", "50-150", ">600"],
            "landuse": ["residential", "none", "industrial"],
            "poi_band": ["0", "5-14", ">=15"],
            "silence": [False, True, False],
        }
    )


def test_strata_codes_roads_and_landuse() -> None:
    codes, labels, desc, shape = sb.strata_codes(_cov_for_codes(), True, True)
    assert shape == (5, 4) and len(labels) == 20
    assert [labels[c] for c in codes] == [
        "0-50 m × residential",
        "50-150 m × none",
        ">600 m × industrial",
    ]
    assert desc == "road-distance band × OSM land use"


def test_strata_codes_roads_without_landuse_use_the_silence_flag() -> None:
    # Without a land-use layer every cell's land use is 'unavailable', which used to map to a
    # NaN code; with roads but no land use the second dimension is the silence-zone flag.
    cov = _cov_for_codes().assign(landuse="unavailable")
    codes, labels, desc, shape = sb.strata_codes(cov, True, False)
    assert shape == (5, 2)
    assert [labels[c] for c in codes] == [
        "0-50 m × other zone",
        "50-150 m × silence zone",
        ">600 m × other zone",
    ]
    assert desc == "road-distance band × silence zone"


def test_strata_codes_reject_values_outside_the_categories() -> None:
    cov = _cov_for_codes()
    cov.loc[1, "landuse"] = np.nan
    with pytest.raises(ValueError, match="landuse"):
        sb.strata_codes(cov, True, True)
    cov = _cov_for_codes().astype({"road_band": object})
    cov.loc[0, "road_band"] = None
    with pytest.raises(ValueError, match="road_band"):
        sb.strata_codes(cov, True, True)


# --- bootstrap plan, failures and calibration shifts -----------------------------------------------


def test_bootstrap_records_failures_and_holds_the_plan_fixed() -> None:
    cd = _tiny_city()
    boot = sb.bootstrap(cd, 25, seed=3)
    plans = sb.full_data_plans(cd)
    for p in sb.PERIODS:
        b = boot[p]
        assert set(b) == set(sb.BOOT_KEYS)
        ps = np.asarray(b["post_stratified"])
        failed = np.asarray(b["ps_failed"]).astype(bool)
        # a failed replicate is NaN, and every NaN post-stratified replicate is a recorded failure
        # (or the plan has no estimable stratum at all)
        if plans[p].estimable.any():
            assert np.array_equal(np.isnan(ps), failed)
        status = np.asarray(b["ipw_status"])
        assert np.array_equal(np.isnan(np.asarray(b["ipw"])), status != sb.IPW_OK)


def test_estimate_once_flags_a_fixed_stratum_without_cells() -> None:
    cd = _tiny_city()
    ones = np.ones(len(cd.tc.tracks), np.int64)
    plans = sb.full_data_plans(cd)
    est = sb.estimate_once(cd, ones, plans)
    # forcing an estimable stratum that has no sampled cell makes the replicate fail
    day, _ = sb.cell_levels(cd.tc, ones, len(cd.cov))
    n_h = np.bincount(cd.strata[~np.isnan(day)], minlength=len(cd.strata_labels))
    target = int(np.flatnonzero(n_h == 0)[0])
    forced = sb.Plan(
        plans["day"].estimable | (np.arange(len(n_h)) == target),
        plans["day"].groups,
        plans["day"].group_labels,
        plans["day"].group_estimable,
    )
    bad = sb.estimate_once(cd, ones, {"day": forced, "night": plans["night"]})
    assert bad["day"]["ps_failed"] == 1.0 and np.isnan(bad["day"]["post_stratified"])
    assert est["day"]["ps_failed"] == 0.0


def test_calibration_shift_lowers_the_over_share() -> None:
    cd = _tiny_city()
    ones = np.ones(len(cd.tc.tracks), np.int64)
    base = sb.estimate_once(cd, ones)
    down = sb.estimate_once(cd, ones, shift_db=-10.0)
    gone = sb.estimate_once(cd, ones, shift_db=-200.0)
    assert down["day"]["n_sampled"] == base["day"]["n_sampled"]
    assert down["day"]["n_over"] <= base["day"]["n_over"]
    assert gone["day"]["n_over"] == 0 and gone["day"]["naive"] == 0.0


def test_outcome_support_counts_tracks_per_cell() -> None:
    prepared = aggregate.prepare_points(_synthetic_points(), GRID)
    cells = aggregate.aggregate_cells(prepared, GRID)
    index = _index(cells)
    support = sb.outcome_support(prepared, index)
    per = prepared.assign(
        key=[f"{a}:{b}" for a, b in zip(prepared["i"], prepared["j"], strict=True)]
    )
    for p in sb.PERIODS:
        g = per[per["period"] == p].groupby("key")["track"].nunique()
        assert support[p]["n_cells"] == len(g)
        assert support[p]["single_track_share"] == pytest.approx(round((g == 1).mean(), 4))


def test_track_cells_period_samples() -> None:
    prepared = aggregate.prepare_points(_synthetic_points(), GRID)
    tc = sb.track_cells(prepared, _index(aggregate.aggregate_cells(prepared, GRID)))
    counts = prepared.groupby(["track", "period"]).size()
    for k, t in enumerate(tc.tracks.tolist()):
        for pi, p in enumerate(sb.PERIODS):
            assert tc.period_samples[k, pi] == counts.get((t, p), 0)
    assert tc.period_samples.sum() == len(prepared)


def test_git_sha_prefers_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DECIBREATH_GIT_SHA", "abc123")
    assert sb.git_sha() == ("abc123", "DECIBREATH_GIT_SHA")


def test_end_to_end_run_on_committed_snapshots(tmp_path: Path) -> None:
    """Runs the whole analysis (few bootstraps) on the committed snapshots."""
    data = Path(__file__).resolve().parents[2] / "data"
    if not (data / "snapshots" / "manifest.json").exists():
        pytest.skip("committed snapshots not available")
    out = tmp_path / "sb.json"
    code = sb.main(["--data-dir", str(data), "--out", str(out), "--bootstraps", "3"])
    res = json.loads(out.read_text("utf-8"))
    assert code == 0
    assert set(res["cities"]) == {"chennai", "bengaluru"}
    for city in res["cities"].values():
        assert city["reproduction"]["matches_results_json"] is True
    assert res["provenance"]["bootstraps"] == 3
