"""Stub geocoder and router: deterministic, offline, and refused in production."""

from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from decibreath.config import Settings, get_settings
from decibreath.services import geocode, routing
from decibreath.services.cases import haversine_m

T_NAGAR = (80.2337, 13.0418)  # lon, lat
ADYAR = (80.2565, 13.0012)


def test_conftest_runs_external_services_as_stubs() -> None:
    s = get_settings()
    assert (s.geocoder, s.router) == ("stub", "stub")


@pytest.mark.parametrize(("geocoder", "router"), [("stub", "osrm"), ("nominatim", "stub")])
def test_stubs_refused_in_production(geocoder: str, router: str) -> None:
    with pytest.raises(ValidationError, match="refused in production"):
        Settings(env="prod", geocoder=geocoder, router=router)


def test_real_services_allowed_in_production() -> None:
    s = Settings(env="prod", geocoder="nominatim", router="osrm")
    assert s.is_prod


def test_stub_geocoder_is_deterministic() -> None:
    first = geocode.search("anything at all", viewbox=(80.10, 12.85, 80.33, 13.20))
    assert first == geocode.search("something else", viewbox=(80.10, 12.85, 80.33, 13.20))
    assert first[0].label.startswith("T. Nagar, Chennai")
    assert (first[0].lat, first[0].lon) == (13.0418, 80.2337)
    assert len(first) >= 2
    assert geocode.search("   ") == []
    assert len(geocode.search("x", limit=1)) == 1
    # Another city's viewbox still answers, inside that city.
    blr = geocode.search("MG Road", viewbox=(77.45, 12.83, 77.78, 13.14))
    assert len(blr) == 1 and 12.83 <= blr[0].lat <= 13.14 and 77.45 <= blr[0].lon <= 77.78
    assert geocode.reverse_label(13.05, 80.24) == "Stub Road, Chennai"


def test_geocode_endpoint_uses_stub() -> None:
    from decibreath.main import app

    c = TestClient(app, base_url="http://testserver")
    r = c.get("/api/v1/geocode", params={"q": "T. Nagar"})
    assert r.status_code == 200
    assert r.json()[0] == {"lat": 13.0418, "lon": 80.2337, "label": "T. Nagar, Chennai, Tamil Nadu"}


def test_stub_router_has_osrm_shape() -> None:
    routes = routing._osrm([T_NAGAR, ADYAR], alternatives=True)
    assert len(routes) == 2
    straight = haversine_m(*T_NAGAR, *ADYAR)
    for r in routes:
        coords = r["geometry"]["coordinates"]
        assert r["geometry"]["type"] == "LineString"
        assert coords[0] == list(T_NAGAR) and coords[-1] == list(ADYAR)
        assert r["distance"] >= straight - 1 and r["duration"] > 0
    assert routes[1]["distance"] > routes[0]["distance"]
    assert len(routing._osrm([T_NAGAR, (80.25, 13.02), ADYAR], alternatives=False)) == 1


def _flat_raster(level_db: float) -> Any:
    nx, ny = 41, 61
    return {
        "bbox": [80.22, 12.99, 80.26, 13.05],
        "nx": nx,
        "ny": ny,
        "step_deg": 0.001,
        "values": [round(level_db * 10)] * (nx * ny),
        "std": [20] * (nx * ny),
        "mask_std_db": 6.0,
        "prior_mean_db": 60.0,
        "kernel": "test",
        "n_train": 0,
    }


def test_quiet_routes_with_stub_router() -> None:
    out = routing.quiet_routes(T_NAGAR, ADYAR, _flat_raster(62.0), "day")
    assert out["band"] == "day" and out["routes"]
    tags = [t for r in out["routes"] for t in r["tags"]]
    assert "fastest" in tags and "quietest" in tags
    for r in out["routes"]:
        assert r["exposure_leq_db"] == pytest.approx(62.0, abs=0.2)
        assert r["coverage"] > 0.9


def test_quiet_route_endpoint(client: Any, seeded_city: str) -> None:
    r = client.get(
        "/api/v1/routes/quiet",
        params={"origin": "80.2400,13.0500", "destination": "80.2600,13.0560", "when": "day"},
    )
    assert r.status_code == 200, r.text
    routes = r.json()["routes"]
    assert routes and routes[0]["geometry"]["coordinates"][0] == [80.24, 13.05]


def test_geocode_route_is_india_wide_and_reverse_never_fails(
    client: object, monkeypatch: pytest.MonkeyPatch
) -> None:
    from typing import Any

    c: Any = client
    r = c.get("/api/v1/geocode?q=Pune%20station")  # no city: all of India
    assert r.status_code == 200
    assert r.json()[0]["label"]
    assert c.get("/api/v1/geocode?q=Adyar&city=chennai").status_code == 200
    assert c.get("/api/v1/geocode?q=Adyar&city=atlantis").status_code == 404
    assert c.get("/api/v1/geocode?q=Pune&lang=hi").status_code == 200
    assert c.get("/api/v1/geocode?q=%20%20a%20%20").status_code == 422  # blanks do not count
    assert c.get("/api/v1/geocode?q=ab").status_code == 422
    rv = c.get("/api/v1/geocode/reverse?lat=18.52&lon=73.85&lang=ta")
    assert rv.status_code == 200
    assert rv.json()["label"] == geocode.STUB_REVERSE_LABEL

    def boom(*_: object) -> None:
        raise RuntimeError("nominatim down")

    monkeypatch.setattr(geocode, "reverse_label", boom)
    monkeypatch.setattr(geocode, "search", boom)
    down = c.get("/api/v1/geocode?q=Pune%20station")
    assert down.status_code == 502
    assert "unavailable" in down.json()["detail"]
    rv = c.get("/api/v1/geocode/reverse?lat=18.52&lon=73.85")
    assert rv.status_code == 200
    assert rv.json()["label"] == "18.5200°N, 73.8500°E"
    assert c.get("/api/v1/geocode/reverse?lat=200&lon=1").status_code == 422
