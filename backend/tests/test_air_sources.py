"""/sources air entries and /legal air tables (no database, no network)."""

from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_air_service import PTS, Clock, FakeCpcb, FakeGrid, grid_data

from decibreath.air import catalogue, naqi, standards
from decibreath.air.service import AirService, get_air_service
from decibreath.air.settings import AirSettings
from decibreath.api.routes import world
from decibreath.db import get_db


def svc(cpcb: FakeCpcb | None = None, clock: Clock | None = None) -> AirService:
    return AirService(
        AirSettings(), FakeGrid(grid_data(len(PTS))), cpcb, PTS, clock=clock or Clock()
    )


def by_id(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["id"]: r for r in rows}


def test_model_entry_follows_the_service_state() -> None:
    clock = Clock()
    s = svc(clock=clock)
    e = catalogue.model_entry(s)
    assert e["status"] == "warming-up" and e["retrieved_at"] is None and e["record_count"] is None
    assert e["provenance"] == "modelled" and e["licence"] == "CC BY 4.0"
    s.refresh()
    e = catalogue.model_entry(s)
    assert e["status"] == "live"
    assert e["retrieved_at"] == clock.t.isoformat()
    assert e["record_count"] == len(PTS) == e["live"]["points_with_data"]
    assert e["live"]["latest_hour"] is not None
    assert "2 city centres" in e["coverage"] and "1 grid points" in e["coverage"]
    assert "not a measurement" in e["notes"]
    clock.t += timedelta(hours=10)  # older than stale_hours (9)
    assert catalogue.model_entry(s)["status"] == "stale"


def test_model_entry_degraded() -> None:
    s = svc()
    s.refresh()
    s.errors = ["open-meteo: one batch failed"]
    e = catalogue.model_entry(s)
    assert e["status"] == "degraded" and e["live"]["errors"] == 1


def test_cpcb_entry_says_not_configured_honestly() -> None:
    e = catalogue.cpcb_entry(svc())
    assert e["status"] == "not-configured"
    assert e["record_count"] is None and e["retrieved_at"] is None
    assert "not enabled" in e["notes"]
    assert e["attribution"] is None


def test_cpcb_entry_when_configured() -> None:
    s = svc(FakeCpcb())
    assert catalogue.cpcb_entry(s)["status"] == "warming-up"
    s.refresh()
    e = catalogue.cpcb_entry(s)
    assert e["status"] == "live" and e["record_count"] == 1 and e["retrieved_at"]
    bad = svc(FakeCpcb(fail=True))
    bad.refresh()
    assert catalogue.cpcb_entry(bad)["status"] == "error"


def test_static_entries_have_licence_and_link() -> None:
    rows = by_id(catalogue.static_entries())
    assert {
        "naqi-2014",
        "naaqs-2009",
        "noise-rules-2000",
        "nominatim",
        "photon",
        "open-meteo-geocoding",
    } <= rows.keys()
    for r in rows.values():
        assert r["url"].startswith("https://") and r["licence"] and r["kind"]


def test_naaqs_values() -> None:
    lim = {r["pollutant"]: r for r in standards.naaqs()["limits"]}
    assert (lim["pm25"]["annual"], lim["pm25"]["day24"]) == (40, 60)
    assert (lim["pm10"]["annual"], lim["pm10"]["day24"]) == (60, 100)
    assert (lim["o3"]["hour8"], lim["o3"]["hour1"]) == (100, 180)
    assert (lim["co"]["hour8"], lim["co"]["unit"]) == (2, "mg/m³")
    assert lim["so2"]["annual_sensitive_area"] == 20
    assert {k for k, r in lim.items() if r["modelled_here"]} == set(standards.MODELLED)


def test_naqi_table_matches_the_cpcb_table() -> None:
    t = standards.naqi_table()
    assert [c["key"] for c in t["categories"]] == [c.key for c in naqi.CATEGORIES]
    bp = t["breakpoints"]
    assert bp["pm25"]["ranges"] == ["0–30", "31–60", "61–90", "91–120", "121–250", "250+"]
    assert bp["pm10"]["ranges"] == ["0–50", "51–100", "101–250", "251–350", "351–430", "430+"]
    assert bp["co"]["ranges"] == ["0–1", "1.1–2", "2.1–10", "10.1–17", "17.1–34", "34+"]
    assert bp["o3"]["averaging_hours"] == 8


class _Scalars:
    def all(self) -> list[Any]:
        return []


class _FakeDb:
    def scalars(self, *_: Any) -> _Scalars:
        return _Scalars()


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    s = svc()
    s.refresh()
    app = FastAPI()
    app.include_router(world.router, prefix="/api/v1")
    app.dependency_overrides[get_air_service] = lambda: s
    app.dependency_overrides[get_db] = lambda: _FakeDb()
    with TestClient(app) as c:
        yield c


def test_sources_route_lists_air(client: TestClient) -> None:
    r = client.get("/api/v1/sources")
    assert r.status_code == 200
    assert r.headers["cache-control"] == "public, max-age=300, stale-while-revalidate=600"
    rows = r.json()
    ids = [x["id"] for x in rows]
    assert ids[0] == "cams-openmeteo-air"  # live entries first
    assert {"cpcb-aqi-realtime", "naqi-2014", "naaqs-2009"} <= set(ids)
    for x in rows:  # the original contract's keys are always present
        assert {"id", "name", "publisher", "url", "licence", "provenance", "status"} <= x.keys()


def test_legal_route_adds_air(client: TestClient) -> None:
    body = client.get("/api/v1/legal").json()
    assert body["limits"]["silence"] == {"day": 50, "night": 40}  # unchanged
    assert body["air"]["naaqs"]["limits"][0]["pollutant"] == "pm25"
    assert len(body["air"]["naqi"]["categories"]) == 6
