"""AirService: snapshot building, partial merges, retries, budget, single flight, staleness, cache."""

import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from decibreath.air import cpcb, points
from decibreath.air.openmeteo import IST, VARIABLES, GridData
from decibreath.air.points import Point
from decibreath.air.service import AirService, advice, haversine_km
from decibreath.air.settings import AirSettings, load_settings

NOW = datetime(2026, 12, 20, 8, 30, tzinfo=UTC)  # 14:00 IST
PTS = [Point(28.61, 77.21, "New Delhi"), Point(19.08, 72.88, "Mumbai"), Point(13.0, 80.0)]


def grid_data(
    n: int,
    ok: Sequence[bool] | None = None,
    pm25: float = 100.0,
    start: datetime | None = None,
    hours: int = 72,
) -> GridData:
    start = start or datetime(2026, 12, 19, 0, 0, tzinfo=IST)
    times = [start + timedelta(hours=h) for h in range(hours)]
    mask = np.array(ok if ok is not None else [True] * n, dtype=bool)
    values = {}
    for key in VARIABLES.values():
        v = np.full((n, hours), 20.0)
        if key == "pm25":
            v[:] = pm25
        if key == "co":
            v[:] = 500.0  # µg/m³ → 0.5 mg/m³
        v[~mask] = np.nan
        values[key] = v
    return GridData(times=times, values=values, ok=mask, calls=1)


def subset(data: GridData, rows: Sequence[int]) -> GridData:
    """The rows of a full-grid GridData that a fetch of ``rows`` would return."""
    idx = list(rows)
    return GridData(
        times=data.times,
        values={k: v[idx] for k, v in data.values.items()},
        ok=data.ok[idx],
        calls=data.calls,
        errors=list(data.errors),
        failed=None if data.failed is None else data.failed[idx],
        locations=len(idx),
    )


class FakeGrid:
    """Returns ``data`` (built for every point) restricted to the requested points."""

    def __init__(self, data: GridData | Exception, delay: float = 0.0) -> None:
        self.data = data
        self.delay = delay
        self.calls = 0
        self.requested: list[list[int]] = []

    def fetch(
        self,
        pts: Sequence[tuple[float, float]],
        past_days: int = 1,
        forecast_days: int = 3,
        *,
        labels: Sequence[int] | None = None,
    ) -> GridData:
        self.calls += 1
        rows = list(labels) if labels is not None else list(range(len(pts)))
        self.requested.append(rows)
        if self.delay:
            time.sleep(self.delay)
        if isinstance(self.data, Exception):
            raise self.data
        return subset(self.data, rows)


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
    clock = Clock()
    grid = FakeGrid(grid_data(len(PTS)))
    svc = make(grid, clock=clock)
    svc.refresh()
    first = svc.snapshot
    grid.data = RuntimeError("upstream down")
    assert svc.refresh() is False
    assert svc.snapshot is first
    assert svc.status == "degraded"
    assert any("upstream down" in e for e in svc.errors)
    assert svc.failed.all()
    # Retried after AIR_RETRY_MINUTES, not on the very next wake and not 6 h later.
    assert not svc.grid_due()
    clock.t = NOW + timedelta(minutes=30)
    assert svc.grid_due()


def test_partial_result_is_merged_point_by_point() -> None:
    clock = Clock()
    grid = FakeGrid(grid_data(len(PTS), pm25=100.0))
    svc = make(grid, clock=clock, stale_hours=9.0)
    svc.refresh()
    first = svc.snapshot
    assert first is not None
    # Six hours later only New Delhi comes back; the batch with Mumbai and point 2 got 429.
    clock.t = NOW + timedelta(hours=6)
    partial = grid_data(
        len(PTS), ok=[True, False, False], pm25=50.0, start=datetime(2026, 12, 19, 6, tzinfo=IST)
    )
    partial.failed = np.array([False, True, True])
    partial.errors.append("points 1-2: HTTP 429 (rate limited)")
    grid.data = partial
    assert svc.refresh() is True  # any new data replaces the snapshot
    snap = svc.snapshot
    assert snap is not None and snap is not first
    h = svc.latest_hour_index()
    assert h is not None and snap.times[h].isoformat() == "2026-12-20T20:00:00+05:30"
    assert snap.conc["pm25"][0, h] == 50.0  # new series
    assert snap.conc["pm25"][1, h] == 100.0  # previous series kept, realigned to the new axis
    assert snap.ok.all()
    assert snap.fetched[0] == clock.t.timestamp()
    assert snap.fetched[1] == snap.fetched[2] == NOW.timestamp()
    assert svc.status == "degraded"
    assert any("points 1-2: HTTP 429" in e for e in svc.errors)
    assert any("2 of 3 points not refreshed" in e for e in svc.errors)
    g = svc.grid_payload()
    assert g["refresh"]["failed_ranges"] == ["1-2"]
    assert g["refresh"]["failed_points"] == 2
    assert g["generated_at"] == NOW.isoformat()  # the oldest point's fetch time
    assert g["latest_fetched_at"] == clock.t.isoformat()
    assert [p["stale"] for p in g["points"]] == [False, False, False]
    assert g["points"][1]["fetched_at"] == NOW.isoformat()
    # Mumbai's own data is now 10 h old: it alone is flagged stale.
    clock.t = NOW + timedelta(hours=10)
    g = svc.grid_payload()
    assert [p["stale"] for p in g["points"]] == [False, True, True]
    assert g["stale"] is True and g["refresh"]["stale_points"] == 2
    mumbai = svc.at_payload(19.08, 72.88)
    assert mumbai["stale"] is True and mumbai["generated_at"] == NOW.isoformat()
    assert mumbai["modelled"]["stale"] is True
    assert any("could not be refreshed" in n for n in mumbai["notes"])
    delhi = svc.at_payload(28.61, 77.21)
    assert delhi["stale"] is False
    assert delhi["generated_at"] == (NOW + timedelta(hours=6)).isoformat()


def test_failed_points_are_retried_sooner_with_backoff() -> None:
    clock = Clock()
    grid = FakeGrid(grid_data(len(PTS)))
    partial = grid_data(len(PTS), ok=[True, False, True])
    partial.failed = np.array([False, True, False])
    grid.data = partial
    svc = make(grid, clock=clock, retry_minutes=30.0, fetch_hours=6.0)
    assert svc.refresh_if_due() is True
    assert grid.requested[-1] == [0, 1, 2]
    assert svc.next_grid_attempt_at() == NOW + timedelta(minutes=30)
    assert svc.next_wake_s() == pytest.approx(30 * 60 + 1)
    clock.t = NOW + timedelta(minutes=29)
    assert svc.refresh_if_due() is False and grid.calls == 1  # backing off
    # Still failing at 30 min: only point 1 is asked for, and the next wait doubles.
    clock.t = NOW + timedelta(minutes=30)
    grid.data = partial
    svc.refresh_if_due()
    assert grid.requested[-1] == [1]
    assert svc.failures == 2
    assert svc.next_grid_attempt_at() == clock.t + timedelta(minutes=60)
    clock.t += timedelta(minutes=60)
    grid.data = grid_data(len(PTS), pm25=80.0)
    assert svc.refresh_if_due() is True
    assert grid.requested[-1] == [1]
    assert svc.failures == 0 and not svc.failed.any()
    assert svc.status == "ok"
    snap = svc.snapshot
    assert snap is not None
    assert snap.fetched[1] == clock.t.timestamp() and snap.fetched[0] == NOW.timestamp()
    # The next full refresh is 6 h after the last one that brought data.
    assert svc.next_grid_attempt_at() == NOW + timedelta(hours=6)
    clock.t = NOW + timedelta(hours=6)
    svc.refresh_if_due()
    assert grid.requested[-1] == [0, 1, 2]


def test_retry_backoff_is_capped_at_the_fetch_interval() -> None:
    svc = make(retry_minutes=30.0, fetch_hours=2.0)
    svc.failures = 10
    assert svc.retry_delay() == timedelta(hours=2)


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
    # 3 used: only 2 of the next 3 points fit; the third is deferred and retried later.
    assert svc.refresh() is True
    assert grid.requested[-1] == [0, 1]
    assert list(svc.failed) == [False, False, True]
    assert any("budget" in e and "1 of 3 points deferred" in e for e in svc.errors)
    assert svc.grid_payload()["refresh"]["calls_last_24h"] == 5
    assert svc.refresh() is False  # nothing left
    assert grid.calls == 2
    clock.t = NOW + timedelta(hours=25)
    assert svc.refresh() is True


def test_all_points_failing_keeps_the_schedule_on_a_full_refresh() -> None:
    clock = Clock()
    nothing = grid_data(len(PTS), ok=[False, False, False])
    nothing.errors.append("points 0-2: HTTP 429: Daily API request limit exceeded.")
    svc = make(FakeGrid(nothing), clock=clock)
    assert svc.refresh_if_due() is False
    assert svc.snapshot is None and svc.last_full_at is None
    clock.t = NOW + timedelta(minutes=30)
    plan = svc.grid_plan()
    assert plan is not None and list(plan) == [0, 1, 2]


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
        "fetched_at",
        "stale",
    }
    assert p["fetched_at"] == NOW.isoformat() and p["stale"] is False
    # Early hours lack 16 h of data → no index.
    assert svc.grid_payload(0)["points"][0]["naqi"] is None


def test_advice_covers_every_category() -> None:
    from decibreath.air.naqi import CATEGORIES

    assert advice(None) is None
    for c in CATEGORIES:
        a = advice(c)
        assert a is not None and a["health_statement"] and a["suggestion"]


def test_haversine() -> None:
    assert haversine_km(28.61, 77.21, 19.08, 72.88) == pytest.approx(1150, rel=0.02)


def test_missing_points_file(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing() -> tuple[Point, ...]:
        raise FileNotFoundError("data/air/points.json not found")

    monkeypatch.setattr("decibreath.air.service.bundled_points", missing)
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
    from decibreath.air.service import decode_snapshot, encode_snapshot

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
    from decibreath.air import db_store

    clock = Clock()
    svc = make(clock=clock, cache_db=True)
    svc.refresh()
    assert svc.snapshot is not None
    newer = svc.snapshot.generated_at
    db_store.save(newer - timedelta(hours=7), b"older")  # an older write must not win
    warm = make(FakeGrid(RuntimeError("never called")), cache_db=True)
    assert warm.snapshot is not None and warm.snapshot.generated_at == newer


def test_database_cache_failure_is_not_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    from decibreath.air import db_store

    def boom(*_: object) -> None:
        raise RuntimeError("db down")

    monkeypatch.setattr(db_store, "save", boom)
    monkeypatch.setattr(db_store, "load", boom)
    monkeypatch.setattr(db_store, "save_state", boom)
    monkeypatch.setattr(db_store, "load_state", boom)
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


def test_forecast_reports_the_real_horizon() -> None:
    # Data runs to 23:00 IST on the 21st; it is 14:00 IST on the 20th → 33 h ahead, not 48.
    svc = make()
    svc.refresh()
    out = svc.at_payload(28.61, 77.21)
    assert out["forecast_hours"] == len(out["forecast"]) == 33
    assert out["forecast_until"] == "2026-12-21T23:00:00+05:30"
    # Three forecast days from the fetch day cover 48 h.
    longer = make(FakeGrid(grid_data(len(PTS), hours=96)))
    longer.refresh()
    assert longer.at_payload(28.61, 77.21)["forecast_hours"] == 48


def test_budget_and_failures_survive_a_restart(tmp_path: Path) -> None:
    clock = Clock()
    partial = grid_data(len(PTS), ok=[True, False, False])
    partial.failed = np.array([False, True, True])
    partial.errors.append("points 1-2: HTTP 429 (rate limited)")
    svc = make(FakeGrid(partial), clock=clock, cache_dir=tmp_path, daily_location_budget=4)
    svc.refresh_if_due()
    assert (tmp_path / "air_refresh_state.json").is_file()
    clock.t = NOW + timedelta(minutes=5)
    grid = FakeGrid(grid_data(len(PTS)))
    warm = make(grid, clock=clock, cache_dir=tmp_path, daily_location_budget=4)
    assert warm.snapshot is not None
    assert list(warm.failed) == [False, True, True]
    assert warm.failures == 1 and warm.status == "degraded"
    assert warm.grid_payload()["refresh"]["calls_last_24h"] == 3
    assert not warm.grid_due()  # the retry back-off is remembered too
    clock.t = NOW + timedelta(minutes=30)
    warm.refresh_if_due()
    assert grid.requested == [[1]]  # only 1 call left in the budget
    assert any("1 of 2 points deferred" in e for e in warm.errors)
    # Usage older than 24 h is dropped on load.
    clock.t = NOW + timedelta(hours=25)
    later = make(FakeGrid(grid_data(len(PTS))), clock=clock, cache_dir=tmp_path)
    assert later.grid_payload()["refresh"]["calls_last_24h"] == 0


def test_state_for_another_points_file_is_ignored(tmp_path: Path) -> None:
    svc = make(cache_dir=tmp_path)
    svc.refresh()
    other = AirService(
        AirSettings(cache_dir=tmp_path),
        FakeGrid(grid_data(2)),
        None,
        PTS[:2],
        clock=Clock(),
    )
    assert other.snapshot is None  # built for three points, not two
    assert other.failures == 0 and other.last_full_at is None
    assert other.grid_due()


def test_old_snapshot_without_fetch_times_decodes(tmp_path: Path) -> None:
    from decibreath.air.service import decode_snapshot, encode_snapshot

    svc = make()
    svc.refresh()
    assert svc.snapshot is not None
    svc.snapshot.fetched_at = None  # as in blobs written before per-point merging
    svc.snapshot.__post_init__()
    back = decode_snapshot(encode_snapshot(svc.snapshot))
    assert back.fetched[0] == NOW.timestamp()


def test_database_state_survives_a_restart(clean_db: None) -> None:
    clock = Clock()
    partial = grid_data(len(PTS), ok=[True, True, False])
    partial.failed = np.array([False, False, True])
    svc = make(FakeGrid(partial), clock=clock, cache_db=True)
    svc.refresh_if_due()
    warm = make(FakeGrid(RuntimeError("never called")), clock=clock, cache_db=True)
    assert list(warm.failed) == [False, False, True]
    assert warm.grid_payload()["refresh"]["calls_last_24h"] == 3
    assert warm.snapshot is not None and warm.snapshot.ok.sum() == 2


# --- the published mirror (GitHub Actions) is read before spending the shared IP's quota ---


def _published(clock: Clock) -> bytes:
    from decibreath.air.service import encode_snapshot

    src = make(clock=clock)
    src.refresh()
    assert src.snapshot is not None
    return encode_snapshot(src.snapshot)


def test_fresh_mirror_is_adopted_without_calling_open_meteo() -> None:
    clock = Clock()
    blob = _published(clock)
    clock.t = NOW + timedelta(hours=1)
    grid = FakeGrid(RuntimeError("must not be called"))
    svc = make(grid, clock=clock)
    svc.mirror_fetch = lambda: blob
    assert svc.refresh() is True
    assert grid.calls == 0
    assert svc.status == "ok"
    assert svc.grid_payload()["points"][0]["naqi"] == 233
    assert not svc.grid_due()  # due again only when the published data turns fetch_hours old


def test_old_or_foreign_or_broken_mirror_falls_back_to_open_meteo() -> None:
    clock = Clock()
    blob = _published(clock)
    clock.t = NOW + timedelta(hours=7)  # older than fetch_hours (6)
    for fetch in (lambda: blob, lambda: b"not a zip", lambda: None):
        grid = FakeGrid(grid_data(len(PTS)))
        svc = make(grid, clock=clock)
        svc.mirror_fetch = fetch
        assert svc.refresh() is True
        assert grid.calls == 1

    def boom() -> bytes:
        raise RuntimeError("raw.githubusercontent.com down")

    grid = FakeGrid(grid_data(len(PTS)))
    svc = make(grid, clock=Clock())
    svc.mirror_fetch = boom
    assert svc.refresh() is True and grid.calls == 1

    other = AirService(AirSettings(), FakeGrid(grid_data(2)), None, PTS[:2], clock=Clock())
    other.mirror_fetch = lambda: _published(Clock())  # built for 3 points, not 2
    assert other.refresh() is True and other.grid_client.calls == 1  # type: ignore[union-attr]


def test_mirror_never_replaces_newer_data() -> None:
    clock = Clock()
    blob = _published(clock)
    clock.t = NOW + timedelta(hours=2)
    svc = make(clock=clock)
    svc.refresh()  # our own data, fetched 2 h after the mirror's
    ours = svc.snapshot
    svc.mirror_fetch = lambda: blob
    assert svc._adopt_mirror(clock(), []) is False
    assert svc.snapshot is ours


def test_mirror_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    from decibreath.air.settings import DEFAULT_MIRROR_URL

    monkeypatch.delenv("AIR_MIRROR_URL", raising=False)
    monkeypatch.setenv("ENV", "test")
    assert load_settings().mirror_url is None
    monkeypatch.setenv("ENV", "prod")
    assert load_settings().mirror_url == DEFAULT_MIRROR_URL
    monkeypatch.setenv("AIR_MIRROR_URL", "")  # an empty line in an uploaded .env: still the default
    assert load_settings().mirror_url == DEFAULT_MIRROR_URL
    monkeypatch.setenv("AIR_MIRROR_URL", "off")
    assert load_settings().mirror_url is None


def test_publish_cli_writes_a_loadable_snapshot(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from decibreath.air import publish
    from decibreath.air.service import decode_snapshot

    monkeypatch.setattr(
        AirService, "from_settings", classmethod(lambda cls, s: make(clock=Clock()))
    )
    out = tmp_path / "air_snapshot.npz"
    assert publish.main([str(out)]) == 0
    assert len(decode_snapshot(out.read_bytes()).points) == len(PTS)
    assert '"refreshed": 3' in out.with_suffix(".json").read_text(encoding="utf-8")

    monkeypatch.setattr(
        AirService,
        "from_settings",
        classmethod(lambda cls, s: make(FakeGrid(RuntimeError("429")), clock=Clock())),
    )
    assert publish.main([str(tmp_path / "none.npz")]) == 1


def test_mirror_is_polled_during_a_retry_backoff() -> None:
    """After Open-Meteo refused us, a newly published copy is picked up within minutes,
    not at the next back-off attempt (which may be hours away)."""
    clock = Clock()
    grid = FakeGrid(RuntimeError("HTTP 429: Daily API request limit exceeded"))
    svc = make(grid, clock=clock)
    svc.mirror_fetch = lambda: None  # nothing published yet
    svc.refresh_if_due()
    assert svc.snapshot is None and grid.calls == 1
    assert svc.next_wake_s() <= 600
    clock.t = NOW + timedelta(minutes=11)
    blob = _published(Clock(NOW + timedelta(minutes=10)))
    svc.mirror_fetch = lambda: blob
    assert svc.grid_plan() is None  # still inside the back-off window
    assert svc.refresh_if_due() is True
    assert grid.calls == 1  # Open-Meteo was not asked again
    assert svc.status == "ok" and svc.snapshot is not None
    assert svc.errors == []
    calls: list[int] = []
    svc.mirror_fetch = lambda: calls.append(1) or blob  # type: ignore[func-returns-value]
    svc.refresh_if_due()
    assert calls == []  # fresh data: no more polling
