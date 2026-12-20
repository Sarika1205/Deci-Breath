from datetime import UTC, datetime
from typing import Any

import pytest
from conftest import csrf

NOW = datetime.now(UTC).isoformat()
READING = {
    "lat": 13.05,
    "lon": 80.24,
    "laeq_db": 68.2,
    "lmax_db": 80.0,
    "duration_s": 30,
    "recorded_at": NOW,
    "gps_accuracy_m": 10,
}
COMPLAINT = {
    "category": "construction",
    "lat": "13.05",
    "lon": "80.24",
    "occurred_at": NOW,
    "description": "Piling at night",
}


def _status(client: Any, method: str, url: str, **kw: Any) -> int:
    return client.request(method, url, headers=csrf(client), **kw).status_code


@pytest.mark.parametrize(
    ("role", "complaint", "reading", "dashboard", "admin"),
    [
        (None, 401, 401, 401, 401),
        ("citizen", 201, 403, 403, 403),
        ("contributor", 201, 201, 403, 403),
        ("official", 201, 201, 200, 403),
        ("admin", 201, 201, 200, 200),
    ],
)
def test_role_matrix(
    client: Any,
    login: Any,
    seeded_city: str,
    role: str | None,
    complaint: int,
    reading: int,
    dashboard: int,
    admin: int,
) -> None:
    c = login(role) if role else client
    assert _status(c, "POST", "/api/v1/complaints", data=COMPLAINT) == complaint
    assert _status(c, "POST", "/api/v1/contributions", json=READING) == reading
    assert _status(c, "GET", "/api/v1/dashboard/chennai/cases") == dashboard
    assert _status(c, "GET", "/api/v1/admin/users") == admin


def test_unverified_cannot_complain(login: Any) -> None:
    c = login("citizen", verified=False)
    assert _status(c, "POST", "/api/v1/complaints", data=COMPLAINT) == 403


def test_complaints_cluster_into_cases_and_dedupe(login: Any, seeded_city: str) -> None:
    c = login("citizen")
    first = c.post("/api/v1/complaints", data=COMPLAINT, headers=csrf(c)).json()
    again = c.post("/api/v1/complaints", data=COMPLAINT, headers=csrf(c)).json()
    assert first["case_ref"] == again["case_ref"] and again["duplicate"]
    far = c.post("/api/v1/complaints", data={**COMPLAINT, "lat": "13.10"}, headers=csrf(c)).json()
    assert far["case_ref"] != first["case_ref"]


def test_complaint_outside_modelled_cities_is_explained(login: Any, seeded_city: str) -> None:
    c = login("citizen")
    lucknow = c.post(
        "/api/v1/complaints", data={**COMPLAINT, "lat": "26.85", "lon": "80.95"}, headers=csrf(c)
    )
    assert lucknow.status_code == 422
    assert "State Pollution Control Board" in lucknow.json()["detail"]


def test_password_account_reports_has_password(login: Any) -> None:
    c = login("citizen")
    assert c.get("/api/v1/auth/me").json()["has_password"] is True


def test_contribution_location_is_fuzzed(login: Any, seeded_city: str) -> None:
    c = login("contributor")
    r = c.post(
        "/api/v1/contributions",
        json={**READING, "lat": 13.050123, "lon": 80.240456},
        headers=csrf(c),
    ).json()
    assert (r["stored_lat"], r["stored_lon"]) != (13.050123, 80.240456)
    assert r["confidence"] <= 0.6 and r["provenance"] == "crowd"


def test_contribution_outside_modelled_cities_is_stored_without_a_city(
    login: Any, seeded_city: str
) -> None:
    from sqlalchemy import text

    from decibreath.db import new_session

    c = login("contributor")
    r = c.post(
        "/api/v1/contributions",
        json={**READING, "lat": 26.850123, "lon": 80.950456},  # Lucknow, not modelled
        headers=csrf(c),
    )
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["city"] is None and body["location_source"] == "gps"
    assert (body["stored_lat"], body["stored_lon"]) != (26.850123, 80.950456)
    with new_session() as db:
        row = db.execute(
            text("SELECT city_id, location_source FROM measurement WHERE id = :i"),
            {"i": body["id"]},
        ).one()
    assert (row.city_id, row.location_source) == (None, "gps")
    mine = c.get("/api/v1/contributions/mine").json()
    assert mine[0]["id"] == body["id"] and mine[0]["city_id"] is None
    # City-scoped views do not see it (and do not break on a NULL city).
    o = login("official", email="o2@example.org")
    assert o.get("/api/v1/dashboard/chennai/trends").status_code == 200


def test_typed_address_contribution_is_coarse_and_marked(login: Any, seeded_city: str) -> None:
    from sqlalchemy import text

    from decibreath.db import new_session

    c = login("contributor")
    typed = {k: v for k, v in READING.items() if k != "gps_accuracy_m"}
    r = c.post("/api/v1/contributions", json={**typed, "location_source": "typed"}, headers=csrf(c))
    assert r.status_code == 201, r.text
    gps = c.post("/api/v1/contributions", json=READING, headers=csrf(c)).json()
    assert r.json()["location_source"] == "typed"
    assert r.json()["confidence"] < gps["confidence"]
    from decibreath.ml.pipeline import load_points

    with new_session() as db:
        acc = db.scalar(
            text("SELECT accuracy_m FROM measurement WHERE id = :i"), {"i": r.json()["id"]}
        )
        pts = load_points(db, seeded_city)
    assert acc == 250.0
    # Only the GPS reading is used to train the model; the typed one has no device fix.
    assert pts["track"].str.startswith("c:").sum() == 1


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"lat": 51.5, "lon": -0.12}, 422),  # London: outside India
        ({"gps_accuracy_m": 450}, 422),  # GPS too coarse: the app offers "type the address"
        ({"gps_accuracy_m": None}, 422),  # a device fix must say how accurate it is
    ],
)
def test_contribution_rejections(
    login: Any, seeded_city: str, change: dict[str, Any], status: int
) -> None:
    c = login("contributor")
    r = c.post("/api/v1/contributions", json={**READING, **change}, headers=csrf(c))
    assert r.status_code == status, r.text


def test_official_case_workflow_and_evidence(login: Any, seeded_city: str) -> None:
    resident = login("citizen", email="r@example.org")
    resident.post("/api/v1/complaints", data=COMPLAINT, headers=csrf(resident))
    resident.cookies.clear()
    o = login("official")
    case = o.get("/api/v1/dashboard/chennai/cases").json()[0]
    bad = o.patch(
        f"/api/v1/dashboard/cases/{case['id']}", json={"status": "resolved"}, headers=csrf(o)
    )
    assert bad.status_code == 409
    ok = o.patch(
        f"/api/v1/dashboard/cases/{case['id']}",
        json={"status": "triaged", "note": "Site visit"},
        headers=csrf(o),
    )
    assert ok.json()["previous"] == "new"
    # triaged -> new is allowed, so the dashboard may offer an undo.
    assert ok.json()["can_undo"] is True and "new" in ok.json()["allowed_next"]
    hs = o.get("/api/v1/dashboard/chennai/hotspots").json()
    assert hs
    pdf = o.get(f"/api/v1/dashboard/hotspots/{hs[0]['id']}/evidence.pdf")
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    assert "laeq_night_db" in o.get(f"/api/v1/dashboard/hotspots/{hs[0]['id']}/evidence.csv").text


def test_public_api_requires_key(login: Any, seeded_city: str) -> None:
    c = login("citizen")
    assert c.get("/api/public/v1/cities").status_code == 401
    key = c.post("/api/v1/me/api-keys", json={"name": "research"}, headers=csrf(c)).json()["key"]
    c.cookies.clear()
    r = c.get("/api/public/v1/cities/chennai/hotspots", headers={"x-api-key": key})
    assert r.status_code == 200 and r.headers["x-ratelimit-limit"] == "60"
    assert c.get("/api/public/v1/cities", headers={"x-api-key": key + "x"}).status_code == 401


def test_map_endpoints(client: Any, seeded_city: str) -> None:
    hs = client.get("/api/v1/cities/chennai/hotspots").json()
    assert hs["features"] and hs["features"][0]["properties"]["provenance"] == "crowd"
    assert hs["features"][0]["properties"]["rank"] == 1
    surf = client.get("/api/v1/cities/chennai/surface/day").json()
    assert surf["nx"] * surf["ny"] == len(surf["values"])
    assert any(v is None for v in surf["values"])  # far from data → masked
    assert client.get("/api/v1/cities/chennai/cells").json()["features"]
    alerts = client.get("/api/v1/cities/chennai/sensitive-alerts").json()
    assert any(
        f["properties"]["name"] == "Test Higher Secondary School" for f in alerts["features"]
    )
    assert client.get("/api/v1/cities/mars/hotspots").status_code == 404
    assert client.get("/api/v1/legal").json()["limits"]["silence"] == {"day": 50, "night": 40}


def test_address_report(client: Any, seeded_city: str) -> None:
    r = client.get("/api/v1/report", params={"lat": 13.0525, "lon": 80.2402}).json()
    assert r["zone"]["class"] == "silence"
    assert r["night"]["limit_db"] == 40
    assert r["day"]["level_db"] is not None and r["day"]["exceeds_by_db"] > 0
    assert r["kind"] == "city" and r["zone"]["basis_code"] == "silence"
    assert {"measured_noise", "air", "unknowns"} <= set(r)
    # Anywhere else in India: an honest India report, never a legal verdict.
    india = client.get("/api/v1/report", params={"lat": 28.6, "lon": 77.2})
    assert india.status_code == 200
    assert india.json()["kind"] == "india" and india.json()["zone"]["class"] == "unknown"
    assert client.get("/api/v1/report", params={"lat": 51.5, "lon": -0.1}).status_code == 422
    share = client.post(
        "/api/v1/reports/share", json={"lat": 13.0525, "lon": 80.2402, "label": "Home"}
    ).json()
    assert client.get(f"/api/v1/reports/share/{share['slug']}").json()["label"] == "Home"
    # Sharing works India-wide, but not outside India.
    delhi = client.post(
        "/api/v1/reports/share", json={"lat": 28.6139, "lon": 77.209, "label": "Delhi"}
    )
    assert delhi.status_code == 201
    assert client.get(f"/api/v1/reports/share/{delhi.json()['slug']}").json()["lat"] == 28.6139
    bad = {"lat": 51.5, "lon": -0.1, "label": "London"}
    assert client.post("/api/v1/reports/share", json=bad).status_code == 422
