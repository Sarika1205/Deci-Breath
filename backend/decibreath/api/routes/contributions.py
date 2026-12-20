"""Phone-microphone readings from contributors, anywhere in India.

Privacy: the browser sends a position, and the server snaps it to the centre of a 100 m grid
square *before* anything is written. The exact coordinate is never stored or logged. Only the
sound level is sent: the app never records or uploads audio.
Honesty: phone microphones are uncalibrated. Every reading is stored as crowd-sourced with a
confidence capped at 0.6, and the UI says so at the moment of recording. A position the
contributor typed (no usable GPS) is marked `location_source = "typed"`, gets a lower
confidence and a coarse accuracy, and is kept out of model training.
Readings outside the modelled cities are stored without a city (`city_id` NULL); city-scoped
queries never see them.
"""

import math
from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal
from zoneinfo import ZoneInfo

import numpy as np
from fastapi import APIRouter, HTTPException, Request, status
from pydantic import Field, model_validator
from sqlalchemy import select, text

from decibreath.air.points import in_india_bounds
from decibreath.api.schemas import Lat, Lon, Strict
from decibreath.auth.deps import DB, Contributor, WriteLimit
from decibreath.legal import period_of
from decibreath.ml.grid import MetricGrid
from decibreath.models import Measurement, Provenance
from decibreath.services.audit import audit
from decibreath.services.runs import city_for_point

router = APIRouter(prefix="/contributions", tags=["contributions"])
FUZZ_GRID_M = 100.0
MAX_GPS_ACCURACY_M = 200.0
# A typed address is placed by a geocoder whose precision we do not know: record it as coarse.
TYPED_ACCURACY_M = 250.0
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
    # Required for a device fix; ignored for a typed address.
    gps_accuracy_m: Annotated[float, Field(ge=0, le=5000)] | None = None
    location_source: Literal["gps", "typed"] = "gps"
    clipped: bool = False

    @model_validator(mode="after")
    def _gps_needs_accuracy(self) -> "ReadingIn":
        if self.location_source == "gps" and self.gps_accuracy_m is None:
            raise ValueError("gps_accuracy_m is required when location_source is 'gps'.")
        return self


def utm_epsg_for(lon: float, lat: float) -> int:
    """WGS 84 / UTM zone EPSG code for a point (326zz north, 327zz south).

    India spans zones 42 (Gujarat's west coast) to 47 (eastern Arunachal Pradesh)."""
    if not (-180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0) or math.isnan(lon + lat):
        raise ValueError(f"Not a WGS 84 position: {lon}, {lat}")
    zone = min(int((lon + 180.0) // 6.0) + 1, 60)
    return (32600 if lat >= 0 else 32700) + zone


def fuzz(lon: float, lat: float, epsg: int | None = None) -> tuple[float, float]:
    """Snap to the centre of the containing 100 m UTM square (zone from longitude by default)."""
    epsg = epsg if epsg is not None else utm_epsg_for(lon, lat)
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
    if r.location_source == "typed":
        c -= 0.1
    elif r.gps_accuracy_m is not None and r.gps_accuracy_m <= 30:
        c += 0.05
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
    typed = body.location_source == "typed"
    if not typed and (body.gps_accuracy_m or 0.0) > MAX_GPS_ACCURACY_M:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Location is too imprecise (over 200 m). Step outside and retry, or type the address.",
        )
    if body.lmax_db < body.laeq_db:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Lmax cannot be below LAeq.")
    if not in_india_bounds(body.lat, body.lon):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "This position is outside India. Readings are accepted anywhere in India.",
        )
    city = city_for_point(body.lon, body.lat)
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
    # Inside a modelled city keep its own grid; elsewhere the UTM zone of the point.
    flon, flat = fuzz(body.lon, body.lat, city.utm_epsg if city else None)
    accuracy = TYPED_ACCURACY_M if typed else max(body.gps_accuracy_m or 0.0, FUZZ_GRID_M / 2)
    m = Measurement(
        city_id=city.id if city else None,
        geom=f"SRID=4326;POINT({flon} {flat})",
        measured_at=recorded,
        laeq_db=round(body.laeq_db, 1),  # already corrected; see ReadingIn
        period=period_of(recorded.astimezone(IST)),
        provenance=Provenance.crowd,
        source_id="decibreath-contributions",
        accuracy_m=accuracy,
        confidence=reading_confidence(body),
        calibration_offset_db=body.calibration_offset_db,
        contributor_id=user.id,
        location_source=body.location_source,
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
        "city": city.id if city else None,
        "location_source": body.location_source,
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
                Measurement.location_source,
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
