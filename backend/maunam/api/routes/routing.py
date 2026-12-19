"""Quiet routes between two points."""

from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, HTTPException, Query, status

from maunam.auth.deps import DB, ReadLimit
from maunam.services import routing
from maunam.services.runs import city_for_point, current_run, surface

router = APIRouter(tags=["routes"])

Coord = Annotated[
    str, Query(pattern=r"^-?\d{1,3}(\.\d+)?,-?\d{1,2}(\.\d+)?$", description="lon,lat")
]


def _parse(c: str) -> tuple[float, float]:
    lon, lat = (float(v) for v in c.split(","))
    return lon, lat


@router.get("/routes/quiet", dependencies=[ReadLimit])
def quiet(
    db: DB, origin: Coord, destination: Coord, when: Literal["day", "night"] = "day"
) -> dict[str, Any]:
    a, b = _parse(origin), _parse(destination)
    city = city_for_point(*a)
    if city is None or city_for_point(*b) is not city:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Both ends must be inside the same modelled city."
        )
    if routing.haversine_m(*a, *b) > 15_000:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY, "Walking routes are limited to 15 km."
        )
    run = current_run(db, city.id)
    raster = surface(db, run.id, when)
    if raster is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "No noise surface for this time yet."
        )
    try:
        return routing.quiet_routes(a, b, raster, when)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "The routing service didn't answer. Try again in a minute."
        ) from exc
