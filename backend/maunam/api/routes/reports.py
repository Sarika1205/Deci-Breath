"""Address report, geocoding proxy and shareable report links."""

import secrets
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, StringConstraints

from maunam.api.schemas import Lat, Lon, Strict
from maunam.auth.deps import DB, ReadLimit, WriteLimit
from maunam.models import SharedReport
from maunam.services import geocode, report
from maunam.services.runs import city_for_point, city_or_404

router = APIRouter(tags=["report"])


@router.get("/report", dependencies=[ReadLimit])
def address_report(
    db: DB,
    response: Response,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
) -> dict[str, Any]:
    city = city_for_point(lon, lat)
    if city is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "That place is outside the cities we model (Chennai, Bengaluru).",
        )
    response.headers["Cache-Control"] = "public, max-age=600"
    return report.build(db, city, round(lon, 5), round(lat, 5))


# Interface language for place names; anything else is ignored rather than rejected.
Lang = Annotated[str | None, Query(max_length=8)]


class PlaceOut(BaseModel):
    lat: float
    lon: float
    label: str


@router.get("/geocode", response_model=list[PlaceOut], dependencies=[ReadLimit])
def search(
    response: Response,
    q: Annotated[str, Query(min_length=3, max_length=120)],
    city: str | None = None,
    lang: Lang = None,
) -> list[PlaceOut]:
    """Address, landmark or PIN search anywhere in India; ``city`` (optional) keeps results inside it."""
    text = " ".join(q.split())
    if len(text) < 3:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Type at least 3 characters.")
    viewbox = city_or_404(city).bbox if city else None
    try:
        places = geocode.search(text, viewbox=viewbox, lang=lang)
    except Exception as exc:  # upstream unavailable: say so plainly
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "Address search is unavailable right now. Try again in a minute, or tap the map.",
        ) from exc
    response.headers["Cache-Control"] = "public, max-age=3600"
    return [PlaceOut(lat=p.lat, lon=p.lon, label=p.label) for p in places]


@router.get("/geocode/reverse", response_model=PlaceOut, dependencies=[ReadLimit])
def reverse(
    response: Response,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
    lang: Lang = None,
) -> PlaceOut:
    """A short place name for a point (for "use my location"); falls back to coordinates."""
    try:
        label = geocode.reverse_label(lat, lon, lang)
    except Exception:  # a name is a nicety; never fail the caller for it
        label = None
    response.headers["Cache-Control"] = "public, max-age=86400"
    return PlaceOut(lat=lat, lon=lon, label=label or f"{lat:.4f}°N, {lon:.4f}°E")


class ShareIn(Strict):
    lat: Lat
    lon: Lon
    label: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class ShareOut(BaseModel):
    slug: str
    lat: float
    lon: float
    label: str


@router.post("/reports/share", status_code=201, response_model=ShareOut, dependencies=[WriteLimit])
def share(body: ShareIn, db: DB) -> ShareOut:
    if city_for_point(body.lon, body.lat) is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            "Only places inside a modelled city can be shared.",
        )
    # Round to ~11 m: enough to find the street, not enough to pinpoint a door.
    row = SharedReport(
        slug=secrets.token_urlsafe(6),
        lat=round(body.lat, 4),
        lon=round(body.lon, 4),
        label=body.label,
    )
    db.add(row)
    db.commit()
    return ShareOut(slug=row.slug, lat=row.lat, lon=row.lon, label=row.label)


@router.get("/reports/share/{slug}", response_model=ShareOut, dependencies=[ReadLimit])
def shared(slug: Annotated[str, StringConstraints(max_length=16)], db: DB) -> ShareOut:
    row = db.get(SharedReport, slug)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This shared report doesn't exist.")
    return ShareOut(slug=row.slug, lat=row.lat, lon=row.lon, label=row.label)
