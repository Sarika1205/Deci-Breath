"""India-wide walking routes: measured-cell scoring, honest comparisons, limits and failures.

Runs without a database or network: stub router, a tiny synthetic India data directory and an
injected air service. Every level here is invented test data."""

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_air_service import Clock, FakeGrid, grid_data

from decibreath.air.points import Point
from decibreath.air.service import AirService, get_air_service
from decibreath.air.settings import AirSettings
from decibreath.api.routes import places as places_route
from decibreath.api.routes import routing as routing_route
from decibreath.config import get_settings
from decibreath.db import get_db
from decibreath.services import routing

# Two points in Lucknow, about 1.6 km apart (lon, lat).
A = (80.9400, 26.8400)
B = (80.9500, 26.8520)
REAL_CLIENT = httpx.Client
AIR_PTS = [Point(26.85, 80.95, "Lucknow"), Point(28.61, 77.21, "New Delhi")]


def _line_cells(level_day: float | None, level_night: float | None, n: int = 20) -> list[Any]:
    """Cells every ~80 m along the straight line A→B (what the stub's direct route follows)."""
    return [
        [
            round(A[0] + (B[0] - A[0]) * k / n, 5),
            round(A[1] + (B[1] - A[1]) * k / n, 5),
            level_day,
            level_night,
            2,
            1,
        ]
        for k in range(n + 1)
    ]


def _write_india(root: Path, rows: list[Any]) -> Path:
    (root / "cells").mkdir(parents=True)
    place = {
        "id": "lucknow",
        "name": "Lucknow",
        "state": "Uttar Pradesh",
        "kind": "district",
        "tier": "measured",
        "bbox": [80.93, 26.83, 80.96, 26.86],
        "centroid": [80.945, 26.845],
        "aliases": [],
        "stats": {"tracks": 3},
    }
    (root / "places.json").write_text(json.dumps({"places": [place]}), "utf-8")
    (root / "SOURCE.json").write_text(json.dumps({"attribution": "test"}), "utf-8")
    cols = ["lon", "lat", "laeq_day", "laeq_night", "n_tracks_day", "n_tracks_night"]
    doc = {"columns": cols, "place_id": "lucknow", "rows": rows}
    (root / "cells" / "lucknow.json").write_text(json.dumps(doc), "utf-8")
    return root


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    store: dict[str, Any] = {}
    for mod in (routing,):
        monkeypatch.setattr(mod, "cache_get", lambda k: store.get(k))
        monkeypatch.setattr(mod, "cache_set", lambda k, v, ttl: store.__setitem__(k, v))


def _air(ready: bool = True) -> AirService:
    svc = AirService(AirSettings(), FakeGrid(grid_data(len(AIR_PTS))), None, AIR_PTS, clock=Clock())
    if ready:
        svc.refresh()
    return svc


def _client(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, rows: list[Any], air: AirService
) -> TestClient:
    monkeypatch.setenv("DECIBREATH_INDIA_DATA", str(_write_india(tmp_path / "india", rows)))
    app = FastAPI()
    app.include_router(routing_route.router, prefix="/api/v1")

    def no_db() -> Iterator[None]:
        yield None

    app.dependency_overrides[get_db] = no_db
    app.dependency_overrides[get_air_service] = lambda: air
    return TestClient(app)


def _get(c: TestClient, a: tuple[float, float], b: tuple[float, float], when: str = "day") -> Any:
    return c.get(
        "/api/v1/routes/quiet",
        params={
            "origin": f"{a[0]:.4f},{a[1]:.4f}",
            "destination": f"{b[0]:.4f},{b[1]:.4f}",
            "when": when,
        },
    )


# ------------------------------------------------------------------------------ scoring


def test_cell_sampler_matches_only_within_half_a_cell() -> None:
    s = routing.CellSampler([[80.0, 26.0, 60.0], [80.01, 26.0, None]])
    import numpy as np

    lons = np.array([80.0, 80.0005, 80.002, 80.01])  # 0 m, ~50 m, ~200 m, at the None cell
    lats = np.array([26.0, 26.0, 26.0, 26.0])
    assert s(lons, lats) == [60.0, 60.0, None, None]
    assert s.matched == {0}
    assert routing.CellSampler([])(lons, lats) == [None] * 4


def test_measured_routes_compare_only_with_enough_coverage() -> None:
    out = routing.measured_routes(
        A, B, [[r[0], r[1], r[2]] for r in _line_cells(64.0, 55.0)], "day"
    )
    assert out["basis"] == "measured"
    routes = out["routes"]
    assert len(routes) == 2
    direct = next(r for r in routes if "fastest" in r["tags"])
    assert direct["coverage"] > 0.9
    assert direct["exposure_leq_db"] == pytest.approx(64.0, abs=0.1)
    assert direct["measured_cells"] >= 15
    other = next(r for r in routes if r is not direct)
    assert other["coverage"] < routing.MIN_COMPARE_COVERAGE
    # Only one route has enough data, so nothing is called "quietest" or "quieter".
    assert all("quietest" not in r["tags"] for r in routes)
    assert all(r["quieter_by_db"] is None for r in routes)
    assert other["comparable"] is False and direct["comparable"] is True


def test_measured_routes_without_any_data_still_route() -> None:
    out = routing.measured_routes(A, B, [], "night")
    assert out["routes"]
    for r in out["routes"]:
        assert r["exposure_leq_db"] is None and r["coverage"] == 0.0
        assert r["loud_share"] is None and r["measured_cells"] == 0
        assert r["quieter_by_db"] is None
    assert [t for r in out["routes"] for t in r["tags"]] == ["fastest"]


def test_rank_tags_quietest_only_among_comparable_routes() -> None:
    def r(dur: int, leq: float | None, cov: float) -> dict[str, Any]:
        return {"duration_s": dur, "exposure_leq_db": leq, "coverage": cov}

    ranked = routing.rank([r(600, 66.0, 0.9), r(700, 60.0, 0.8), r(650, 50.0, 0.2)])
    assert ranked[0]["tags"] == ["quietest"] and ranked[0]["exposure_leq_db"] == 60.0
    assert ranked[0]["quieter_by_db"] == 6.0
    assert ranked[1]["tags"] == ["fastest"]
    assert ranked[2]["quieter_by_db"] is None  # 20% coverage: not compared
    # Much slower routes are never recommended.
    slow = routing.rank([r(600, 66.0, 0.9), r(1200, 50.0, 0.9)])
    assert slow[0]["tags"] == ["fastest", "quietest"]
    assert routing.rank([]) == []


# ------------------------------------------------------------------------------ router


def _mock_osrm(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    monkeypatch.setattr(get_settings(), "router", "osrm")
    monkeypatch.setattr(routing, "_throttle", lambda: None)

    def client(**kw: Any) -> httpx.Client:
        return REAL_CLIENT(transport=httpx.MockTransport(handler), **kw)

    monkeypatch.setattr(routing.httpx, "Client", client)


def test_osrm_no_route_is_empty_not_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(400, json={"code": "NoRoute", "message": "Impossible route"})

    _mock_osrm(monkeypatch, handler)
    assert routing._osrm([A, B], alternatives=True) == []
    assert "/route/v1/foot/80.94000,26.84000;80.95000,26.85200" in str(seen[0].url)
    assert seen[0].url.params["alternatives"] == "3"
    assert seen[0].headers["user-agent"] == get_settings().http_user_agent


def test_osrm_server_error_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_osrm(monkeypatch, lambda req: httpx.Response(503, text="busy"))
    with pytest.raises(httpx.HTTPStatusError):
        routing._osrm([A, B], alternatives=True)
    _mock_osrm(monkeypatch, lambda req: httpx.Response(400, text="not json"))
    with pytest.raises(httpx.HTTPStatusError):
        routing._osrm([A, B], alternatives=True)


def test_throttle_spaces_real_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    sleeps: list[float] = []
    monkeypatch.setattr(routing.time, "sleep", sleeps.append)
    monkeypatch.setattr(routing, "_last_call", routing.time.monotonic())
    routing._throttle()
    assert sleeps and 0.9 < sleeps[0] <= 1.0


# ------------------------------------------------------------------------------ endpoint


def test_endpoint_outside_modelled_cities_uses_measured_cells_and_air(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = _client(tmp_path, monkeypatch, _line_cells(64.0, None), _air())
    r = _get(c, A, B, "day")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["basis"] == "measured" and body["band"] == "day"
    assert body["routes"][0]["geometry"]["coordinates"][0] == [A[0], A[1]]
    assert max(x["coverage"] for x in body["routes"]) > 0.9
    air = body["air"]
    assert air["status"] == "ok" and air["provenance"] == "modelled"
    assert isinstance(air["naqi"], int) and air["grid_points"] == 1
    # Night has no measured levels in these cells: same routes, no noise data claimed.
    night = _get(c, A, B, "night").json()
    assert all(x["coverage"] == 0.0 and x["exposure_leq_db"] is None for x in night["routes"])


def test_endpoint_air_warming_up_and_missing_india_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = _client(tmp_path, monkeypatch, [], _air(ready=False))
    monkeypatch.setenv("DECIBREATH_INDIA_DATA", str(tmp_path / "nowhere"))
    r = _get(c, A, B)
    assert r.status_code == 200, r.text
    assert r.json()["air"] == {"status": "warming_up"}
    assert all(x["coverage"] == 0.0 for x in r.json()["routes"])


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ((-0.1, 51.5), (-0.11, 51.51)),  # London
        (A, (80.95, 5.0)),  # one end at sea, south of India
        (A, (81.2, 26.84)),  # ~25 km away in a straight line
        (A, (80.9401, 26.8401)),  # the same spot
    ],
)
def test_endpoint_rejects_unwalkable_requests(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, a: Any, b: Any
) -> None:
    c = _client(tmp_path, monkeypatch, [], _air())
    r = _get(c, a, b)
    assert r.status_code == 422, r.text
    assert isinstance(r.json()["detail"], str)


def test_endpoint_router_down_is_502_and_no_route_is_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    c = _client(tmp_path, monkeypatch, [], _air())
    _mock_osrm(monkeypatch, lambda req: httpx.Response(502, text="bad gateway"))
    r = _get(c, A, B)
    assert r.status_code == 502
    assert "routing service" in r.json()["detail"]
    _mock_osrm(monkeypatch, lambda req: httpx.Response(400, json={"code": "NoRoute"}))
    r = _get(c, A, B)
    assert r.status_code == 200
    assert r.json()["routes"] == [] and r.json()["air"] is None


def test_store_all_rows_reads_every_place(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "DECIBREATH_INDIA_DATA", str(_write_india(tmp_path / "i", _line_cells(1, 2, 3)))
    )
    assert len(places_route.get_store().all_rows()) == 4


def test_endpoint_inside_a_modelled_city_scores_on_the_surface(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from test_stubs import ADYAR, T_NAGAR, _flat_raster

    c = _client(tmp_path, monkeypatch, [], _air())
    monkeypatch.setattr(routing_route, "_modelled_raster", lambda db, a, b, band: _flat_raster(62))
    body = _get(c, T_NAGAR, ADYAR).json()
    assert body["basis"] == "modelled"
    assert {"fastest", "quietest"} <= {t for r in body["routes"] for t in r["tags"]}
    assert all(r["basis"] == "modelled" for r in body["routes"])


def test_modelled_city_without_a_model_falls_back_to_measured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi import HTTPException
    from test_stubs import ADYAR, T_NAGAR

    def not_built(db: Any, city_id: str) -> Any:
        raise HTTPException(503, "The model for this city is still being built.")

    monkeypatch.setattr(routing_route, "current_run", not_built)
    assert routing_route._modelled_raster(None, T_NAGAR, ADYAR, "day") is None
    # Different cities, or outside any city: no surface, no database call.
    assert routing_route._modelled_raster(None, T_NAGAR, A, "day") is None
    assert routing_route._modelled_raster(None, A, B, "day") is None
