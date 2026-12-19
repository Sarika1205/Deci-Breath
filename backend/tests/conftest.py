"""Test harness: a dedicated PostGIS database, migrated with Alembic, truncated between tests.

External services (Nominatim, Overpass, OSRM, SMTP) are never called from tests.
Synthetic measurements created here are test fixtures only; they never reach a real database.
"""

import os
import re
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
import pytest
from sqlalchemy import create_engine, text

BASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://maunam:maunam@localhost:5433/maunam"
)
TEST_URL = re.sub(r"/[^/]+$", "/maunam_test", BASE_URL)
os.environ["DATABASE_URL"] = TEST_URL
os.environ["ENV"] = "test"
os.environ["REDIS_URL"] = ""
os.environ["COOKIE_SECURE"] = "false"
os.environ["SMTP_HOST"] = ""
os.environ["DATA_DIR"] = os.environ.get("TEST_DATA_DIR", "/tmp/maunam-test-data")  # noqa: S108
os.environ["CORS_ORIGINS"] = '["http://testserver"]'
os.environ["PUBLIC_WEB_URL"] = "http://testserver"


def _create_db() -> None:
    admin = create_engine(BASE_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        exists = c.execute(text("SELECT 1 FROM pg_database WHERE datname = 'maunam_test'")).scalar()
        if not exists:
            c.execute(text("CREATE DATABASE maunam_test"))
    admin.dispose()


@pytest.fixture(scope="session", autouse=True)
def database() -> Iterator[None]:
    _create_db()
    from alembic.config import Config

    from alembic import command

    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.upgrade(cfg, "head")
    yield


TABLES = [
    "case_event",
    "complaint",
    "complaint_case",
    "shared_report",
    "audit_log",
    "api_key",
    "email_token",
    "refresh_token",
    "grid_cell",
    "surface",
    "hotspot",
    "pipeline_run",
    "measurement",
    "station_reading",
    "station",
    "poi",
    "road",
    "landuse",
    "app_user",
    "city",
    "data_source",
]


@pytest.fixture(autouse=True)
def clean_db(database: None) -> Iterator[None]:
    from maunam.db import get_engine
    from maunam.services import ratelimit

    ratelimit.reset_local()
    yield
    with get_engine().begin() as c:
        c.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))


@pytest.fixture
def mailbox(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    sent: list[dict[str, str]] = []
    from maunam.services import mail

    monkeypatch.setattr(
        mail,
        "send",
        lambda to, subject, body: sent.append({"to": to, "subject": subject, "body": body}),
    )
    return sent


@pytest.fixture
def client() -> Any:
    from fastapi.testclient import TestClient

    from maunam.main import app

    return TestClient(app, base_url="http://testserver")


def csrf(client: Any) -> dict[str, str]:
    return {"x-csrf-token": client.cookies.get("maunam_csrf", "")}


@pytest.fixture
def make_user() -> Any:
    from maunam.auth.users import create_user
    from maunam.db import new_session
    from maunam.models import Role

    def _make(
        email: str = "asha@example.org",
        role: str = "citizen",
        verified: bool = True,
        password: str = "kolam-at-dawn-42",
    ) -> dict[str, str]:
        with new_session() as db:
            create_user(db, email, password, "Asha", Role(role), verified=verified)
            db.commit()
        return {"email": email, "password": password}

    return _make


@pytest.fixture
def login(client: Any, make_user: Any) -> Any:
    def _login(role: str = "citizen", verified: bool = True, email: str | None = None) -> Any:
        creds = make_user(email=email or f"{role}@example.org", role=role, verified=verified)
        r = client.post("/api/v1/auth/login", json=creds)
        assert r.status_code == 200, r.text
        return client

    return _login


# ---------------------------------------------------------------- synthetic city (tests only)


@pytest.fixture
def seeded_city(monkeypatch: pytest.MonkeyPatch) -> str:
    """A small synthetic Chennai: one loud corridor, quiet surroundings, a school in the corridor."""
    from maunam.cities import CITIES
    from maunam.db import new_session
    from maunam.ingest.load import load_cities, load_sources
    from maunam.ml import pipeline
    from maunam.models import Measurement, Poi, Provenance

    monkeypatch.setattr(pipeline, "reverse_label", lambda lat, lon: "Test Road, Test Nagar")
    rng = np.random.default_rng(7)
    city = CITIES["chennai"]
    with new_session() as db:
        load_sources(db, {})
        load_cities(db)
        db.flush()
        t0 = datetime(2023, 3, 1, 8, tzinfo=UTC)
        rows = []
        for track in range(40):
            loud = track % 2 == 0
            lon0 = 80.2400 if loud else 80.2600
            lat0 = 13.0500 + (track % 10) * 0.0006
            for k in range(60):
                lon = lon0 + rng.normal(0, 0.0012)
                lat = lat0 + rng.normal(0, 0.0012)
                hour_shift = timedelta(hours=(track * 3) % 24, seconds=k)
                level = (74 if loud else 52) + rng.normal(0, 2.5)
                rows.append(
                    Measurement(
                        city_id=city.id,
                        geom=f"SRID=4326;POINT({lon} {lat})",
                        measured_at=t0 + hour_shift + timedelta(days=track),
                        laeq_db=float(level),
                        period="day",
                        provenance=Provenance.crowd,
                        source_id="noisecapture-india",
                        track_ref=f"t{track}",
                        accuracy_m=5.0,
                    )
                )
        db.add_all(rows)
        db.add(
            Poi(
                city_id=city.id,
                osm_ref="n1",
                kind="school",
                name="Test Higher Secondary School",
                is_sensitive=True,
                geom="SRID=4326;POINT(80.2402 13.0525)",
            )
        )
        db.commit()
    pipeline.run_city("chennai")
    return "chennai"
