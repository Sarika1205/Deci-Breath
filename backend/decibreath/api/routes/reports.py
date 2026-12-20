"""Address report (any point in India), geocoding proxy and shareable report links."""

import logging
import secrets
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, StringConstraints

from decibreath.air.service import AirService, get_air_service
from decibreath.api.routes import places
from decibreath.api.schemas import Lat, Lon, Strict
from decibreath.auth.deps import DB, ReadLimit, WriteLimit
from decibreath.models import SharedReport
from decibreath.services import geocode, report
from decibreath.services.runs import city_for_point, city_or_404

router = APIRouter(tags=["report"])
log = logging.getLogger(__name__)

# Same box as the India places and air endpoints.
INDIA_LAT = places.INDIA_LAT
INDIA_LON = places.INDIA_LON
OUTSIDE_INDIA = "That point is outside India. Reports cover places in India only."


def in_india(lat: float, lon: float) -> bool:
    return INDIA_LAT[0] <= lat <= INDIA_LAT[1] and INDIA_LON[0] <= lon <= INDIA_LON[1]


def _measured_noise(lat: float, lon: float) -> dict[str, Any]:
    try:
        place, cells = places.nearby(lat, lon)
        attribution = places.attribution()
    except (HTTPException, OSError, ValueError, KeyError):
        log.warning("India noise data unavailable for the report", exc_info=True)
        return report.measured_noise(None, [], status="unavailable")
    return report.measured_noise(place, cells, attribution=attribution)


def _air(service: AirService, lat: float, lon: float) -> dict[str, Any]:
    if service.snapshot is None:
        return report.air_section(None, status="warming_up")
    try:
        return report.air_section(service.at_payload(lat, lon))
    except Exception:  # air is one part of the report; never fail the rest for it
        log.warning("air lookup failed for the report", exc_info=True)
        return report.air_section(None, status="unavailable")


@router.get("/report", dependencies=[ReadLimit])
def address_report(
    db: DB,
    response: Response,
    air: Annotated[AirService, Depends(get_air_service)],
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
) -> dict[str, Any]:
    """What is it like here: noise (modelled in Chennai/Bengaluru, measured cells anywhere),
    air (modelled now and forecast, plus a CPCB station if configured) and what we don't know."""
    if not in_india(lat, lon):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, OUTSIDE_INDIA)
    lat, lon = round(lat, 5), round(lon, 5)
    noise = _measured_noise(lat, lon)
    air_part = _air(air, lat, lon)
    city = city_for_point(lon, lat)
    body: dict[str, Any] | None = None
    if city is not None:
        try:
            body = report.with_extras(report.build(db, city, lon, lat), noise=noise, air=air_part)
        except HTTPException as exc:
            if exc.status_code != status.HTTP_503_SERVICE_UNAVAILABLE:
                raise
            body = report.india(lon, lat, noise=noise, air=air_part, city_note="model_not_ready")
            body["city"] = city.id
    if body is None:
        body = report.india(lon, lat, noise=noise, air=air_part)
    # Air changes hourly; a report without air should be retried soon, not cached.
    response.headers["Cache-Control"] = (
        "public, max-age=300" if air_part["status"] == "ok" else "no-store"
    )
    return body


# Interface language for place names; anything else is ignored rather than rejected.
Lang = Annotated[str | None, Query(max_length=8)]


class PlaceOut(BaseModel):
    lat: float
    lon: float
    label: str
    # True when the address service was down and this is a town/district centre from our own list.
    approximate: bool | None = None


def _registry_matches(
    q: str, limit: int = 5, viewbox: tuple[float, float, float, float] | None = None
) -> list[PlaceOut]:
    """Towns and districts from the India registry whose name matches, as a coarse fallback.

    ``viewbox`` (west, south, east, north) keeps only centres inside a city search's box."""
    try:
        store = places.get_store()
    except HTTPException:
        return []
    needle = places.fold(q.strip())
    if not needle:
        return []
    hits = [p for p in store.places if needle in store.search_keys[p["id"]]]
    if viewbox is not None:
        west, south, east, north = viewbox
        hits = [
            p
            for p in hits
            if west <= p["centroid"][0] <= east and south <= p["centroid"][1] <= north
        ]
    hits.sort(key=lambda p: (not places.fold(p["name"]).startswith(needle), -p["stats"]["tracks"]))
    return [
        PlaceOut(
            lat=float(p["centroid"][1]),
            lon=float(p["centroid"][0]),
            label=f"{p['name']}, {p['state']}",
            approximate=True,
        )
        for p in hits[:limit]
    ]


def _upstream_reason(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}"
    return type(exc).__name__


@router.get(
    "/geocode",
    response_model=list[PlaceOut],
    response_model_exclude_none=True,
    dependencies=[ReadLimit],
)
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
        found = geocode.search(text, viewbox=viewbox, lang=lang)
    except Exception as exc:  # every provider unavailable: fall back to our own town list
        # Log only the reason, never the query (an address is personal data).
        log.warning("address search upstream failed: %s", _upstream_reason(exc))
        fallback = _registry_matches(text, viewbox=viewbox)
        if fallback:
            response.headers["Cache-Control"] = "no-store"
            return fallback
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            "Address search is unavailable right now. Try again in a minute, or use your location.",
        ) from exc
    if not found:  # nobody knew the address; a town or district of that name may still help
        response.headers["Cache-Control"] = "public, max-age=300"
        return _registry_matches(text, viewbox=viewbox)
    response.headers["Cache-Control"] = "public, max-age=3600"
    return [PlaceOut(lat=p.lat, lon=p.lon, label=p.label) for p in found]


@router.get(
    "/geocode/reverse",
    response_model=PlaceOut,
    response_model_exclude_none=True,
    dependencies=[ReadLimit],
)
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
    if not in_india(body.lat, body.lon):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, OUTSIDE_INDIA)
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
