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

from maunam.cities import CITIES
from maunam.field import calibration as cal
from maunam.field import campaign as cp
from maunam.field._schema import SchemaError

IST = ZoneInfo("Asia/Kolkata")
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
        assert m["ci95_basis"] == "bootstrap over sessions"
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
                }
            )
    return _write(tmp / "field_visits.csv", visits), _write(tmp / "predictions.csv", preds)


def test_evaluation_recovers_known_bias(tmp_path: Path) -> None:
    v, p = synthetic_campaign(tmp_path, bias=3.0)
    res = cp.evaluate(v, p, None, None)
    for period in ("day", "night"):
        m = res["by_period"][period]
        assert m["n_sites"] == 30
        assert m["bias_db"] == pytest.approx(3.0, abs=0.7)
        lo, hi = m["ci95"]["bias"]
        assert lo <= 3.0 <= hi
        assert m["rmse_db"] >= abs(m["bias_db"])
        assert 0 <= m["coverage90"]["rate"] <= 1
    assert res["repeat_visit_sd_db"]["pooled"] == pytest.approx(1.5, abs=0.6)
    unbiased = cp.evaluate(*synthetic_campaign(tmp_path, bias=0.0, seed=3), None, None)
    assert unbiased["by_period"]["day"]["coverage90"]["rate"] > 0.6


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
