"""AirService: snapshot building, degraded mode, circuit breaker, single flight, staleness, cache."""

import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from maunam.air import cpcb, points
from maunam.air.openmeteo import IST, VARIABLES, GridData
from maunam.air.points import Point
from maunam.air.service import AirService, advice, haversine_km
from maunam.air.settings import AirSettings, load_settings

NOW = datetime(2026, 12, 20, 8, 30, tzinfo=UTC)  # 14:00 IST
PTS = [Point(28.61, 77.21, "New Delhi"), Point(19.08, 72.88, "Mumbai"), Point(13.0, 80.0)]


def grid_data(
    n: int, ok: Sequence[bool] | None = None, pm25: float = 100.0, start: datetime | None = None
) -> GridData:
    start = start or datetime(2026, 12, 19, 0, 0, tzinfo=IST)
    times = [start + timedelta(hours=h) for h in range(72)]
    mask = np.array(ok if ok is not None else [True] * n, dtype=bool)
    values = {}
    for key in VARIABLES.values():
        v = np.full((n, 72), 20.0)
        if key == "pm25":
            v[:] = pm25
        if key == "co":
            v[:] = 500.0  # µg/m³ → 0.5 mg/m³
        v[~mask] = np.nan
        values[key] = v
    return GridData(times=times, values=values, ok=mask, calls=1)


class FakeGrid:
    def __init__(self, data: GridData | Exception, delay: float = 0.0) -> None:
        self.data = data
        self.delay = delay
        self.calls = 0

    def fetch(
        self, pts: Sequence[tuple[float, float]], past_days: int = 1, forecast_days: int = 2
    ) -> GridData:
        self.calls += 1
        if self.delay:
            time.sleep(self.delay)
        if isinstance(self.data, Exception):
            raise self.data
        return self.data


class FakeCpcb:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail

    def fetch(self) -> list[cpcb.Station]:
        if self.fail:
            raise RuntimeError("boom with key k-123")
        return [
            cpcb.Station(
                "ITO, Delhi - CPCB",
                "Delhi",
                "Delhi",
                28.63,
                77.24,
                "2026-12-20T13:00:00+05:30",
                {"pm25": {"min": 150.0, "max": 320.0, "avg": 260.0}},
            )
        ]


class Clock:
    def __init__(self, t: datetime = NOW) -> None:
        self.t = t

    def __call__(self) -> datetime:
        return self.t


def make(
    grid: FakeGrid | None = None,
    station: FakeCpcb | None = None,
    clock: Clock | None = None,
    **settings: object,
) -> AirService:
    return AirService(
        AirSettings(**settings),  # type: ignore[arg-type]
        grid or FakeGrid(grid_data(len(PTS))),
        station,
        PTS,
        clock=clock or Clock(),
    )


def test_refresh_builds_snapshot_and_naqi() -> None:
    svc = make()
    assert svc.status == "warming_up"
    assert svc.refresh() is True
    assert svc.status == "ok"
    assert not svc.stale()
    h = svc.latest_hour_index()
    snap = svc.snapshot
    assert snap is not None and h is not None
    assert snap.times[h].isoformat() == "2026-12-20T14:00:00+05:30"
    # pm25 100 → 233; others 20 → small. CO converted to mg/m³.
    assert snap.naqi[0, h] == 233
    assert snap.pollutants[snap.prominent[0, h]] == "pm25"
    assert snap.conc["co"][0, h] == pytest.approx(0.5)


def test_failure_keeps_last_good_snapshot_as_degraded() -> None:
    grid = FakeGrid(grid_data(len(PTS)))
    svc = make(grid)
    svc.refresh()
    first = svc.snapshot
    grid.data = RuntimeError("upstream down")
    assert svc.refresh() is False
    assert svc.snapshot is first
    assert svc.status == "degraded"
    assert any("upstream down" in e for e in svc.errors)
    assert svc.grid_due()  # a failed grid refresh is retried on the next wake


def test_circuit_breaker_needs_half_the_points() -> None:
    grid = FakeGrid(grid_data(len(PTS)))
    svc = make(grid)
    svc.refresh()
    first = svc.snapshot
    grid.data = grid_data(len(PTS), ok=[True, False, False])
    assert svc.refresh() is False
    assert svc.snapshot is first
    assert any("33%" in e for e in svc.errors)
    # At or above half the points, the snapshot is replaced (degraded if errors were reported).
    partial = grid_data(len(PTS), ok=[True, True, False])
    partial.errors.append("points 2-2: HTTP 503")
    grid.data = partial
    assert svc.refresh() is True
    assert svc.snapshot is not first
    assert svc.status == "degraded"


def test_no_snapshot_when_first_refresh_fails() -> None:
    svc = make(FakeGrid(grid_data(len(PTS), ok=[False, False, False])))
    assert svc.refresh() is False
    assert svc.snapshot is None
    assert svc.status == "warming_up"
    assert svc.stale()


def test_single_flight_refresh() -> None:
    grid = FakeGrid(grid_data(len(PTS)), delay=0.3)
    svc = make(grid)
    results: list[bool] = []
    threads = [threading.Thread(target=lambda: results.append(svc.refresh())) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert grid.calls == 1
    assert sorted(results) == [False, False, False, False, True]


def test_stale_after_the_configured_hours_and_fetch_due() -> None:
    clock = Clock()
    svc = make(clock=clock, stale_hours=3.0, fetch_hours=6.0)
    svc.refresh()
    assert not svc.grid_due()
    clock.t = NOW + timedelta(hours=3, minutes=1)
    assert svc.stale()
    assert not svc.grid_due()
    clock.t = NOW + timedelta(hours=6)
    assert svc.grid_due()


def test_refresh_if_due_skips_open_meteo_but_refreshes_cpcb() -> None:
    grid = FakeGrid(grid_data(len(PTS)))
    svc = make(grid, FakeCpcb())
    svc.refresh_if_due()
    svc.refresh_if_due()
    assert grid.calls == 1
    assert svc.stations is not None


def test_daily_location_budget() -> None:
    clock = Clock()
    grid = FakeGrid(grid_data(len(PTS)))
    svc = make(grid, clock=clock, daily_location_budget=5)
    svc.refresh()
    assert svc.refresh() is False  # 3 used, 3 more would exceed 5
    assert grid.calls == 1
    assert any("budget" in e for e in svc.errors)
    clock.t = NOW + timedelta(hours=25)
    assert svc.refresh() is True


def test_cpcb_failure_is_degraded_and_redacts_key() -> None:
    svc = AirService(
        AirSettings(datagov_api_key="k-123"),
        FakeGrid(grid_data(len(PTS))),
        FakeCpcb(fail=True),
        PTS,
        clock=Clock(),
    )
    svc.refresh()
    assert svc.status == "degraded"
    assert svc.snapshot is not None
    assert not any("k-123" in e for e in svc.errors)


def test_disk_cache_round_trip(tmp_path: Path) -> None:
    svc = make(cache_dir=tmp_path)
    svc.refresh()
    assert (tmp_path / "air_snapshot.npz").is_file()
    warm = make(FakeGrid(RuntimeError("never called")), cache_dir=tmp_path)
    assert warm.snapshot is not None
    assert svc.snapshot is not None
    assert warm.snapshot.times == svc.snapshot.times
    assert np.array_equal(warm.snapshot.naqi, svc.snapshot.naqi, equal_nan=True)
    assert warm.snapshot.points[0].name == "New Delhi"
    assert warm.grid_payload()["points"][0]["naqi"] == 233


def test_corrupt_cache_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "air_snapshot.npz").write_bytes(b"not a zip")
    assert make(cache_dir=tmp_path).snapshot is None


def test_at_payload_nearest_point_forecast_and_measured() -> None:
    svc = make(station=FakeCpcb())
    svc.refresh()
    out = svc.at_payload(28.65, 77.25)
    m = out["modelled"]
    assert m["provenance"] == "modelled"
    assert m["grid_point"]["name"] == "New Delhi"
    assert 0 < m["distance_km"] < 10
    assert m["naqi"] == 233 and m["category"] == "poor"
    assert len(out["forecast"]) <= 48
    assert out["forecast"][0]["hour"] == "2026-12-20T15:00:00+05:30"
    assert out["measured"]["provenance"] == "measured"
    assert out["measured"]["distance_km"] < 25
    assert "reduce prolonged" in out["advice"]["suggestion"]
    assert len(out["attribution"]) == 2
    # Far from any station → measured is null with a note.
    far = svc.at_payload(13.0, 80.0)
    assert far["measured"] is None
    assert any("No CPCB station" in n for n in far["notes"])


def test_at_payload_without_cpcb() -> None:
    svc = make()
    svc.refresh()
    out = svc.at_payload(13.0, 80.0)
    assert out["measured"] is None
    assert any("not configured" in n for n in out["notes"])
    assert svc.stations_payload() == {
        "configured": False,
        "provenance": "measured",
        "fetched_at": None,
        "values_are": cpcb.VALUE_KIND,
        "attribution": None,
        "items": [],
    }


def test_grid_payload_shape() -> None:
    svc = make()
    svc.refresh()
    g = svc.grid_payload()
    assert g["provenance"] == "modelled"
    assert g["resolution_deg"] == 0.4
    assert g["hour"] == g["latest_hour"] == "2026-12-20T14:00:00+05:30"
    p = g["points"][0]
    assert set(p) == {
        "lat",
        "lon",
        "name",
        "naqi",
        "category",
        "prominent",
        "pm25",
        "pm10",
        "no2",
        "o3",
        "so2",
        "co",
    }
    # Early hours lack 16 h of data → no index.
    assert svc.grid_payload(0)["points"][0]["naqi"] is None


def test_advice_covers_every_category() -> None:
    from maunam.air.naqi import CATEGORIES

    assert advice(None) is None
    for c in CATEGORIES:
        a = advice(c)
        assert a is not None and a["health_statement"] and a["suggestion"]


def test_haversine() -> None:
    assert haversine_km(28.61, 77.21, 19.08, 72.88) == pytest.approx(1150, rel=0.02)


def test_missing_points_file(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing() -> tuple[Point, ...]:
        raise FileNotFoundError("data/air/points.json not found")

    monkeypatch.setattr("maunam.air.service.bundled_points", missing)
    svc = AirService(AirSettings(), FakeGrid(grid_data(0)), None, clock=Clock())
    assert svc.refresh() is False
    assert svc.status == "warming_up"
    assert any("points" in e for e in svc.errors)


def test_background_refresher_runs_once_and_stops() -> None:
    grid = FakeGrid(grid_data(len(PTS)))
    svc = make(grid)
    svc.start()
    for _ in range(100):
        if svc.snapshot is not None:
            break
        time.sleep(0.02)
    svc.stop()
    assert grid.calls == 1


def test_settings_from_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("ENV", "test")
    monkeypatch.delenv("AIR_REFRESH", raising=False)
    assert load_settings().refresh_enabled is False
    monkeypatch.setenv("AIR_REFRESH", "1")
    monkeypatch.setenv("AIR_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("DATAGOV_API_KEY", " abc ")
    monkeypatch.setenv("AIR_BATCH_SIZE", "500")
    s = load_settings()
    assert s.refresh_enabled is True
    assert s.cache_dir == tmp_path
    assert s.datagov_api_key == "abc"
    assert s.batch_size == 100
    monkeypatch.setenv("AIR_REFRESH", "0")
    assert load_settings().refresh_enabled is False
    svc = AirService.from_settings(s)
    assert svc.configured_cpcb


def test_bundled_points_file() -> None:
    pts = points.bundled_points()
    assert 1000 <= len(pts) <= 1500
    assert all(points.in_india_bounds(p.lat, p.lon) for p in pts)
    named = {p.name for p in pts if p.name}
    assert {"New Delhi", "Mumbai", "Chennai", "Kolkata", "Bengaluru"} <= named


def test_build_points_uses_the_outline() -> None:
    square = {
        "features": [
            {
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[76.9, 27.9], [78.1, 27.9], [78.1, 29.1], [76.9, 29.1]]],
                }
            }
        ]
    }
    pts = points.build_points(square)
    grid = [(p.lat, p.lon) for p in pts if p.name is None]
    assert sorted(grid) == [(lat, lon) for lat in (28.0, 28.5, 29.0) for lon in (77.0, 77.5, 78.0)]
    assert len(pts) - len(grid) == len(points.CITIES)


def test_write_and_load_points(tmp_path: Path) -> None:
    out = tmp_path / "p.json"
    points.write_points([Point(10.0, 77.0), Point(11.0, 78.0, "X")], {"outline_sha256": "x"}, out)
    assert points.load_points(out) == [Point(10.0, 77.0), Point(11.0, 78.0, "X")]


def test_encode_decode_round_trip_and_garbage() -> None:
    from maunam.air.service import decode_snapshot, encode_snapshot

    svc = make()
    svc.refresh()
    assert svc.snapshot is not None
    back = decode_snapshot(encode_snapshot(svc.snapshot))
    assert back.generated_at == svc.snapshot.generated_at
    assert np.array_equal(back.naqi, svc.snapshot.naqi, equal_nan=True)
    with pytest.raises(ValueError, match="not a snapshot"):
        decode_snapshot(b"not a zip")


def test_database_cache_survives_a_restart(clean_db: None) -> None:
    """Render's free tier sleeps: a new process must serve the stored snapshot, not warm up."""
    svc = make(cache_db=True)
    svc.refresh()
    warm = make(FakeGrid(RuntimeError("never called")), cache_db=True)
    assert warm.snapshot is not None
    assert svc.snapshot is not None
    assert warm.snapshot.generated_at == svc.snapshot.generated_at
    assert warm.status == "ok"
    assert not warm.grid_due()  # fresh enough: no Open-Meteo call on wake-up
    assert warm.grid_payload()["points"][0]["naqi"] == 233


def test_database_cache_keeps_the_newer_snapshot(clean_db: None) -> None:
    from maunam.air import db_store

    clock = Clock()
    svc = make(clock=clock, cache_db=True)
    svc.refresh()
    assert svc.snapshot is not None
    newer = svc.snapshot.generated_at
    db_store.save(newer - timedelta(hours=7), b"older")  # an older write must not win
    warm = make(FakeGrid(RuntimeError("never called")), cache_db=True)
    assert warm.snapshot is not None and warm.snapshot.generated_at == newer


def test_database_cache_failure_is_not_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    from maunam.air import db_store

    def boom(*_: object) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(db_store, "save", boom)
    monkeypatch.setattr(db_store, "load", boom)
    svc = make(cache_db=True)
    assert svc.snapshot is None
    assert svc.refresh() is True
    assert svc.status == "ok"


def test_cache_db_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AIR_CACHE_DB", raising=False)
    monkeypatch.setenv("ENV", "test")
    assert load_settings().cache_db is False
    monkeypatch.setenv("ENV", "prod")
    assert load_settings().cache_db is True
    monkeypatch.setenv("AIR_CACHE_DB", "0")
    assert load_settings().cache_db is False
