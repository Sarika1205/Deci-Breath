from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from decibreath.cities import CITIES, CityDef
from decibreath.ml.raster import Raster
from decibreath.models import PipelineRun, Surface


def city_or_404(city_id: str) -> CityDef:
    city = CITIES.get(city_id)
    if city is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, f"We don't model '{city_id}'. Try: {', '.join(CITIES)}."
        )
    return city


def city_for_point(lon: float, lat: float) -> CityDef | None:
    for c in CITIES.values():
        w, s, e, n = c.bbox
        if w <= lon <= e and s <= lat <= n:
            return c
    return None


def current_run(db: Session, city_id: str) -> PipelineRun:
    run = db.scalar(
        select(PipelineRun).where(PipelineRun.city_id == city_id, PipelineRun.is_current)
    )
    if run is None:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "The model for this city is still being built."
        )
    return run


def surface(db: Session, run_id: int, band: str) -> Raster | None:
    payload = db.scalar(
        select(Surface.payload).where(Surface.run_id == run_id, Surface.band == band)
    )
    return Raster(**payload) if payload else None  # type: ignore[typeddict-item]


def point_wkt(lon: float, lat: float) -> str:
    return f"SRID=4326;POINT({lon} {lat})"


def within_m(
    db: Session,
    table: str,
    lon: float,
    lat: float,
    metres: float,
    where: str = "",
    params: dict[str, object] | None = None,
    limit: int = 50,
) -> list[dict[str, Any]]:
    """Nearby lookup on a geography cast. `table`/`where` are code constants; values go in `params`."""
    sql = text(
        f"SELECT *, ST_Distance(geom::geography, ST_GeogFromText(:p)) AS dist_m FROM {table} "  # noqa: S608
        f"WHERE ST_DWithin(geom::geography, ST_GeogFromText(:p), :m) {where} ORDER BY dist_m LIMIT :lim"
    )
    rows = (
        db.execute(sql, {"p": point_wkt(lon, lat), "m": metres, "lim": limit, **(params or {})})
        .mappings()
        .all()
    )
    return [dict(r) for r in rows]
