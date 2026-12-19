"""Public read-only API (`/api/public/v1`). Needs `X-API-Key`; 60 requests/minute per key.
Responses always carry provenance. Create keys in your account settings."""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Response, status

from maunam.api.routes import world
from maunam.auth.deps import DB, ApiKeyAuth
from maunam.services import report
from maunam.services.runs import city_for_point

router = APIRouter(tags=["public api"])


@router.get("/cities")
def cities(_: ApiKeyAuth, db: DB, response: Response) -> list[dict[str, Any]]:
    return world.cities(db, response)


@router.get("/cities/{city_id}/hotspots")
def hotspots(city_id: str, _: ApiKeyAuth, db: DB, response: Response) -> dict[str, Any]:
    return world.hotspots(city_id, db, response)


@router.get("/cities/{city_id}/summary")
def summary(city_id: str, _: ApiKeyAuth, db: DB, response: Response) -> dict[str, Any]:
    return world.summary(city_id, db, response)


@router.get("/levels")
def levels(
    _: ApiKeyAuth,
    db: DB,
    lat: Annotated[float, Query(ge=-90, le=90)],
    lon: Annotated[float, Query(ge=-180, le=180)],
) -> dict[str, Any]:
    """Modelled day and night Leq at a point, with uncertainty, legal limit and confidence."""
    city = city_for_point(lon, lat)
    if city is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Outside the modelled cities.")
    r = report.build(db, city, round(lon, 5), round(lat, 5))
    return {k: r[k] for k in ("city", "point", "zone", "day", "night", "evidence")}


@router.get("/stations")
def stations(_: ApiKeyAuth, db: DB, response: Response, city: str | None = None) -> dict[str, Any]:
    return world.stations(db, response, city)


@router.get("/sources")
def sources(_: ApiKeyAuth, db: DB, response: Response) -> list[dict[str, Any]]:
    return world.sources(db, response)
