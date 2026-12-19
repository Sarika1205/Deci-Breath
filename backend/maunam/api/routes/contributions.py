"""Phone-microphone readings from contributors.

Privacy: the browser sends a position, and the server snaps it to the centre of a 100 m grid
square *before* anything is written. The exact coordinate is never stored or logged.
Honesty: phone microphones are uncalibrated. Every reading is stored as crowd-sourced with a
confidence capped at 0.6, and the UI says so at the moment of recording.
"""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any
from zoneinfo import ZoneInfo

import numpy as np
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import Field
from sqlalchemy import select, text

from maunam.api.schemas import Lat, Lon, Strict
from maunam.auth.deps import DB, Contributor, WriteLimit
from maunam.legal import period_of
from maunam.ml.grid import MetricGrid
from maunam.models import Measurement, Provenance
from maunam.services.audit import audit
from maunam.services.runs import city_for_point

router = APIRouter(prefix="/contributions", tags=["contributions"])
FUZZ_GRID_M = 100.0
IST = ZoneInfo("Asia/Kolkata")


class ReadingIn(Strict):
    """`laeq_db` and `lmax_db` are the levels the app shows, i.e. *after* the user's calibration
    offset was added. `calibration_offset_db` records that offset (meter − phone) as metadata;
    the server and the pipeline never add it a second time."""

    lat: Lat
    lon: Lon
    laeq_db: Annotated[float, Field(ge=20, le=130)]
    lmax_db: Annotated[float, Field(ge=20, le=140)]
    duration_s: Annotated[float, Field(ge=10, le=600)]
    calibration_offset_db: Annotated[float, Field(ge=-20, le=20)] = 0.0
    recorded_at: datetime
    gps_accuracy_m: Annotated[float, Field(ge=0, le=5000)]
    clipped: bool = False


def fuzz(lon: float, lat: float, epsg: int) -> tuple[float, float]:
    """Snap to the centre of the containing 100 m UTM square."""
    g = MetricGrid(epsg, FUZZ_GRID_M)
    x, y = g.to_xy(np.array([lon]), np.array([lat]))
    i, j = g.cell_index(x, y)
    cx, cy = g.cell_centre(int(i[0]), int(j[0]))
    flon, flat = g.to_lonlat(np.array([cx]), np.array([cy]))
    return round(float(flon[0]), 6), round(float(flat[0]), 6)


def reading_confidence(r: ReadingIn) -> float:
    c = 0.3
    c += min(r.duration_s, 120) / 120 * 0.15
    c += 0.1 if r.calibration_offset_db != 0 else 0.0
    c += 0.05 if r.gps_accuracy_m <= 30 else 0.0
    c -= 0.2 if r.clipped else 0.0
    return round(max(0.05, min(c, 0.6)), 2)


@router.post("", status_code=201, dependencies=[WriteLimit])
def submit(body: ReadingIn, user: Contributor, request: Request, db: DB) -> dict[str, Any]:
    now = datetime.now(UTC)
    recorded = body.recorded_at if body.recorded_at.tzinfo else body.recorded_at.replace(tzinfo=UTC)
    if not (now - timedelta(days=2) <= recorded <= now + timedelta(minutes=5)):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Readings must be submitted within two days."
        )
    if body.gps_accuracy_m > 200:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Location is too imprecise (over 200 m). Step outside and retry.",
        )
    if body.lmax_db < body.laeq_db:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Lmax cannot be below LAeq.")
    city = city_for_point(body.lon, body.lat)
    if city is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "We only accept readings inside Chennai and Bengaluru for now.",
        )
    recent = db.scalar(
        text(
            "SELECT count(*) FROM measurement WHERE contributor_id = :u AND created_at > now() - interval '1 hour'"
        ),
        {"u": user.id},
    )
    if (recent or 0) >= 30:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "That's 30 readings this hour — thank you! Take a break.",
        )
    flon, flat = fuzz(body.lon, body.lat, city.utm_epsg)
    m = Measurement(
        city_id=city.id,
        geom=f"SRID=4326;POINT({flon} {flat})",
        measured_at=recorded,
        laeq_db=round(body.laeq_db, 1),  # already corrected; see ReadingIn
        period=period_of(recorded.astimezone(IST)),
        provenance=Provenance.crowd,
        source_id="maunam-contributions",
        accuracy_m=max(body.gps_accuracy_m, FUZZ_GRID_M / 2),
        confidence=reading_confidence(body),
        calibration_offset_db=body.calibration_offset_db,
        contributor_id=user.id,
    )
    db.add(m)
    db.flush()
    audit(
        db,
        "contribution.created",
        actor=user.id,
        target_type="measurement",
        target_id=str(m.id),
        request=request,
    )
    db.commit()
    return {
        "id": m.id,
        "stored_lat": flat,
        "stored_lon": flon,
        "confidence": m.confidence,
        "period": m.period,
        "provenance": "crowd",
        "city": city.id,
    }


@router.get("/mine")
def mine(user: Contributor, db: DB) -> list[dict[str, Any]]:
    rows = (
        db.execute(
            select(
                Measurement.id,
                Measurement.measured_at,
                Measurement.laeq_db,
                Measurement.confidence,
                Measurement.period,
                Measurement.city_id,
            )
            .where(Measurement.contributor_id == user.id)
            .order_by(Measurement.measured_at.desc())
            .limit(200)
        )
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]


@router.delete("/{reading_id}", status_code=204, dependencies=[WriteLimit])
def delete_reading(reading_id: int, user: Contributor, db: DB) -> None:
    m = db.get(Measurement, reading_id)
    if m is None or m.contributor_id != user.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such reading.")
    db.delete(m)
    db.commit()
