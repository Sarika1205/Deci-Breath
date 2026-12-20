"""Walking routes between two points anywhere in India, with honest noise and air context.

Inside a modelled city (Chennai, Bengaluru) routes are scored on the city's noise surface.
Elsewhere, or while a city's model is not ready, they are scored on measured crowd cells and the
response says how much of each route that covers. Air is modelled (CAMS, ~45 km) for the trip
as a whole: it cannot tell two streets apart, so it is never used to rank routes."""

import logging
from typing import Annotated, Any, Literal

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, status

from decibreath.air.service import AirService, get_air_service
from decibreath.api.routes.places import get_store
from decibreath.auth.deps import DB, ReadLimit
from decibreath.services import routing
from decibreath.services.runs import city_for_point, current_run, surface

log = logging.getLogger(__name__)
router = APIRouter(tags=["routes"])

Coord = Annotated[
    str, Query(pattern=r"^-?\d{1,3}(\.\d+)?,-?\d{1,2}(\.\d+)?$", description="lon,lat")
]
INDIA_LAT = (6.0, 38.0)
INDIA_LON = (68.0, 98.0)
BAND_COLUMN = {"day": 2, "night": 3}


def _parse(c: str) -> tuple[float, float]:
    lon, lat = (float(v) for v in c.split(","))
    return lon, lat


def _in_india(p: tuple[float, float]) -> bool:
    lon, lat = p
    return INDIA_LAT[0] <= lat <= INDIA_LAT[1] and INDIA_LON[0] <= lon <= INDIA_LON[1]


def _modelled_raster(db: Any, a: tuple[float, float], b: tuple[float, float], band: str) -> Any:
    """The shared city's surface for `band`, or None (different cities, model not built yet)."""
    city = city_for_point(*a)
    if city is None or city_for_point(*b) is not city:
        return None
    try:
        run = current_run(db, city.id)
    except HTTPException:  # model still being built: fall back to measured cells
        return None
    return surface(db, run.id, band)


def _measured_cells(band: str) -> list[list[float | None]]:
    try:
        rows = get_store().all_rows()
    except HTTPException:  # India data missing on this server: score nothing, still route
        return []
    k = BAND_COLUMN[band]
    return [[r[0], r[1], r[k]] for r in rows]


def air_along(service: AirService, line: list[list[float]]) -> dict[str, Any]:
    """Modelled air at the start, middle and end of the walk; the worst of them."""
    if service.snapshot is None:
        return {"status": "warming_up"}
    picks = [line[0], line[len(line) // 2], line[-1]]
    seen: dict[tuple[float, float], dict[str, Any]] = {}
    for lon, lat in picks:
        m = service.at_payload(lat, lon).get("modelled")
        if m and m.get("naqi") is not None:
            gp = m["grid_point"]
            seen[(gp["lat"], gp["lon"])] = m
    if not seen:
        return {"status": "unavailable"}
    worst = max(seen.values(), key=lambda m: m["naqi"])
    return {
        "status": "ok",
        "provenance": "modelled",
        "naqi": worst["naqi"],
        "category": worst["category"],
        "prominent": worst["prominent"],
        "hour": worst["hour"],
        "grid_points": len(seen),
        "note": (
            "Modelled (CAMS, about 45 km grid), the same for every route here; "
            "not a street-level measurement."
        ),
    }


@router.get("/routes/quiet", dependencies=[ReadLimit])
def quiet(
    db: DB,
    air: Annotated[AirService, Depends(get_air_service)],
    origin: Coord,
    destination: Coord,
    when: Literal["day", "night"] = "day",
) -> dict[str, Any]:
    a, b = _parse(origin), _parse(destination)
    if not (_in_india(a) and _in_india(b)):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Both ends must be in India.")
    straight = routing.haversine_m(*a, *b)
    if straight > routing.MAX_WALK_M:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Walking routes are limited to {routing.MAX_WALK_M / 1000:.0f} km.",
        )
    if straight < routing.MIN_WALK_M:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "From and To are the same place.")
    try:
        raster = _modelled_raster(db, a, b, when)
        if raster is not None:
            out = routing.quiet_routes(a, b, raster, when)
        else:
            out = routing.measured_routes(a, b, _measured_cells(when), when)
    except httpx.HTTPError as exc:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "The routing service didn't answer. Try again in a minute."
        ) from exc
    try:
        out["air"] = (
            air_along(air, out["routes"][0]["geometry"]["coordinates"]) if out["routes"] else None
        )
    except Exception:  # air is context only; never fail the routes because of it
        log.exception("air along route failed")
        out["air"] = {"status": "unavailable"}
    return out
