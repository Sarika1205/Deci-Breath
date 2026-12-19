"""Air routes with an injected fake service (no database, no network)."""

from collections.abc import Iterator
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_air_service import PTS, Clock, FakeCpcb, FakeGrid, grid_data

from maunam.air.service import AirService, get_air_service
from maunam.air.settings import AirSettings
from maunam.api.routes import air


@pytest.fixture
def service() -> AirService:
    return AirService(AirSettings(), FakeGrid(grid_data(len(PTS))), FakeCpcb(), PTS, clock=Clock())


@pytest.fixture
def client(service: AirService, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("AIR_REFRESH", "0")
    app = FastAPI()
    app.include_router(air.router, prefix="/api/v1")
    app.dependency_overrides[get_air_service] = lambda: service
    with TestClient(app) as c:  # runs the (disabled) lifespan too
        yield c


def test_warming_up_before_first_snapshot(client: TestClient) -> None:
    for path in ("/api/v1/air/grid", "/api/v1/air/at?lat=28.6&lon=77.2"):
        r = client.get(path)
        assert r.status_code == 503, path
        assert r.json()["status"] == "warming_up"


def test_grid(client: TestClient, service: AirService) -> None:
    service.refresh()
    r = client.get("/api/v1/air/grid")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=300, stale-while-revalidate=600"
    body = r.json()
    assert body["provenance"] == "modelled"
    assert body["model"] == "CAMS global via Open-Meteo"
    assert "Copernicus" in body["attribution"] and "Open-Meteo" in body["attribution"]
    assert body["status"] == "ok" and body["stale"] is False
    assert len(body["points"]) == len(PTS)
    assert body["points"][0]["naqi"] == 233


def test_grid_hour_parameter(client: TestClient, service: AirService) -> None:
    service.refresh()
    r = client.get("/api/v1/air/grid", params={"hour": "2026-12-21T02:00:00+05:30"})
    assert r.status_code == 200
    assert r.json()["hour"] == "2026-12-21T02:00:00+05:30"
    # Naive times are read as IST.
    assert client.get("/api/v1/air/grid?hour=2026-12-21T02:00").status_code == 200
    assert client.get("/api/v1/air/grid?hour=2030-01-01T00:00").status_code == 422
    assert client.get("/api/v1/air/grid?hour=2026-12-19T00:00").status_code == 422  # no index yet
    assert client.get("/api/v1/air/grid?hour=yesterday").status_code == 422


def test_at(client: TestClient, service: AirService) -> None:
    service.refresh()
    r = client.get("/api/v1/air/at", params={"lat": 28.65, "lon": 77.25})
    assert r.status_code == 200
    assert r.headers["cache-control"].startswith("public, max-age=300")
    body: dict[str, Any] = r.json()
    assert body["modelled"]["provenance"] == "modelled"
    assert body["measured"]["provenance"] == "measured"
    assert body["advice"]["category"] == "poor"
    assert body["forecast"]


@pytest.mark.parametrize(("lat", "lon"), [(5.9, 77.0), (38.1, 77.0), (20.0, 67.9), (20.0, 98.1)])
def test_at_outside_india_is_422(
    client: TestClient, service: AirService, lat: float, lon: float
) -> None:
    service.refresh()
    assert client.get("/api/v1/air/at", params={"lat": lat, "lon": lon}).status_code == 422


def test_stations(client: TestClient, service: AirService) -> None:
    assert client.get("/api/v1/air/stations").json()["items"] == []
    service.refresh()
    body = client.get("/api/v1/air/stations").json()
    assert body["configured"] is True
    assert body["items"][0]["station"] == "ITO, Delhi - CPCB"


def test_lifespan_starts_and_stops_refresher(
    service: AirService, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AIR_REFRESH", "1")
    monkeypatch.setattr(air, "get_air_service", lambda: service)
    app = FastAPI()
    app.include_router(air.router, prefix="/api/v1")
    with TestClient(app):
        assert service._thread is not None
    assert service._thread is None


def test_router_is_registered_in_main_app() -> None:
    from maunam.main import app

    paths = {getattr(r, "path", "") for r in app.routes}
    assert {"/api/v1/air/grid", "/api/v1/air/at", "/api/v1/air/stations"} <= paths
