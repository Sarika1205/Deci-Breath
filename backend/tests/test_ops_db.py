"""Operations features that need PostGIS: indexes, deep health, bootstrap lock, pagination, ETags."""

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from conftest import csrf
from sqlalchemy import text


def _follow(client: Any, url: str) -> tuple[list[Any], int]:
    """Walk every page via X-Next-Cursor; returns all items and the number of pages."""
    items: list[Any] = []
    pages = 0
    next_url: str | None = url
    while next_url:
        r = client.get(next_url)
        assert r.status_code == 200, r.text
        assert isinstance(r.json(), list)  # body shape unchanged: a plain array
        items += r.json()
        pages += 1
        cursor = r.headers.get("x-next-cursor")
        next_url = f"{url}&cursor={cursor}" if cursor else None
        assert pages < 50
    return items, pages


def test_perf_indexes_exist(clean_db: None) -> None:
    from decibreath.db import get_engine

    with get_engine().connect() as c:
        names = set(c.execute(text("SELECT indexname FROM pg_indexes")).scalars())
    assert {
        "ix_grid_cell_run_pub",
        "ix_hotspot_run_rank",
        "ix_complaint_city_created",
        "ix_measurement_geog",
        "ix_poi_geog",
        "ix_road_geog",
    } <= names


def test_deep_health_without_a_model_is_503(client: Any) -> None:
    r = client.get("/api/health/deep")
    assert r.status_code == 503
    body = r.json()
    assert body["components"]["database"]["status"] == "ok"
    assert body["components"]["pipeline"]["status"] == "missing"
    assert body["components"]["redis"]["status"] == "unconfigured"
    assert r.headers["cache-control"] == "no-store"


def test_deep_health_with_a_model_is_200(client: Any, seeded_city: str) -> None:
    r = client.get("/api/health/deep")
    assert r.status_code == 200, r.text
    pipeline = r.json()["components"]["pipeline"]
    assert pipeline["age_hours"] < 1
    # Only Chennai is built here: the other modelled cities are named, not hidden behind "ok".
    from decibreath.cities import CITIES

    missing = [c for c in CITIES if c != seeded_city]
    assert pipeline["cities_missing"] == missing
    assert pipeline["status"] == ("partial" if missing else "ok")


def test_cities_without_model(seeded_city: str) -> None:
    from decibreath.cities import CITIES
    from decibreath.db import new_session
    from decibreath.ingest.load import cities_without_model

    with new_session() as db:
        assert cities_without_model(db) == [c for c in CITIES if c != seeded_city]


def test_bootstrap_is_single_flight(clean_db: None) -> None:
    from decibreath.db import get_engine
    from decibreath.services import bootstrap

    ran: list[int] = []
    with get_engine().connect() as other:
        other.execute(text("SELECT pg_advisory_lock(:k)"), {"k": bootstrap.LOCK_KEY})
        other.commit()
        assert bootstrap.run(job=lambda: ran.append(1)) == "locked"
        other.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": bootstrap.LOCK_KEY})
        other.commit()
    assert ran == []
    assert bootstrap.run(job=lambda: ran.append(1)) == "done"
    assert ran == [1]

    # The lock is released afterwards, also when the job fails.
    def boom() -> None:
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        bootstrap.run(job=boom)
    assert bootstrap.run(job=lambda: ran.append(2)) == "done"


def test_admin_users_keyset_pages(login: Any, make_user: Any) -> None:
    c = login("admin")
    for i in range(6):
        make_user(email=f"user{i}@example.org")
    everyone = c.get("/api/v1/admin/users").json()
    assert len(everyone) == 7
    paged, pages = _follow(c, "/api/v1/admin/users?limit=3")
    assert pages == 3
    assert [u["id"] for u in paged] == [u["id"] for u in everyone]
    assert c.get("/api/v1/admin/users?limit=3&cursor=not-a-cursor").status_code == 400
    assert c.get("/api/v1/admin/users?limit=101").status_code == 422


def test_admin_audit_keyset_pages(login: Any) -> None:
    from decibreath.db import new_session
    from decibreath.models import AuditLog

    c = login("admin")
    with new_session() as db:
        db.add_all(AuditLog(action=f"test.event{i}", meta={}) for i in range(7))
        db.commit()
    everyone = c.get("/api/v1/admin/audit?limit=200").json()
    paged, pages = _follow(c, "/api/v1/admin/audit?limit=3")
    assert [a["id"] for a in paged] == [a["id"] for a in everyone]
    assert pages == -(-len(everyone) // 3)


@pytest.mark.parametrize("sort", ["priority", "recent", "reports"])
def test_official_cases_keyset_pages(login: Any, seeded_city: str, sort: str) -> None:
    from decibreath.db import new_session
    from decibreath.models import CaseStatus, ComplaintCase, ComplaintCategory

    now = datetime.now(UTC)
    with new_session() as db:
        for i in range(8):
            db.add(
                ComplaintCase(
                    ref=f"OPS-{i:03d}",
                    city_id="chennai",
                    category=ComplaintCategory.traffic,
                    status=CaseStatus.new,
                    priority=i % 3,  # ties on purpose: the id tie-break must keep pages exact
                    geom="SRID=4326;POINT(80.27 13.05)",
                    complaint_count=1 + i % 2,
                    first_at=now - timedelta(days=2),
                    last_at=now - timedelta(hours=i % 4),
                )
            )
        db.commit()
    c = login("official")
    everyone = c.get(f"/api/v1/dashboard/chennai/cases?sort={sort}").json()
    assert len(everyone) >= 8
    paged, _ = _follow(c, f"/api/v1/dashboard/chennai/cases?sort={sort}&limit=3")
    assert [x["id"] for x in paged] == [x["id"] for x in everyone]


def test_map_reads_revalidate_with_etag(client: Any, seeded_city: str) -> None:
    for path in ("/api/v1/cities/chennai/hotspots", "/api/v1/cities/chennai/summary"):
        r = client.get(path)
        assert r.status_code == 200
        assert r.headers["cache-control"].startswith("public, max-age=300")
        assert "stale-while-revalidate" in r.headers["cache-control"]
        again = client.get(path, headers={"If-None-Match": r.headers["etag"]})
        assert again.status_code == 304, path


def test_public_api_is_private_cache_only(login: Any, seeded_city: str) -> None:
    c = login("citizen")
    key = c.post("/api/v1/me/api-keys", json={"name": "ops"}, headers=csrf(c)).json()["key"]
    r = c.get("/api/public/v1/cities/chennai/hotspots", headers={"X-API-Key": key})
    assert r.status_code == 200
    assert r.headers["cache-control"].startswith("private, max-age=60")
    assert "no-store" in c.get("/api/v1/me/api-keys").headers["cache-control"]
