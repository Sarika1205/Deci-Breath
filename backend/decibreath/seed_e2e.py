"""Fixtures for end-to-end tests and local demos: `decibreath seed-e2e`.

Creates four verified accounts (one per role), makes sure Chennai has a built model and puts
one open complaint case in T. Nagar for the official dashboard. Idempotent: running it twice
changes nothing the second time. Refused when ENV=prod.

The synthetic city below is fabricated test data (a loud corridor in quiet surroundings). It is
only ever written when Chennai has no model at all, and never in production.
"""

from datetime import UTC, datetime, timedelta
from typing import Any

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from decibreath.auth.passwords import hash_password, password_problems
from decibreath.auth.users import create_user, find_by_email
from decibreath.cities import CITIES
from decibreath.config import get_settings
from decibreath.db import new_session
from decibreath.models import (
    Complaint,
    ComplaintCase,
    ComplaintCategory,
    DataSource,
    Measurement,
    PipelineRun,
    Poi,
    Provenance,
    Role,
)
from decibreath.services.audit import audit

E2E_PASSWORD = "Quiet-Streets-2026"
E2E_USERS: tuple[tuple[str, Role, str], ...] = (
    ("citizen@decibreath.test", Role.citizen, "E2E Citizen"),
    ("contributor@decibreath.test", Role.contributor, "E2E Contributor"),
    ("official@decibreath.test", Role.official, "E2E Official"),
    ("admin@decibreath.test", Role.admin, "E2E Admin"),
)
E2E_CITY = "chennai"
# T. Nagar, Chennai: the same point the stub geocoder returns first.
E2E_CASE_LAT = 13.0418
E2E_CASE_LON = 80.2337
E2E_CASE_CATEGORY = ComplaintCategory.loudspeaker
E2E_CASE_DESCRIPTION = "Loudspeaker past midnight near the market (e2e seed)."


def _refuse_in_prod() -> None:
    if get_settings().is_prod:
        raise SystemExit("seed data is for development and tests only; refused with ENV=prod")


def seed_synthetic_city(city_id: str = E2E_CITY) -> None:
    """A small synthetic city: one loud corridor, quiet surroundings, a school in the corridor.

    Inserts fabricated crowd measurements and runs the pipeline. Tests and e2e only."""
    from decibreath.ingest.load import load_cities, load_sources
    from decibreath.ml import pipeline

    _refuse_in_prod()
    rng = np.random.default_rng(7)
    city = CITIES[city_id]
    with new_session() as db:
        if db.scalar(select(DataSource.id).limit(1)) is None:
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
        if db.scalar(select(Poi.id).where(Poi.city_id == city.id, Poi.osm_ref == "n1")) is None:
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
    pipeline.run_city(city_id)


def _current_run_id(db: Session, city_id: str) -> int | None:
    return db.scalar(
        select(PipelineRun.id).where(PipelineRun.city_id == city_id, PipelineRun.is_current)
    )


def ensure_city_model(city_id: str = E2E_CITY) -> dict[str, Any]:
    with new_session() as db:
        run_id = _current_run_id(db, city_id)
    if run_id is not None:
        return {"id": city_id, "run_id": run_id, "source": "existing"}
    with new_session() as db:
        has_data = db.scalar(select(Measurement.id).where(Measurement.city_id == city_id).limit(1))
    if has_data is not None:
        raise SystemExit(
            f"{city_id} has measurements but no current model; run `decibreath pipeline {city_id}` "
            "(or wait for bootstrap) instead of seeding synthetic data"
        )
    seed_synthetic_city(city_id)
    with new_session() as db:
        run_id = _current_run_id(db, city_id)
    if run_id is None:
        raise SystemExit(f"{city_id}: the pipeline did not produce a current run")
    return {"id": city_id, "run_id": run_id, "source": "synthetic"}


def ensure_users(db: Session) -> list[dict[str, Any]]:
    out = []
    for email, role, name in E2E_USERS:
        problems = password_problems(E2E_PASSWORD, email)
        if problems:
            raise SystemExit(f"{email}: {'; '.join(problems)}")
        user = find_by_email(db, email)
        created = user is None
        if user is None:
            user = create_user(db, email, E2E_PASSWORD, name, role, verified=True)
        else:
            user.role = role
            user.password_hash = hash_password(E2E_PASSWORD)
            if user.email_verified_at is None:
                user.email_verified_at = datetime.now(UTC)
        if created and role == Role.contributor:
            # Same record the in-app opt-in writes (both acknowledgements are required there).
            audit(
                db,
                "role.contributor_optin",
                actor=user.id,
                understands_uncalibrated=True,
                agrees_location_fuzzing=True,
                via="seed-e2e",
            )
        out.append({"email": email, "role": role.value, "created": created})
    db.flush()
    return out


def ensure_case(db: Session) -> dict[str, Any]:
    from decibreath.services.complaints import file_complaint

    citizen = find_by_email(db, E2E_USERS[0][0])
    if citizen is None:
        raise SystemExit("run ensure_users first")
    existing = db.scalar(
        select(ComplaintCase)
        .join(Complaint, Complaint.case_id == ComplaintCase.id)
        .where(Complaint.user_id == citizen.id, Complaint.description == E2E_CASE_DESCRIPTION)
        .limit(1)
    )
    created = existing is None
    case = (
        existing
        or file_complaint(
            db,
            citizen,
            CITIES[E2E_CITY],
            E2E_CASE_CATEGORY,
            E2E_CASE_DESCRIPTION,
            E2E_CASE_LON,
            E2E_CASE_LAT,
            datetime.now(UTC) - timedelta(hours=1),
            None,
        )[1]
    )
    return {
        "id": case.id,
        "ref": case.ref,
        "status": case.status.value,
        "category": case.category.value,
        "city": case.city_id,
        "lat": E2E_CASE_LAT,
        "lon": E2E_CASE_LON,
        "created": created,
    }


def run() -> dict[str, Any]:
    _refuse_in_prod()
    city = ensure_city_model()
    with new_session() as db:
        users = ensure_users(db)
        case = ensure_case(db)
        db.commit()
    return {"users": users, "city": city, "case": case}
