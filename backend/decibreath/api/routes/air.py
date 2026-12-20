"""Air quality for all of India: modelled (CAMS via Open-Meteo) and, if configured, measured (CPCB).

Responses are served from the in-process snapshot; no request ever calls an upstream API.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse

from decibreath.air.openmeteo import IST
from decibreath.air.points import LAT_MAX, LAT_MIN, LON_MAX, LON_MIN
from decibreath.air.service import AirService, get_air_service
from decibreath.air.settings import load_settings
from decibreath.auth.deps import ReadLimit

CACHE_CONTROL = "public, max-age=300, stale-while-revalidate=600"


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    """Start the background refresher unless AIR_REFRESH=0 (merged into the app's lifespan)."""
    service = get_air_service() if load_settings().refresh_enabled else None
    if service is not None:
        service.start()
    yield
    if service is not None:
        service.stop()


router = APIRouter(prefix="/air", tags=["air"], dependencies=[ReadLimit], lifespan=lifespan)

Service = Annotated[AirService, Depends(get_air_service)]
Lat = Annotated[float, Query(ge=LAT_MIN, le=LAT_MAX, description="Latitude, India bounds")]
Lon = Annotated[float, Query(ge=LON_MIN, le=LON_MAX, description="Longitude, India bounds")]


def _warming_up(service: AirService) -> JSONResponse:
    return JSONResponse(
        {"status": "warming_up", "errors": service.errors},
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        headers={"Retry-After": "120", "Cache-Control": "no-store"},
    )


@router.get("/grid", response_model=None)
def grid(
    service: Service,
    response: Response,
    hour: Annotated[str | None, Query(description="ISO hour, e.g. 2026-12-20T14:00+05:30")] = None,
) -> dict[str, Any] | JSONResponse:
    snap = service.snapshot
    if snap is None:
        return _warming_up(service)
    index = None
    if hour is not None:
        try:
            t = datetime.fromisoformat(hour)
        except ValueError as e:
            raise HTTPException(422, "hour must be ISO 8601") from e
        if t.tzinfo is None:
            t = t.replace(tzinfo=IST)
        index = snap.hour_index(t)
        if index is None or index not in snap.valid_hours():
            raise HTTPException(422, "hour is not in the current snapshot")
    response.headers["Cache-Control"] = CACHE_CONTROL
    return service.grid_payload(index)


@router.get("/at", response_model=None)
def at(service: Service, response: Response, lat: Lat, lon: Lon) -> dict[str, Any] | JSONResponse:
    if service.snapshot is None:
        return _warming_up(service)
    response.headers["Cache-Control"] = CACHE_CONTROL
    return service.at_payload(lat, lon)


@router.get("/stations")
def stations(service: Service, response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = CACHE_CONTROL
    return service.stations_payload()
