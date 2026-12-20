"""The India-wide address report: pure parts, and the route with no database or network.

The modelled-city report itself needs PostGIS and is covered in test_permissions_api.py.
"""

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from test_air_service import PTS, Clock, FakeCpcb, FakeGrid, grid_data
from test_india_fixture import build_fixture

from decibreath.air.service import AirService, get_air_service
from decibreath.air.settings import AirSettings
from decibreath.api.routes import reports
from decibreath.db import get_db
from decibreath.services import geocode, report

CELL = {
    "lon": 88.35,
    "lat": 22.57,
    "laeq_day": 61.04,
    "laeq_night": None,
    "n_tracks_day": 2,
    "n_tracks_night": 0,
    "distance_m": 12.34,
}
PLACE = {
    "id": "kol",
    "name": "Kolkata",
    "name_local": "কলকাতা",
    "state": "West Bengal",
    "tier": "sparse",
    "stats": {"tracks": 3, "publishable_cells": 4, "date_range": ["2020-01-01", "2021-01-01"]},
}


# ----------------------------------------------------------------------------- pure parts


def test_measured_noise_summarises_cells_without_a_verdict() -> None:
    far = {**CELL, "distance_m": 250.0, "laeq_day": 70.0, "laeq_night": 58.0}
    n = report.measured_noise(PLACE, [CELL, far], attribution="NoiseCapture")
    assert n["status"] == "ok" and n["provenance"] == "crowd" and n["basis"] == "measured"
    assert n["nearest_m"] == 12
    assert n["day"] == {"min": 61.0, "max": 70.0}
    assert n["night"] == {"min": 58.0, "max": 58.0}
    assert n["cells"][0]["recordings"] == 2 and n["cells"][0]["laeq_night"] is None
    assert n["place"] == {
        "id": "kol",
        "name": "Kolkata",
        "name_local": "কলকাতা",
        "state": "West Bengal",
        "tier": "sparse",
        "tracks": 3,
        "cells": 4,
        "date_range": ["2020-01-01", "2021-01-01"],
        "distance_m": None,
    }
    flat = repr(n)
    assert "limit" not in flat and "exceeds" not in flat


def test_measured_noise_empty_and_unavailable() -> None:
    n = report.measured_noise(None, [])
    assert n["cells"] == [] and n["nearest_m"] is None and n["day"] is None and n["place"] is None
    assert report.measured_noise(None, [], status="unavailable")["status"] == "unavailable"


def test_forecast_summary() -> None:
    hours = [
        {"hour": f"h{i}", "naqi": v, "category": "x"}
        for i, v in enumerate([90, None, 40, 40, 300, 60])
    ]
    s = report.forecast_summary(hours)
    assert s is not None
    assert s["hours"] == 6 and s["from"] == "h0" and s["to"] == "h5"
    assert s["lowest"]["hour"] == "h2"  # ties: earliest
    assert s["highest"]["hour"] == "h4"
    assert [b["hour"] for b in s["best"]] == ["h2", "h3", "h5"]  # time order
    assert report.forecast_summary([]) is None
    assert report.forecast_summary([{"hour": "h0", "naqi": None}]) is None


def test_air_section_states() -> None:
    assert report.air_section(None, status="warming_up") == {"status": "warming_up"}
    assert report.air_section(None) == {"status": "unavailable"}
    payload = {
        "modelled": {"naqi": 120, "category": "moderate", "prominent": "pm25", "distance_km": 3.2},
        "forecast": [{"hour": "h0", "naqi": 110, "category": "moderate"}],
        "measured": None,
        "attribution": ["CAMS"],
        "generated_at": "2026-12-20T08:00:00+00:00",
        "status": "ok",
        "stale": False,
    }
    a = report.air_section(payload)
    assert a["status"] == "ok"
    assert a["modelled"]["provenance"] == "modelled" and a["modelled"]["naqi"] == 120
    assert a["forecast_summary"]["lowest"]["naqi"] == 110
    assert a["measured"] is None


def test_unknowns() -> None:
    noise = report.measured_noise(PLACE, [CELL])
    ok_air = report.air_section({"modelled": None, "forecast": [], "measured": None})
    u = report.unknowns(kind="india", noise=noise, air=ok_air)
    assert u[:2] == ["zone_unknown", "no_noise_model"]
    assert "thin_coverage" in u and "no_air_station" in u and "air_modelled" in u
    u = report.unknowns(
        kind="city", noise=report.measured_noise(None, []), air={"status": "warming_up"}
    )
    assert "zone_unknown" not in u
    assert "no_measured_cells" in u and "air_unavailable" in u


def test_india_report_never_gives_a_legal_verdict() -> None:
    r = report.india(
        88.35, 22.57, noise=report.measured_noise(PLACE, [CELL]), air={"status": "warming_up"}
    )
    assert r["kind"] == "india" and r["city"] is None
    assert r["zone"]["class"] == "unknown" and r["zone"]["known"] is False
    assert {z["zone"] for z in r["zone"]["limits_reference"]} == {
        "industrial",
        "commercial",
        "residential",
        "silence",
    }
    assert "day" not in r and "night" not in r  # no modelled level, no verdict
    assert "exceeds" not in repr(r)


def test_city_extras_flag_assumed_zone_and_masked_model() -> None:
    city = {
        "kind": "city",
        "zone": {"class": "residential", "known": False, "limits": {"day": 55, "night": 45}},
        "day": {"level_db": None},
        "night": {"level_db": None},
    }
    r = report.with_extras(
        city, noise=report.measured_noise(None, []), air={"status": "unavailable"}
    )
    assert r["unknowns"][:2] == ["model_masked", "zone_assumed"]
    assert r["zone"]["limits_reference"] and r["measured_noise"]["cells"] == []


# ----------------------------------------------------------------------------- the route


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_fixture(tmp_path_factory.mktemp("india"))


@pytest.fixture
def air() -> AirService:
    return AirService(
        AirSettings(cache_db=False),
        FakeGrid(grid_data(len(PTS))),
        FakeCpcb(),
        PTS,
        clock=Clock(),
    )


@pytest.fixture
def client(
    data_dir: Path, air: AirService, monkeypatch: pytest.MonkeyPatch
) -> Iterator[TestClient]:
    monkeypatch.setenv("DECIBREATH_INDIA_DATA", str(data_dir))
    app = FastAPI()
    app.include_router(reports.router, prefix="/api/v1")

    def no_db() -> Iterator[None]:
        yield None

    app.dependency_overrides[get_db] = no_db
    app.dependency_overrides[get_air_service] = lambda: air
    with TestClient(app) as c:
        yield c


def test_report_outside_cities_is_an_india_report(client: TestClient, air: AirService) -> None:
    air.refresh()
    r = client.get("/api/v1/report", params={"lat": 22.57, "lon": 88.3501})
    assert r.status_code == 200, r.text
    assert r.headers["cache-control"] == "public, max-age=300"
    body = r.json()
    assert body["kind"] == "india" and body["city"] is None
    noise = body["measured_noise"]
    assert noise["place"]["id"] == "alpha-otherland" and noise["place"]["tier"] == "sparse"
    assert len(noise["cells"]) == 1 and noise["cells"][0]["distance_m"] <= 300
    assert body["air"]["status"] == "ok"
    assert body["air"]["modelled"]["provenance"] == "modelled"
    assert body["air"]["forecast_summary"]["best"]
    assert "zone_unknown" in body["unknowns"] and "thin_coverage" in body["unknowns"]


def test_report_where_nothing_is_measured_still_answers(client: TestClient) -> None:
    # Air not fetched yet: the report still answers, says so, and is not cached.
    r = client.get("/api/v1/report", params={"lat": 26.2, "lon": 92.9})
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    body = r.json()
    assert body["measured_noise"]["cells"] == [] and body["measured_noise"]["place"] is None
    assert body["air"] == {"status": "warming_up"}
    assert {"no_measured_cells", "air_unavailable"} <= set(body["unknowns"])


def test_report_in_a_city_without_a_model_falls_back(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def not_ready(*_: Any) -> dict[str, Any]:
        raise HTTPException(503, "The model for this city is still being built.")

    monkeypatch.setattr(report, "build", not_ready)
    body = client.get("/api/v1/report", params={"lat": 12.97, "lon": 77.6}).json()
    assert body["kind"] == "india" and body["city"] == "bengaluru"
    assert body["city_note"] == "model_not_ready"
    assert body["measured_noise"]["cells"]  # the fixture has cells here


@pytest.mark.parametrize(("lat", "lon"), [(51.5, -0.1), (5.0, 80.0), (40.0, 75.0), (20.0, 99.0)])
def test_report_outside_india_is_a_plain_422(client: TestClient, lat: float, lon: float) -> None:
    r = client.get("/api/v1/report", params={"lat": lat, "lon": lon})
    assert r.status_code == 422
    assert r.json()["detail"] == reports.OUTSIDE_INDIA


def test_geocode_falls_back_to_registry_when_upstream_fails(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_: Any, **__: Any) -> list[geocode.Place]:
        raise RuntimeError("upstream down")

    monkeypatch.setattr(geocode, "search", down)
    r = client.get("/api/v1/geocode", params={"q": "metro"})
    assert r.status_code == 200
    hits = r.json()
    assert hits and hits[0]["label"] == "Metropolis, Test State" and hits[0]["approximate"] is True
    assert r.headers["cache-control"] == "no-store"
    # Nothing matches: a plain 502, not an empty success.
    assert client.get("/api/v1/geocode", params={"q": "zzzzz"}).status_code == 502
    # Inside a city search the town list is no help.
    assert (
        client.get("/api/v1/geocode", params={"q": "metro", "city": "chennai"}).status_code == 502
    )


def test_geocode_empty_answer_offers_matching_towns(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(geocode, "search", lambda *_, **__: [])
    r = client.get("/api/v1/geocode", params={"q": "metropolis"})
    assert r.status_code == 200
    hits = r.json()
    assert [h["label"] for h in hits] == ["Metropolis, Test State"]
    assert hits[0]["approximate"] is True
    assert r.headers["cache-control"] == "public, max-age=300"
    # Nobody knows it and no town matches: an empty success, not an error.
    none = client.get("/api/v1/geocode", params={"q": "zzzzz"})
    assert none.status_code == 200 and none.json() == []


def test_registry_fallback_respects_a_city_box(client: TestClient) -> None:
    hit = reports._registry_matches("metro")[0]
    near = (hit.lon - 0.1, hit.lat - 0.1, hit.lon + 0.1, hit.lat + 0.1)
    assert [p.label for p in reports._registry_matches("metro", viewbox=near)] == [hit.label]
    assert reports._registry_matches("metro", viewbox=(80.1, 12.85, 80.33, 13.2)) == []
    assert reports._registry_matches("   ") == []


def test_geocode_route_survives_a_blocked_nominatim_via_photon(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """End to end through the real chain, with both upstreams faked."""

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "nominatim.openstreetmap.org":
            return httpx.Response(403, text="<html>blocked</html>")
        feature = {
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [77.5946, 12.9716]},
            "properties": {
                "name": "MG Road",
                "osm_key": "highway",
                "city": "Bengaluru",
                "countrycode": "IN",
            },
        }
        return httpx.Response(200, json={"type": "FeatureCollection", "features": [feature]})

    monkeypatch.setattr(geocode, "_is_stub", lambda: False)
    monkeypatch.setattr(geocode, "_throttle", lambda *_: None)
    monkeypatch.setattr(
        geocode,
        "client",
        lambda timeout=0.0: httpx.Client(transport=httpx.MockTransport(handler)),
    )
    monkeypatch.setattr(geocode, "cache_get", lambda _k: None)
    monkeypatch.setattr(geocode, "cache_set", lambda *_a, **_k: None)
    geocode.reset_breakers()
    try:
        r = client.get("/api/v1/geocode", params={"q": "MG Road Bengaluru"})
        assert r.status_code == 200
        assert r.json() == [{"lat": 12.9716, "lon": 77.5946, "label": "MG Road, Bengaluru"}]
        rv = client.get("/api/v1/geocode/reverse", params={"lat": 12.9716, "lon": 77.5946})
        assert rv.json()["label"] == "MG Road, Bengaluru"
    finally:
        geocode.reset_breakers()
