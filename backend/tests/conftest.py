"""Test harness: a dedicated PostGIS database, migrated with Alembic, truncated between tests.

The database is opt-in: only tests that use `client`, `make_user`, `login`, `seeded_city` or
`clean_db` touch PostgreSQL, and those are marked `db` automatically. Pure tests run without it
(`pytest -m "not db"`).

External services (Nominatim, Overpass, OSRM, SMTP) are never called from tests: the geocoder
and router run in stub mode and mail is captured.
Synthetic measurements created here are test fixtures only; they never reach a real database.
"""

import os
import re
from collections.abc import Iterator
from typing import Any

import pytest
from sqlalchemy import create_engine, text

BASE_URL = os.environ.get(
    "DATABASE_URL", "postgresql+psycopg://decibreath:decibreath@localhost:5433/decibreath"
)
TEST_URL = re.sub(r"/[^/]+$", "/decibreath_test", BASE_URL)
os.environ["DATABASE_URL"] = TEST_URL
os.environ["ENV"] = "test"
os.environ["REDIS_URL"] = ""
os.environ["COOKIE_SECURE"] = "false"
os.environ["SMTP_HOST"] = ""
os.environ["DATA_DIR"] = os.environ.get("TEST_DATA_DIR", "/tmp/decibreath-test-data")  # noqa: S108
os.environ["CORS_ORIGINS"] = '["http://testserver"]'
os.environ["PUBLIC_WEB_URL"] = "http://testserver"
os.environ["GEOCODER"] = "stub"
os.environ["ROUTER"] = "stub"


def _create_db() -> None:
    admin = create_engine(BASE_URL, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        exists = c.execute(
            text("SELECT 1 FROM pg_database WHERE datname = 'decibreath_test'")
        ).scalar()
        if not exists:
            c.execute(text("CREATE DATABASE decibreath_test"))
    admin.dispose()


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "clean_db" in getattr(item, "fixturenames", ()):
            item.add_marker(pytest.mark.db)


@pytest.fixture(scope="session")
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
    "air_snapshot",
    "air_refresh_state",
]


@pytest.fixture
def clean_db(database: None) -> Iterator[None]:
    from decibreath.db import get_engine
    from decibreath.services import ratelimit

    ratelimit.reset_local()
    yield
    with get_engine().begin() as c:
        c.execute(text(f"TRUNCATE {', '.join(TABLES)} RESTART IDENTITY CASCADE"))


@pytest.fixture
def mailbox(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    sent: list[dict[str, str]] = []
    from decibreath.services import mail

    monkeypatch.setattr(
        mail,
        "send",
        lambda to, subject, body: sent.append({"to": to, "subject": subject, "body": body}),
    )
    return sent


@pytest.fixture
def client(clean_db: None) -> Any:
    from fastapi.testclient import TestClient

    from decibreath.main import app

    return TestClient(app, base_url="http://testserver")


def csrf(client: Any) -> dict[str, str]:
    return {"x-csrf-token": client.cookies.get("decibreath_csrf", "")}


@pytest.fixture
def make_user(clean_db: None) -> Any:
    from decibreath.auth.users import create_user
    from decibreath.db import new_session
    from decibreath.models import Role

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
def seeded_city(clean_db: None, monkeypatch: pytest.MonkeyPatch) -> str:
    """A small synthetic Chennai: one loud corridor, quiet surroundings, a school in the corridor."""
    from decibreath.ml import pipeline
    from decibreath.seed_e2e import seed_synthetic_city

    monkeypatch.setattr(pipeline, "reverse_label", lambda lat, lon, **_: "Test Road, Test Nagar")
    seed_synthetic_city("chennai")
    return "chennai"
