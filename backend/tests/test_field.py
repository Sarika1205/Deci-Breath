"""Field-study code. All data here is SYNTHETIC, generated in the test with known answers;
it is not a measurement and must never be reported as one.

Runs without the database: python -m pytest tests/test_field.py --noconftest
"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest

from decibreath.cities import CITIES
from decibreath.field import calibration as cal
from decibreath.field import campaign as cp
from decibreath.field._schema import SchemaError

IST = ZoneInfo("Asia/Kolkata")
FROZEN = "2027-01-01T00:00:00+00:00"  # synthetic "predictions frozen" time, before every visit
REPO = Path(__file__).resolve().parents[2]
ENV_LEVEL = {"quiet_indoor": 40.0, "moderate": 60.0, "loud_roadside": 75.0}


# ----------------------------------------------------------------------------- calibration


def _write(path: Path, rows: list[dict[str, object]]) -> Path:
    pd.DataFrame(rows).to_csv(path, index=False)
    return path


def synthetic_study(
    tmp: Path,
    offsets: dict[str, float],
    sessions_per_env: int = 2,
    reps: int = 6,
    noise_sd: float = 0.8,
    slope: dict[str, float] | None = None,
    drift_session: str | None = None,
    app_offset: float = 0.0,
    seed: int = 0,
) -> tuple[Path, Path, Path]:
    """Synthetic co-located readings: phone = (SLM − offset) with Gaussian scatter."""
    rng = np.random.default_rng(seed)
    slope = slope or {}
    devices = [
        {
            "device_id": f"P{k}",
            "make": "Synth",
            "model": name,
            "model_code": "",
            "os": "android",
            "os_version": "14",
            "browser": "Chrome 131",
            "app_version": "test",
            "case_on": "no",
            "notes": "synthetic",
        }
        for k, name in enumerate(offsets)
    ]
    sessions, readings = [], []
    t0 = datetime(2027, 1, 9, 9, 0, tzinfo=IST)
    sid = 0
    for env, base in ENV_LEVEL.items():
        for _ in range(sessions_per_env):
            sid += 1
            s = f"S{sid:02d}"
            after = 94.0 + (0.9 if s == drift_session else 0.1)
            sessions.append(
                {
                    "session_id": s,
                    "start_local": (t0 + timedelta(hours=sid)).isoformat(),
                    "environment": env,
                    "place": "synthetic",
                    "lat": "",
                    "lon": "",
                    "slm_model": "Synth SLM",
                    "slm_class": "1",
                    "slm_serial": "",
                    "calibrator_model": "Synth cal",
                    "calibrator_level_db": 94.0,
                    "slm_check_before_db": 94.0,
                    "slm_check_after_db": after,
                    "windscreen": "yes",
                    "temperature_c": 28,
                    "wind_ms": 1.0,
                    "rain": "none",
                    "operator": "TT",
                    "notes": "",
                }
            )
            for k, (name, off) in enumerate(offsets.items()):
                for rep in range(1, reps + 1):
                    slm = base + rng.normal(0, 3)
                    b = slope.get(name, 1.0)
                    phone = 60 + b * (slm - 60) - off + rng.normal(0, noise_sd) + app_offset
                    readings.append(
                        {
                            "session_id": s,
                            "device_id": f"P{k}",
                            "rep": rep,
                            "start_local": (t0 + timedelta(hours=sid, minutes=rep)).isoformat(),
                            "duration_s": 30,
                            "phone_laeq_db": round(phone, 2),
                            "phone_lmax_db": "",
                            "phone_clipped": "no",
                            "app_offset_db": app_offset,
                            "slm_laeq_db": round(slm, 2),
                            "slm_lafmax_db": "",
                            "separation_cm": 15,
                            "orientation": "same",
                            "valid": "yes",
                            "notes": "",
                        }
                    )
    return (
        _write(tmp / "calibration_readings.csv", readings),
        _write(tmp / "calibration_sessions.csv", sessions),
        _write(tmp / "device_registry.csv", devices),
    )


def test_known_offsets_are_recovered(tmp_path: Path) -> None:
    truth = {"A10": 4.0, "B20": -2.5, "C30": 7.0}
    r, s, d = synthetic_study(tmp_path, truth)
    table = cal.build_table(r, s, d)
    by = {m["model"]: m for m in table["models"]}
    for name, off in truth.items():
        m = by[name]
        assert m["offset_db"] == pytest.approx(off, abs=0.4)
        lo, hi = m["ci95_db"]
        assert lo <= off <= hi
        assert m["ci95_basis"] == "t over session means (df = k − 1)"
        assert m["ci95_bootstrap_sessions_db"] is not None  # secondary, still reported
        assert m["sd_db"] == pytest.approx(0.8, abs=0.3)
        assert m["status"] == "ok"
        assert m["linearity"]["single_offset_adequate"]
        assert set(m["per_environment"]) == set(ENV_LEVEL)
    assert len(table["inputs"]) == 3
    assert all(len(h) == 64 for h in table["inputs"].values())
    json.dumps(table)  # serialisable


def test_thin_evidence_is_provisional(tmp_path: Path) -> None:
    r, s, d = synthetic_study(tmp_path, {"A10": 3.0}, sessions_per_env=1, reps=2)
    m = cal.build_table(r, s, d)["models"][0]
    assert m["status"] == "provisional"
    assert any("readings" in x for x in m["provisional_reasons"])


def test_compressed_microphone_is_flagged_nonlinear(tmp_path: Path) -> None:
    r, s, d = synthetic_study(tmp_path, {"A10": 3.0}, slope={"A10": 0.8}, noise_sd=0.3)
    m = cal.build_table(r, s, d)["models"][0]
    # phone slope 0.8 vs SLM means SLM-on-phone slope 1.25
    assert m["linearity"]["slope"] == pytest.approx(1.25, abs=0.05)
    assert not m["linearity"]["single_offset_adequate"]
    assert any("slope" in f for f in m["flags"])


def test_drifting_session_is_excluded(tmp_path: Path) -> None:
    r, s, d = synthetic_study(tmp_path, {"A10": 3.0}, drift_session="S01")
    t = cal.build_table(r, s, d)
    s01 = next(x for x in t["sessions"] if x["session_id"] == "S01")
    assert "drift" in s01["excluded_reason"]
    assert t["excluded_readings"]["session excluded"] == 6
    assert t["models"][0]["n_sessions"] == 5


def test_nonzero_app_offset_is_undone(tmp_path: Path) -> None:
    r, s, d = synthetic_study(tmp_path, {"A10": 5.0}, app_offset=2.0)
    t = cal.build_table(r, s, d)
    assert t["models"][0]["offset_db"] == pytest.approx(5.0, abs=0.4)
    assert t["warnings"]


def test_schema_errors_are_all_reported(tmp_path: Path) -> None:
    r, s, d = synthetic_study(tmp_path, {"A10": 3.0})
    rd = pd.read_csv(r, dtype=str, keep_default_na=False)
    rd.loc[0, "slm_laeq_db"] = "250"  # out of range
    rd.loc[1, "orientation"] = "sideways"  # not allowed
    rd.loc[2, "notes"] = "EXAMPLE — delete"
    rd.to_csv(r, index=False)
    with pytest.raises(SchemaError) as exc:
        cal.build_table(r, s, d)
    text = str(exc.value)
    assert "outside allowed range" in text
    assert "sideways" in text
    assert "EXAMPLE" in text


def test_unknown_device_and_missing_column(tmp_path: Path) -> None:
    r, s, d = synthetic_study(tmp_path, {"A10": 3.0})
    rd = pd.read_csv(r)
    rd.loc[0, "device_id"] = "P99"
    rd.to_csv(r, index=False)
    with pytest.raises(SchemaError, match="P99"):
        cal.build_table(r, s, d)
    pd.read_csv(s).drop(columns=["slm_check_after_db"]).to_csv(s, index=False)
    with pytest.raises(SchemaError, match="slm_check_after_db"):
        cal.build_table(r, s, d)


def test_cli_writes_table_and_refuses_bad_input(tmp_path: Path) -> None:
    r, s, d = synthetic_study(tmp_path, {"A10": 3.0})
    out = tmp_path / "table.json"
    argv = ["--readings", str(r), "--sessions", str(s), "--devices", str(d), "--out", str(out)]
    assert cal.main(argv) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["schema_version"] == 1
    pd.read_csv(r).assign(rep=0).to_csv(r, index=False)
    out.unlink()
    assert cal.main(argv) == 2
    assert not out.exists()


# ----------------------------------------------------------------------------- site plan


def synthetic_cells(seed: int = 0, n: int = 3000) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    i = rng.integers(2700, 2830, n)
    j = rng.integers(9500, 9700, n)
    df = pd.DataFrame({"i": i, "j": j}).drop_duplicates().reset_index(drop=True)
    df["x"], df["y"] = (df["i"] + 0.5) * 150, (df["j"] + 0.5) * 150
    df["lon"], df["lat"] = 80.2 + df["i"] * 1e-6, 13.0 + df["j"] * 1e-6
    k = len(df)
    df["data_status"] = rng.choice(cp.STATUSES, k, p=[0.05, 0.15, 0.8])
    df["zone"] = rng.choice(cp.ZONES, k, p=[0.1, 0.7, 0.1, 0.1])
    df["zone_basis"] = "assumed"
    df["road_dist_m"] = rng.uniform(0, 900, k)
    df["road_band"] = [cp.road_band(v) for v in df["road_dist_m"]]
    df["road_name"], df["road_class"] = "", "tertiary"
    df["laeq_day"] = np.where(df["data_status"] == "measured", rng.uniform(50, 85, k), np.nan)
    df["laeq_night"] = np.nan
    df["n_tracks"] = 0
    df["level_band"] = [
        cp.level_band(v) if s == "measured" else "unmeasured"
        for v, s in zip(df["laeq_day"], df["data_status"], strict=True)
    ]
    df["cell_key"] = [f"{a}:{b}" for a, b in zip(df["i"], df["j"], strict=True)]
    return df


STATIONS = pd.DataFrame(
    {
        "station": ["A", "B", "C", "D", "E", "F"],
        "zone": ["silence", "residential", "commercial", "industrial", "commercial", "silence"],
        "lat": [13.01, 13.02, 13.03, 13.04, 13.05, 13.06],
        "lon": [80.21, 80.22, 80.23, 80.24, 80.25, 80.26],
    }
)


def test_site_plan_is_deterministic_and_stratified() -> None:
    cells, city = synthetic_cells(), CITIES["chennai"]
    a = cp.plan_sites(cells, STATIONS, city, n=36, seed=1, min_spacing_m=600)
    b = cp.plan_sites(cells, STATIONS, city, n=36, seed=1, min_spacing_m=600)
    c = cp.plan_sites(cells, STATIONS, city, n=36, seed=2, min_spacing_m=600)
    pd.testing.assert_frame_equal(a, b)
    assert not a["cell_key"].equals(c["cell_key"])
    main = a[a["role"] != "reserve"]
    assert len(main) == 36
    assert (main["role"] == "cpcb").sum() == 5
    # one CPCB site per zone class before any zone repeats
    assert set(main.loc[main["role"] == "cpcb", "zone"]) == set(cp.ZONES)
    strata = main[main["role"] == "primary"]["stratum"].value_counts()
    assert len(strata) == 12 and strata.min() >= 2 and strata.max() <= 3
    prim = cells.set_index("cell_key").loc[main.loc[main["role"] == "primary", "cell_key"]]
    xy = prim[["x", "y"]].to_numpy()
    d = np.sqrt(((xy[:, None] - xy[None]) ** 2).sum(-1)) + np.eye(len(xy)) * 1e9
    assert d.min() >= 600
    res = a[a["role"] == "reserve"]
    assert set(res["replaces"]) <= set(main["site_id"])


def test_allocation_redistributes_from_small_strata() -> None:
    alloc = cp._allocate({"big": 100, "tiny": 1, "mid": 10}, 9)
    assert alloc == {"big": 4, "tiny": 1, "mid": 4}
    assert sum(cp._allocate({"a": 2, "b": 1}, 10).values()) == 3


@pytest.mark.skipif(
    not (REPO / "data/snapshots/osm_chennai_roads.geojson").exists(), reason="no snapshots"
)
def test_committed_chennai_plan_matches_code() -> None:
    plan_path = REPO / "data/field/site_plan.csv"
    if not plan_path.exists():
        pytest.skip("site plan not generated")
    city = CITIES["chennai"]
    cells = cp.candidate_cells(REPO / "data", city)
    plan = cp.plan_sites(cells, cp.cpcb_sites(REPO / "data", city), city, n=36, seed=1)
    committed = pd.read_csv(plan_path, dtype={"cell_key": str})
    assert list(plan["site_id"]) == list(committed["site_id"])
    assert list(plan["cell_key"]) == list(committed["cell_key"])


# ----------------------------------------------------------------------------- evaluation


def _visit(
    vid: str, site: str, start: datetime, minutes: float, laeq: float, **kw: object
) -> dict[str, object]:
    row: dict[str, object] = {
        "visit_id": vid,
        "site_id": site,
        "start_local": start.isoformat(),
        "end_local": (start + timedelta(minutes=minutes)).isoformat(),
        "period": "day" if 6 <= start.hour < 22 else "night",
        "laeq_db": round(laeq, 2),
        "lafmax_db": "",
        "la10_db": "",
        "la90_db": "",
        "slm_model": "Synth SLM",
        "slm_class": "1",
        "calibrator_level_db": 94.0,
        "cal_before_db": 94.0,
        "cal_after_db": 94.1,
        "height_m": 1.4,
        "windscreen": "yes",
        "wind_ms": 1.0,
        "rain": "none",
        "road_dry": "yes",
        "dominant_sources": "traffic",
        "operator": "TT",
        "valid": "yes",
        "notes": "synthetic",
    }
    row.update(kw)
    return row


def synthetic_campaign(
    tmp: Path, bias: float, n_sites: int = 30, seed: int = 0
) -> tuple[Path, Path]:
    rng = np.random.default_rng(seed)
    visits, preds = [], []
    for k in range(n_sites):
        site = f"CHE-{k + 1:02d}"
        true_day, true_night = rng.uniform(55, 80), rng.uniform(45, 70)
        for v in range(2):
            day = datetime(2027, 1, 10 + v, 10, 0, tzinfo=IST)
            night = datetime(2027, 1, 10 + v, 23, 0, tzinfo=IST)
            visits.append(_visit(f"{site}-D{v}", site, day, 20, true_day + rng.normal(0, 1.5)))
            visits.append(_visit(f"{site}-N{v}", site, night, 20, true_night + rng.normal(0, 1.5)))
        for period, t in (("day", true_day), ("night", true_night)):
            p = t + bias + rng.normal(0, 1.0)
            preds.append(
                {
                    "site_id": site,
                    "period": period,
                    "pred_db": round(p, 2),
                    "pred_sd_db": 2.0,
                    "pred_lo90_db": round(p - 3.3, 2),
                    "pred_hi90_db": round(p + 3.3, 2),
                    "lat": 13.0,
                    "lon": 80.2,
                    "retrieved_at": FROZEN,
                }
            )
    return _write(tmp / "field_visits.csv", visits), _write(tmp / "predictions.csv", preds)


def test_evaluation_recovers_known_bias(tmp_path: Path) -> None:
    v, p = synthetic_campaign(tmp_path, bias=3.0)
    res = cp.evaluate(v, p, None, None)
    for period in ("day", "night"):
        m = res["by_period"][period]["api"]
        assert m["n_sites"] == 30
        assert m["bias_db"] == pytest.approx(3.0, abs=0.7)
        lo, hi = m["ci95"]["bias"]
        assert lo <= 3.0 <= hi
        assert m["rmse_db"] >= abs(m["bias_db"])
        assert 0 <= m["coverage90"]["rate"] <= 1
    assert res["repeat_visit_sd_db"]["pooled"] == pytest.approx(1.5, abs=0.6)
    unbiased = cp.evaluate(*synthetic_campaign(tmp_path, bias=0.0, seed=3), None, None)
    assert unbiased["by_period"]["day"]["api"]["coverage90"]["rate"] > 0.6


def test_short_and_bad_visits_are_excluded(tmp_path: Path) -> None:
    v, p = synthetic_campaign(tmp_path, bias=0.0, n_sites=6)
    df = pd.read_csv(v)
    extra = [
        _visit("X1", "CHE-01", datetime(2027, 1, 12, 10, tzinfo=IST), 10, 99.0),
        _visit("X2", "CHE-01", datetime(2027, 1, 12, 11, tzinfo=IST), 20, 99.0, rain="rain"),
        _visit("X3", "CHE-01", datetime(2027, 1, 12, 12, tzinfo=IST), 20, 99.0, cal_after_db=95.0),
    ]
    pd.concat([df, pd.DataFrame(extra)]).to_csv(v, index=False)
    res = cp.evaluate(v, p, None, None)
    assert res["n_visits_used"] == len(df)
    assert sum(res["excluded_visits"].values()) == 3


def test_visit_across_period_boundary_is_rejected(tmp_path: Path) -> None:
    v, p = synthetic_campaign(tmp_path, bias=0.0, n_sites=2)
    df = pd.read_csv(v)
    bad = _visit("X1", "CHE-01", datetime(2027, 1, 12, 21, 50, tzinfo=IST), 20, 60.0)
    pd.concat([df, pd.DataFrame([bad])]).to_csv(v, index=False)
    with pytest.raises(SchemaError, match="straddles"):
        cp.evaluate(v, p, None, None)


def test_report_parsing_builds_gaussian_interval() -> None:
    rep = {
        "day": {"level_db": 70.0, "uncertainty_db": 2.0, "limit_db": 55, "confidence": "medium"},
        "night": {"level_db": None, "uncertainty_db": 6.0, "limit_db": 45},
    }
    rows = cp.predictions_from_report("CHE-01", 13.0, 80.2, rep)
    assert rows[0]["pred_lo90_db"] == pytest.approx(66.7, abs=0.05)
    assert rows[0]["pred_hi90_db"] == pytest.approx(73.3, abs=0.05)
    assert rows[1]["pred_db"] is None and rows[1]["pred_lo90_db"] is None


# ----------------------------------------------------------------------------- calibration statistics


def _clustered_readings(
    rng: np.random.Generator, k: int, m: int, sigma_b: float, sigma_w: float, offset: float
) -> pd.DataFrame:
    """SLM − phone differences: offset + session effect + reading noise (synthetic)."""
    u = rng.normal(0, sigma_b, k)
    return pd.DataFrame(
        {
            "session_id": np.repeat([f"S{i}" for i in range(k)], m),
            "diff": offset + np.repeat(u, m) + rng.normal(0, sigma_w, k * m),
        }
    )


def test_t_over_session_means_covers_and_bootstrap_undercovers() -> None:
    """Seeded simulation, 4 sessions × 6 readings, between- and within-session SD 1 dB.

    The primary interval (t over session means, df = k − 1) should cover the true offset about
    95% of the time. The percentile cluster bootstrap, kept as a secondary number, covers far
    less with so few sessions (about 0.8 here) — which is why it is no longer primary."""
    rng = np.random.default_rng(12345)
    truth, reps = 5.0, 1000
    hit_t = hit_boot = 0
    for _ in range(reps):
        d = _clustered_readings(rng, k=4, m=6, sigma_b=1.0, sigma_w=1.0, offset=truth)
        t = cal._t_interval(d.groupby("session_id")["diff"].mean().to_numpy())
        assert t is not None and t["df"] == 3
        hit_t += t["ci95"][0] <= truth <= t["ci95"][1]
        b = cal._ci_boot_sessions(d, rng, 500)
        assert b is not None
        hit_boot += b[0] <= truth <= b[1]
    cov_t, cov_boot = hit_t / reps, hit_boot / reps
    assert 0.93 <= cov_t <= 0.97
    assert cov_boot < 0.90
    assert cov_boot < cov_t - 0.05


def test_offset_se_and_interval_come_from_session_means(tmp_path: Path) -> None:
    r, s, d = synthetic_study(tmp_path, {"A10": 4.0})
    m = cal.build_table(r, s, d)["models"][0]
    rd = pd.read_csv(r)
    diff = rd["slm_laeq_db"] - rd["phone_laeq_db"]
    means = diff.groupby(rd["session_id"]).mean().to_numpy()
    se = means.std(ddof=1) / np.sqrt(len(means))
    half = stats_t_975(len(means) - 1) * se
    assert m["offset_db"] == pytest.approx(means.mean(), abs=0.01)
    assert m["se_db"] == pytest.approx(se, abs=0.001)
    assert m["ci95_db"] == pytest.approx([means.mean() - half, means.mean() + half], abs=0.01)
    # one unit of the model: unit-to-unit spread unknown, and said so
    assert m["unit_to_unit_sd_db"] is None and m["unit_to_unit"] == "unknown (1 unit)"
    assert "unknown" in m["single_reading_sd_basis"]
    assert "1 SD" in m["single_reading_sd_meaning"]


def stats_t_975(df: int) -> float:
    from scipy import stats

    return float(stats.t.ppf(0.975, df))


def test_two_units_add_unit_to_unit_spread(tmp_path: Path) -> None:
    r, s, d = synthetic_study(tmp_path, {"A10": 4.0, "A10-second-unit": 6.0})
    dev = pd.read_csv(d, dtype=str, keep_default_na=False)
    dev["model"] = "A10"  # two physical phones of the same model, 2 dB apart (synthetic)
    dev.to_csv(d, index=False)
    m = cal.build_table(r, s, d)["models"][0]
    assert m["n_devices"] == 2 and m["unit_to_unit"] == "measured"
    assert m["unit_to_unit_sd_db"] == pytest.approx(np.sqrt(2.0), abs=0.5)
    assert m["single_reading_sd_db"] >= m["unit_to_unit_sd_db"]
    assert "unit-to-unit" in m["single_reading_sd_basis"]


def test_single_session_has_no_primary_interval(tmp_path: Path) -> None:
    r, s, d = synthetic_study(tmp_path, {"A10": 3.0}, sessions_per_env=1)
    rd = pd.read_csv(r)
    rd[rd["session_id"] == "S01"].to_csv(r, index=False)
    m = cal.build_table(r, s, d)["models"][0]
    assert m["ci95_db"] is None and m["se_db"] is None
    assert m["single_reading_sd_db"] is None
    assert m["status"] == "provisional"


def test_linearity_false_alarm_rate_is_nominal() -> None:
    """Seeded simulation of a perfectly linear phone (slope 1) with session effects.

    Regressing session means (df = n − 2) flags non-linearity about 5% of the time; the old
    OLS over clustered readings flagged it far more often."""
    rng = np.random.default_rng(777)
    p = cal.Params()
    reps, alarms, alarms_readings = 1000, 0, 0
    envs = list(ENV_LEVEL.items()) * 2  # 6 sessions, 2 per environment
    for _ in range(reps):
        rows = []
        for k, (env, base) in enumerate(envs):
            u = rng.normal(0, 1.0)
            slm = base + rng.normal(0, 3, 6)
            phone = slm - 4.0 - u + rng.normal(0, 1.0, 6)
            rows += [
                {"session_id": f"S{k}", "environment": env, "slm_laeq_db": a, "phone_raw_db": b}
                for a, b in zip(slm, phone, strict=True)
            ]
        d = pd.DataFrame(rows)
        lin = cal._linearity(d, p)
        assert lin["assessed"] and lin["df"] == 4 and lin["unit"] == "session means"
        alarms += not lin["single_offset_adequate"]
        old = stats_linregress(d["phone_raw_db"], d["slm_laeq_db"])
        alarms_readings += not (old[0] <= 1.0 <= old[1])
    assert 0.025 <= alarms / reps <= 0.08
    assert alarms_readings / reps > 0.12  # the clustered-OLS check it replaces


def stats_linregress(x: pd.Series, y: pd.Series) -> tuple[float, float]:
    from scipy import stats

    fit = stats.linregress(x, y)
    half = float(stats.t.ppf(0.975, len(x) - 2) * fit.stderr)
    return float(fit.slope) - half, float(fit.slope) + half


# ----------------------------------------------------------------------------- evaluation (fixes)


def test_zero_valid_visits_returns_empty_results(tmp_path: Path) -> None:
    v, p = synthetic_campaign(tmp_path, bias=0.0, n_sites=3)
    pd.read_csv(v).assign(rain="rain").to_csv(v, index=False)
    res = cp.evaluate(v, p, None, None)
    assert res["n_visits_used"] == 0
    assert res["by_period"] == {} and res["by_stratum"] == {} and res["site_periods"] == []
    assert any("no valid visits" in w for w in res["warnings"])
    assert list(cp.site_period_levels(pd.DataFrame()).columns) == list(cp.SITE_PERIOD_COLUMNS)


def test_predictions_must_be_frozen_before_the_first_visit(tmp_path: Path) -> None:
    v, p = synthetic_campaign(tmp_path, bias=0.0, n_sites=3)
    late = pd.read_csv(p)
    late.loc[0, "retrieved_at"] = "2027-01-10T12:00:00+05:30"  # after the first visit
    late.to_csv(p, index=False)
    with pytest.raises(SchemaError, match="frozen before fieldwork"):
        cp.evaluate(v, p, None, None)
    pd.read_csv(p).drop(columns=["retrieved_at"]).to_csv(p, index=False)
    with pytest.raises(SchemaError, match="retrieved_at"):
        cp.evaluate(v, p, None, None)


def test_period_uses_indian_local_time_whatever_the_offset(tmp_path: Path) -> None:
    v, p = synthetic_campaign(tmp_path, bias=0.0, n_sites=2)
    df = pd.read_csv(v)
    # 17:00 UTC = 22:30 IST: a night visit, even though the UTC clock says afternoon
    start = datetime(2027, 1, 12, 17, 0, tzinfo=ZoneInfo("UTC"))
    extra = _visit("X1", "CHE-01", start, 20, 60.0, period="night")
    pd.concat([df, pd.DataFrame([extra])]).to_csv(v, index=False)
    res = cp.evaluate(v, p, None, None)
    assert res["n_visits_used"] == len(df) + 1
    bad = _visit("X2", "CHE-01", start, 20, 60.0, period="day")
    pd.concat([df, pd.DataFrame([bad])]).to_csv(v, index=False)
    with pytest.raises(SchemaError, match="IST"):
        cp.evaluate(v, p, None, None)


def test_wet_road_excluded_and_unmeasured_wind_counted(tmp_path: Path) -> None:
    v, p = synthetic_campaign(tmp_path, bias=0.0, n_sites=4)
    df = pd.read_csv(v)
    df.loc[0, "road_dry"] = "no"
    df.loc[1, "wind_ms"] = np.nan
    df.to_csv(v, index=False)
    res = cp.evaluate(v, p, None, None)
    assert res["excluded_visits"] == {"wet road surface": 1}
    assert res["n_visits_used_wind_not_measured"] == 1


def _plan_for(sites: list[str], basis: str, zone: str = "residential") -> pd.DataFrame:
    return pd.DataFrame(
        {
            "site_id": sites,
            "stratum": "no_data|" + zone,
            "zone": zone,
            "zone_basis": basis,
            "lat": 13.0,
            "lon": 80.2,
        }
    )


def test_exceedance_skips_assumed_zones_unless_observed(tmp_path: Path) -> None:
    v, p = synthetic_campaign(tmp_path, bias=0.0, n_sites=6)
    sites = [f"CHE-{k:02d}" for k in range(1, 7)]
    plan = tmp_path / "plan.csv"
    _plan_for(sites, "assumed").to_csv(plan, index=False)
    res = cp.evaluate(v, p, plan, None)
    ex = res["by_period"]["day"]["api"]["exceedance_agreement"]
    assert ex["n"] == 0 and ex["n_excluded_assumed_zone"] == 6
    assert "both_exceed" not in ex
    fs = pd.DataFrame(
        {
            "site_id": sites[:2],
            "lat": 13.0,
            "lon": 80.2,
            "gps_accuracy_m": 5,
            "location_desc": "synthetic",
            "reflect_m": 2,
            "road_dist_observed_m": 30,
            "zone_observed": "commercial",
            "permission": "not_needed",
            "photo_refs": "",
            "notes": "",
        }
    )
    fs_path = tmp_path / "field_sites.csv"
    fs.to_csv(fs_path, index=False)
    res = cp.evaluate(v, p, plan, fs_path)
    ex = res["by_period"]["day"]["api"]["exceedance_agreement"]
    assert ex["n"] == 2 and ex["n_excluded_assumed_zone"] == 4
    assert sum(ex[k] for k in ("both_exceed", "model_only", "measured_only", "neither")) == 2
    assert "indicative" in ex["caveat"] and "16 h" not in json.dumps(res)


def _offline_rows(sites: pd.DataFrame) -> pd.DataFrame:
    """Synthetic predictor: mean 60/50 dB, latent SD 2 / 5 dB, nugget variance 4 dB²."""

    def make(level: float, latent: float):  # type: ignore[no-untyped-def]
        def fn(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
            lat = np.full(len(x), latent)
            return np.full(len(x), level), lat, np.sqrt(lat**2 + 4.0)

        return fn

    grid = cp.MetricGrid(CITIES["chennai"].utm_epsg)
    return cp.offline_prediction_rows(
        sites,
        grid,
        {"day": make(60.0, 2.0), "night": make(50.0, 5.0)},
        4.5,
        {"day": {"kernel": "synthetic"}, "night": {"kernel": "synthetic"}},
        {"snapshot_sha256": "0" * 64, "git_sha": "abc", "retrieved_at": FROZEN},
    )


def test_offline_rows_flag_masking_and_load_as_predictions(tmp_path: Path) -> None:
    sites = pd.DataFrame(
        {"site_id": ["CHE-01", "CHE-02"], "lat": [13.05, 13.06], "lon": [80.24, 80.25]}
    )
    rows = _offline_rows(sites)
    assert len(rows) == 4
    day = rows[rows["period"] == "day"].iloc[0]
    night = rows[rows["period"] == "night"].iloc[0]
    assert day["pred_sd_db"] == pytest.approx(np.sqrt(8.0), abs=0.01)
    assert day["latent_sd_db"] == 2.0 and day["masked"] == "no"
    assert (
        night["pred_sd_db"] == pytest.approx(np.sqrt(29.0), abs=0.01) and night["masked"] == "yes"
    )
    assert night["pred_db"] == 50.0  # unmasked: the level is kept even where the app hides it
    assert day["pred_hi90_db"] - day["pred_lo90_db"] == pytest.approx(
        2 * cp.Z90 * np.sqrt(8.0), abs=0.02
    )
    assert {"snapshot_sha256", "git_sha", "retrieved_at", "kernel", "mask_sd_db"} <= set(rows)
    assert cp.masked_summary(rows) == {"day": "0 of 2", "night": "2 of 2"}
    path = tmp_path / "predictions_offline.csv"
    rows.to_csv(path, index=False)
    loaded = load_predictions(path)
    assert set(loaded["masked"]) == {"yes", "no"}


def load_predictions(path: Path) -> pd.DataFrame:
    from decibreath.field._schema import load

    return load(path, cp.PREDICTION_COLUMNS)


def test_evaluate_scores_masked_api_and_unmasked_offline(tmp_path: Path) -> None:
    v, p = synthetic_campaign(tmp_path, bias=0.0, n_sites=6)
    api = pd.read_csv(p)
    api.loc[api["period"] == "night", ["pred_db", "pred_lo90_db", "pred_hi90_db"]] = np.nan
    api.to_csv(p, index=False)  # the app masked every night value
    sites = pd.DataFrame(
        {"site_id": [f"CHE-{k:02d}" for k in range(1, 7)], "lat": 13.0, "lon": 80.2}
    )
    off = tmp_path / "predictions_offline.csv"
    _offline_rows(sites).to_csv(off, index=False)
    res = cp.evaluate(v, p, None, None, predictions_offline_path=off)
    night = res["by_period"]["night"]
    assert night["api"]["n_with_prediction"] == 0 and night["api"]["share_masked"] == 1.0
    assert night["offline_unmasked"]["n_with_prediction"] == 6
    assert night["offline_unmasked"]["n_app_would_mask"] == 6
    cov = night["offline_unmasked"]["coverage90"]
    assert cov["n"] == 6 and "predictive SD" in cov["interval"]
    assert res["by_stratum"]["all"]["day"]["offline_unmasked"]["n_sites"] == 6
    sp = res["site_periods"][0]
    assert {"api_pred_db", "offline_pred_db", "offline_app_would_mask"} <= set(sp)
    assert "offline_unmasked" in res["prediction_sets"]


def test_field_sites_override_plan_coordinates(tmp_path: Path) -> None:
    plan = tmp_path / "site_plan.csv"
    pd.DataFrame(
        {
            "site_id": ["CHE-01", "CHE-02"],
            "role": "cpcb",
            "lat": [13.07, 13.08],
            "lon": [80.26, 80.27],
        }
    ).to_csv(plan, index=False)
    fs = tmp_path / "field_sites.csv"
    pd.DataFrame({"site_id": ["CHE-01"], "lat": [13.0712], "lon": [80.2611]}).to_csv(
        fs, index=False
    )
    sites = cp.load_sites(plan, fs)
    one = sites.set_index("site_id")
    assert (one.loc["CHE-01", "lat"], one.loc["CHE-01", "lon"]) == (13.0712, 80.2611)
    assert one.loc["CHE-01", "coord_source"] == "field_sites (recorded GPS)"
    assert one.loc["CHE-02", "coord_source"] == "site_plan"
    assert (
        cp.load_sites(plan, tmp_path / "absent.csv")["coord_source"].tolist() == ["site_plan"] * 2
    )
    pd.DataFrame({"site_id": ["CHE-99"], "lat": [13.0], "lon": [80.2]}).to_csv(fs, index=False)
    with pytest.raises(SchemaError, match="CHE-99"):
        cp.load_sites(plan, fs)


def test_git_sha_prefers_ci_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DECIBREATH_GIT_SHA", "deadbeef")
    monkeypatch.setenv("GITHUB_SHA", "merge-commit")
    assert cp.git_sha() == ("deadbeef", "DECIBREATH_GIT_SHA")
    monkeypatch.delenv("DECIBREATH_GIT_SHA")
    assert cp.git_sha() == ("merge-commit", "GITHUB_SHA")


@pytest.mark.skipif(
    not (REPO / "data/snapshots/osm_chennai_roads.geojson").exists(), reason="no snapshots"
)
def test_committed_plan_has_a_reserve_for_every_stratified_site() -> None:
    plan = pd.read_csv(REPO / "data/field/site_plan.csv", dtype={"site_id": str})
    primaries = set(plan.loc[plan["role"] == "primary", "site_id"])
    assert primaries == set(plan.loc[plan["role"] == "reserve", "replaces"])
    fallback = plan[plan["notes"].fillna("").str.startswith("Fallback reserve")]
    assert set(fallback["replaces"]) == {"CHE-13", "CHE-14"}
    assert (fallback["zone"] == "industrial").all()


def test_data_dictionary_and_templates_match_the_specs() -> None:
    from decibreath.field import dictionary

    assert dictionary.stale() == []


# ----------------------------------------------------------------------------- GP (needs sklearn)


def _sklearn_usable() -> bool:
    """scikit-learn installed *and* loadable (some locked-down machines block its DLLs)."""
    try:
        from sklearn.gaussian_process import GaussianProcessRegressor

        GaussianProcessRegressor().fit([[0.0], [1.0]], [0.0, 1.0])
    except ImportError:
        return False
    return True


needs_sklearn = pytest.mark.skipif(not _sklearn_usable(), reason="scikit-learn not usable here")


@needs_sklearn
def test_gp_predictor_separates_latent_and_predictive_sd() -> None:
    from decibreath.ml import interpolate

    rng = np.random.default_rng(3)
    x, y = rng.uniform(0, 5000, 60), rng.uniform(0, 5000, 60)
    level = 60 + 5 * np.sin(x / 1500) + rng.normal(0, 2, 60)
    surf = interpolate.fit(interpolate.Observations.crowd(x, y, level, np.full(60, 3.0)))
    xs, ys = np.array([2500.0, 50_000.0]), np.array([2500.0, 50_000.0])
    mean, latent, pred = cp.gp_predictor(surf)(xs, ys)
    m_ref, sd_ref = surf.predict(xs, ys)
    np.testing.assert_allclose(mean, m_ref)
    np.testing.assert_allclose(pred, sd_ref)  # predictive SD is what the app reports
    nugget = cp._white_noise_variance(surf.gp.kernel_)
    assert nugget > 0
    np.testing.assert_allclose(pred**2 - latent**2, nugget, rtol=1e-6)
    assert pred[1] > pred[0]  # far from the data: wider


@pytest.mark.skipif(
    not (REPO / "data/snapshots/noisecapture_chennai.csv.gz").exists(), reason="no snapshots"
)
@needs_sklearn
def test_predict_offline_on_the_committed_snapshot() -> None:
    from decibreath.ml import interpolate

    sites = cp.load_sites(REPO / "data/field/site_plan.csv")
    rows, info = cp.predict_offline(REPO / "data", CITIES["chennai"], sites)
    assert len(rows) == 2 * len(sites)
    manifest = json.loads((REPO / "data/snapshots/manifest.json").read_text(encoding="utf-8"))
    assert info["snapshot_sha256"] == manifest["noisecapture"]["chennai"]["sha256"]
    have = rows[rows["pred_db"].notna()]
    assert len(have) and set(have["masked"]) <= {"yes", "no"}
    clear = have[(have["pred_sd_db"] - interpolate.MASK_STD_DB).abs() > 0.01]  # 2-dp rounding
    assert (clear["masked"] == "yes").tolist() == (
        clear["pred_sd_db"] > interpolate.MASK_STD_DB
    ).tolist()
    assert (have["latent_sd_db"] <= have["pred_sd_db"] + 1e-9).all()
    assert rows["retrieved_at"].notna().all() and rows["git_sha"].notna().all()
