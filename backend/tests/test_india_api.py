"""Read-only India places API against a tiny synthetic data directory."""

import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_india_fixture import build_fixture

from maunam.api.routes import places as places_route


@pytest.fixture(scope="module")
def data_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_fixture(tmp_path_factory.mktemp("india"))


@pytest.fixture
def client(data_dir: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("MAUNAM_INDIA_DATA", str(data_dir))
    app = FastAPI()
    app.include_router(places_route.router, prefix="/api/v1")
    return TestClient(app)


def test_list_places_sorted_by_tracks_with_cache_headers(client: TestClient) -> None:
    r = client.get("/api/v1/places")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 3
    assert [p["id"] for p in body["items"]] == ["alpha-testland", "metro", "alpha-otherland"]
    assert r.headers["cache-control"] == "public, max-age=3600, stale-while-revalidate=86400"
    etag = r.headers["etag"]
    assert etag.startswith('W/"')
    again = client.get("/api/v1/places", headers={"If-None-Match": etag})
    assert again.status_code == 304
    assert again.headers["etag"] == etag
    assert client.get("/api/v1/places", headers={"If-None-Match": '"other"'}).status_code == 200


def test_filters_and_paging(client: TestClient) -> None:
    def ids(**params: object) -> list[str]:
        r = client.get("/api/v1/places", params=params)
        assert r.status_code == 200, r.text
        return [p["id"] for p in r.json()["items"]]

    assert ids(tier="sparse") == ["alpha-otherland"]
    assert ids(tier="modelled") == ["alpha-testland"]
    assert ids(state="test state") == ["alpha-testland", "metro"]
    assert ids(state="Otherland") == ["alpha-otherland"]
    assert ids(limit=1, offset=1) == ["metro"]
    r = client.get("/api/v1/places", params={"limit": 1})
    assert r.json()["total"] == 3
    assert client.get("/api/v1/places", params={"tier": "great"}).status_code == 422
    assert client.get("/api/v1/places", params={"limit": 0}).status_code == 422


def test_search_ignores_case_and_diacritics(client: TestClient) -> None:
    def ids(q: str) -> list[str]:
        return [p["id"] for p in client.get("/api/v1/places", params={"q": q}).json()["items"]]

    assert ids("ALPHA TOWN") == ["alpha-testland"]  # name is "Álpha Town"
    assert ids("álpha") == ["alpha-testland", "alpha-otherland"]  # alias "Alpha" on both
    assert ids("old metro") == ["metro"]  # alias
    assert ids("metropolis") == ["metro"]
    assert ids("மெட்ரோ") == ["metro"]  # local name
    assert ids("test state") == ["alpha-testland", "metro"]  # state
    assert ids("bengaluru") == ["alpha-testland"]
    assert ids("zzz") == []
    # name/alias prefix matches rank before state-only matches
    assert ids("other") == ["alpha-otherland"]


def test_get_place_and_404(client: TestClient) -> None:
    r = client.get("/api/v1/places/metro")
    assert r.status_code == 200
    p = r.json()
    assert p["name"] == "Metropolis" and p["kind"] == "metro" and p["tier"] == "measured"
    assert set(p) >= {"bbox", "centroid", "stats", "cells_by_band", "state", "name_local"}
    r = client.get("/api/v1/places/nope")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    assert "nope" in r.json()["detail"]
    assert client.get("/api/v1/places/nope/cells").status_code == 404
    assert client.get("/api/v1/places/..%2F..%2Fetc/cells").status_code == 404


def test_cells(client: TestClient, data_dir: Path) -> None:
    r = client.get("/api/v1/places/alpha-testland/cells")
    assert r.status_code == 200
    body = r.json()
    raw = json.loads((data_dir / "cells" / "alpha-testland.json").read_text("utf-8"))
    assert body["rows"] == raw["rows"]
    assert body["columns"] == [
        "lon",
        "lat",
        "laeq_day",
        "laeq_night",
        "n_tracks_day",
        "n_tracks_night",
    ]
    assert body["provenance"] == "crowd" and body["basis"] == "measured"
    assert body["zone"] == "unknown"
    assert "legal limit not assessed" in body["note"]
    assert "ODbL" in body["attribution"]
    assert body["snapshot"]["last_modified"] == "Mon, 14 Jul 2025 11:26:20 GMT"
    assert body["snapshot"]["licence"] == "ODbL-1.0"
    etag = r.headers["etag"]
    assert etag != client.get("/api/v1/places/metro/cells").headers["etag"]
    assert (
        client.get(
            "/api/v1/places/alpha-testland/cells", headers={"If-None-Match": f'"x", {etag}'}
        ).status_code
        == 304
    )


def test_at_point_with_cells(client: TestClient, data_dir: Path) -> None:
    rows = json.loads((data_dir / "cells" / "alpha-testland.json").read_text("utf-8"))["rows"]
    lon, lat = rows[0][0], rows[0][1]
    r = client.get("/api/v1/places/at", params={"lat": lat, "lon": lon})
    assert r.status_code == 200
    body = r.json()
    assert body["place"]["id"] == "alpha-testland"
    assert body["tier"] == "modelled"
    cells = body["nearest_cells"]
    assert 1 <= len(cells) <= 5
    assert cells[0]["distance_m"] < 1
    assert [c["distance_m"] for c in cells] == sorted(c["distance_m"] for c in cells)
    assert all(c["distance_m"] <= 300 for c in cells)
    assert cells[0]["provenance"] == "crowd" and cells[0]["basis"] == "measured"
    assert body["zone"] == "unknown"
    assert "Zone unknown, legal limit not assessed." in body["note"]
    assert "not calibrated" in body["note"]


def test_at_point_sparse_place(client: TestClient) -> None:
    r = client.get("/api/v1/places/at", params={"lat": 22.57, "lon": 88.3501})
    body = r.json()
    assert body["place"]["id"] == "alpha-otherland"
    assert body["tier"] == "sparse"
    assert len(body["nearest_cells"]) == 1
    assert "Thin data, help measure." in body["note"]


def test_at_point_without_data_is_honest(client: TestClient) -> None:
    r = client.get("/api/v1/places/at", params={"lat": 28.6, "lon": 77.2})
    assert r.status_code == 200
    body = r.json()
    assert body["place"] is None
    assert body["nearest_cells"] == []
    assert body["tier"] is None
    assert body["note"] == "No phone measurements within 300 m. Help measure here."
    # inside a place's box but far from its cells
    p = client.get("/api/v1/places/alpha-testland").json()
    w, s, e, n = p["bbox"]
    r = client.get("/api/v1/places/at", params={"lat": s + 0.0005, "lon": e - 0.0005})
    body = r.json()
    assert body["place"]["id"] == "alpha-testland"
    assert body["nearest_cells"] == []
    assert body["note"].startswith("No phone measurements within 300 m.")


def test_at_point_sparse_place_without_nearby_cells(client: TestClient) -> None:
    p = client.get("/api/v1/places/alpha-otherland").json()
    w, s, e, n = p["bbox"]
    body = client.get("/api/v1/places/at", params={"lat": n - 0.0005, "lon": w + 0.0005}).json()
    assert body["place"]["id"] == "alpha-otherland"
    assert "thin data overall" in body["note"]


@pytest.mark.parametrize(
    ("lat", "lon"),
    [(95, 80), (-95, 80), (13, 190), (51.5, -0.1), (5.0, 80.0), (13.0, 99.0), (40.0, 75.0)],
)
def test_at_point_rejects_out_of_range(client: TestClient, lat: float, lon: float) -> None:
    r = client.get("/api/v1/places/at", params={"lat": lat, "lon": lon})
    assert r.status_code == 422


def test_at_point_requires_coordinates(client: TestClient) -> None:
    assert client.get("/api/v1/places/at").status_code == 422
    assert client.get("/api/v1/places/at", params={"lat": "x", "lon": 1}).status_code == 422


def test_missing_data_dir_is_503(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MAUNAM_INDIA_DATA", str(tmp_path / "absent"))
    app = FastAPI()
    app.include_router(places_route.router, prefix="/api/v1")
    assert TestClient(app).get("/api/v1/places").status_code == 503


def test_default_data_dir_is_repo_data_india(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAUNAM_INDIA_DATA", raising=False)
    repo = Path(__file__).resolve().parents[2]
    assert places_route.data_dir() == repo / "data" / "india"


def test_committed_data_serves(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("MAUNAM_INDIA_DATA", raising=False)
    app = FastAPI()
    app.include_router(places_route.router, prefix="/api/v1")
    c = TestClient(app)
    r = c.get("/api/v1/places", params={"q": "bangalore"})
    assert r.status_code == 200
    assert r.json()["items"][0]["id"] == "bengaluru"
    assert c.get("/api/v1/places/bengaluru/cells").json()["rows"]
    assert c.get("/api/v1/places", params={"q": "madras"}).json()["items"][0]["id"] == "chennai"


def test_registered_in_main_app() -> None:
    pytest.importorskip("sklearn", exc_type=ImportError)
    from maunam.main import app

    paths = {getattr(r, "path", "") for r in app.routes}
    assert {"/api/v1/places", "/api/v1/places/at", "/api/v1/places/{place_id}"} <= paths
