"""Public, read-only map data. No account needed; aggregates only."""

import json
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from decibreath.air import standards
from decibreath.air.catalogue import air_entries, static_entries
from decibreath.air.service import AirService, get_air_service
from decibreath.api.http_cache import cached_json, public_cache
from decibreath.auth.deps import DB, ReadLimit
from decibreath.cities import CITIES, CPCB_CITIES, CityDef
from decibreath.legal import LIMITS, ZoneClass
from decibreath.ml.raster import BANDS
from decibreath.models import DataSource, PipelineRun
from decibreath.services.runs import city_or_404, current_run, surface

router = APIRouter(tags=["map"], dependencies=[ReadLimit])
AirSvc = Annotated[AirService, Depends(get_air_service)]
Band = Literal["day", "night", "00", "03", "06", "09", "12", "15", "18", "21"]


def _cache(response: Response, seconds: int = 300) -> None:
    # Model outputs change only when a pipeline run completes; ETags (added by the HTTP cache
    # middleware) make revalidation after max-age cheap.
    public_cache(response, max_age=seconds, swr=3600)


def _key(what: str, run: PipelineRun) -> tuple[str, str, int, str]:
    """Map payloads are a pure function of the city's current run. started_at is in the key
    because ids restart when a database is rebuilt (and between tests)."""
    return (what, run.city_id, run.id, run.started_at.isoformat())


def _fc(rows: list[Any]) -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": json.loads(r["geometry"]),
                "properties": {k: v for k, v in r.items() if k != "geometry"},
            }
            for r in rows
        ],
    }


@router.get("/cities")
def cities(db: DB, response: Response) -> list[dict[str, Any]]:
    _cache(response)
    out = []
    for c in CITIES.values():
        run = (
            db.execute(
                text(
                    "SELECT id, metrics, started_at FROM pipeline_run WHERE city_id = :c AND is_current"
                ),
                {"c": c.id},
            )
            .mappings()
            .first()
        )
        out.append(
            {
                "id": c.id,
                "name": c.name,
                "state": c.state,
                "bbox": c.bbox,
                "model": None
                if run is None
                else {
                    "run_id": run["id"],
                    "built_at": run["started_at"],
                    **{
                        k: run["metrics"].get(k)
                        for k in (
                            "n_points",
                            "n_tracks",
                            "n_cells",
                            "n_hotspots",
                            "bands",
                            "date_range",
                        )
                    },
                },
            }
        )
    return out


@router.get("/cities/{city_id}/summary")
def summary(city_id: str, db: DB, response: Response) -> Response:
    city = city_or_404(city_id)
    run = current_run(db, city.id)
    _cache(response)
    return cached_json(response, _key("summary", run), lambda: _summary(db, city, run))


def _summary(db: Session, city: CityDef, run: PipelineRun) -> dict[str, Any]:
    row = (
        db.execute(
            text("""
        SELECT count(*) AS cells,
          count(*) FILTER (WHERE laeq_night IS NOT NULL) AS night_cells,
          count(*) FILTER (WHERE laeq_night IS NOT NULL AND laeq_night > CASE zone_class
             WHEN 'industrial' THEN 70 WHEN 'commercial' THEN 55 WHEN 'residential' THEN 45 ELSE 40 END) AS night_over,
          count(*) FILTER (WHERE laeq_day IS NOT NULL) AS day_cells,
          count(*) FILTER (WHERE laeq_day IS NOT NULL AND laeq_day > CASE zone_class
             WHEN 'industrial' THEN 75 WHEN 'commercial' THEN 65 WHEN 'residential' THEN 55 ELSE 50 END) AS day_over
        FROM grid_cell WHERE run_id = :r AND publishable"""),
            {"r": run.id},
        )
        .mappings()
        .one()
    )
    stations = (
        db.execute(
            text("""
        SELECT count(*) AS n, count(*) FILTER (WHERE r.leq_db > CASE s.zone_class
           WHEN 'industrial' THEN 70 WHEN 'commercial' THEN 55 WHEN 'residential' THEN 45 ELSE 40 END) AS over
        FROM station s JOIN station_reading r ON r.station_id = s.id
        WHERE s.city_name = :n AND r.year = 2020 AND r.period = 'night'"""),
            {"n": city.cpcb_name},
        )
        .mappings()
        .one()
    )
    return {
        "city": city.id,
        "run_id": run.id,
        "metrics": run.metrics,
        "cells": dict(row),
        "official_stations_night_2020": dict(stations),
    }


@router.get("/cities/{city_id}/surface/{band}")
def surface_band(city_id: str, band: Band, db: DB, response: Response) -> Response:
    city = city_or_404(city_id)
    run = current_run(db, city.id)

    def build() -> dict[str, Any]:
        r = surface(db, run.id, band)
        if r is None:  # raised before anything is cached, so it is re-checked every time
            raise HTTPException(
                status.HTTP_404_NOT_FOUND,
                "Not enough measurements at this time of day to draw a surface.",
            )
        return {"band": band, "run_id": run.id, "provenance": "crowd", **r}

    _cache(response)
    return cached_json(response, _key(f"surface:{band}", run), build)


@router.get("/cities/{city_id}/bands")
def bands(city_id: str, db: DB) -> dict[str, Any]:
    city = city_or_404(city_id)
    run = current_run(db, city.id)
    available = set(run.metrics.get("bands", []))
    return {"bands": [{"band": b, "available": b in available} for b in BANDS]}


@router.get("/cities/{city_id}/hotspots")
def hotspots(city_id: str, db: DB, response: Response) -> Response:
    city = city_or_404(city_id)
    run = current_run(db, city.id)
    _cache(response)
    return cached_json(response, _key("hotspots", run), lambda: _hotspots(db, run))


def _hotspots(db: Session, run: PipelineRun) -> dict[str, Any]:
    rows = (
        db.execute(
            text("""
        SELECT h.id, h.rank, h.label, h.zone_class AS zone, h.laeq_day, h.laeq_night, h.exceed_day, h.exceed_night,
               h.n_cells, h.n_tracks, h.sensitive_sites, h.persistence, h.score, 'crowd' AS provenance,
               ST_AsGeoJSON(h.geom, 6) AS geometry
        FROM hotspot h WHERE h.run_id = :r ORDER BY h.rank"""),
            {"r": run.id},
        )
        .mappings()
        .all()
    )
    return _fc(list(rows))


@router.get("/cities/{city_id}/cells")
def cells(city_id: str, db: DB, response: Response) -> Response:
    city = city_or_404(city_id)
    run = current_run(db, city.id)
    _cache(response)
    return cached_json(response, _key("cells", run), lambda: _cells(db, run))


def _cells(db: Session, run: PipelineRun) -> dict[str, Any]:
    rows = (
        db.execute(
            text("""
        SELECT cell_key AS key, zone_class AS zone, zone_basis, laeq_day, laeq_night, variability_db,
               n_tracks, hotspot_id, 'crowd' AS provenance, ST_AsGeoJSON(geom, 6) AS geometry
        FROM grid_cell WHERE run_id = :r AND publishable"""),
            {"r": run.id},
        )
        .mappings()
        .all()
    )
    return _fc(list(rows))


@router.get("/stations")
def stations(db: DB, response: Response, city: str | None = None) -> dict[str, Any]:
    _cache(response)
    rows = (
        db.execute(
            text("""
        SELECT s.id, s.city_name AS city, s.name, s.zone_class AS zone, s.location_note, 'official' AS provenance,
          jsonb_object_agg(r.year || '_' || r.period, r.leq_db) AS readings, ST_AsGeoJSON(s.geom, 5) AS geometry
        FROM station s JOIN station_reading r ON r.station_id = s.id
        WHERE s.geom IS NOT NULL AND (CAST(:city AS text) IS NULL OR s.city_name = :city)
        GROUP BY s.id ORDER BY s.city_name, s.name"""),
            {"city": CITIES[city].cpcb_name if city in CITIES else city},
        )
        .mappings()
        .all()
    )
    fc = _fc(list(rows))
    for f in fc["features"]:
        lim = LIMITS[ZoneClass(f["properties"]["zone"])]
        f["properties"]["limit_day"], f["properties"]["limit_night"] = lim.day, lim.night
    return fc


@router.get("/stations/unlocated")
def unlocated_stations(db: DB) -> list[dict[str, Any]]:
    rows = db.execute(
        text("SELECT city_name, name, zone_class, location_note FROM station WHERE geom IS NULL")
    ).mappings()
    return [dict(r) for r in rows]


@router.get("/cities/{city_id}/sensitive-alerts")
def sensitive_alerts(city_id: str, db: DB, response: Response) -> Response:
    """Schools, colleges, hospitals and courts that sit inside a hotspot or a cell over the silence limit."""
    city = city_or_404(city_id)
    run = current_run(db, city.id)
    _cache(response)
    return cached_json(response, _key("sensitive", run), lambda: _sensitive(db, city, run))


def _sensitive(db: Session, city: CityDef, run: PipelineRun) -> dict[str, Any]:
    rows = (
        db.execute(
            text("""
        SELECT DISTINCT ON (p.id) p.id, p.kind, p.name, h.id AS hotspot_id, h.rank AS hotspot_rank, h.label AS hotspot_label,
               c.laeq_day, c.laeq_night, ST_AsGeoJSON(p.geom, 6) AS geometry,
               GREATEST(COALESCE(c.laeq_night - 40, h.exceed_night), COALESCE(c.laeq_day - 50, h.exceed_day)) AS exceeds_by
        FROM poi p
        LEFT JOIN hotspot h ON h.run_id = :r AND ST_Intersects(h.geom, p.geom)
        LEFT JOIN grid_cell c ON c.run_id = :r AND c.publishable AND ST_Intersects(c.geom, p.geom)
        WHERE p.city_id = :c AND p.is_sensitive
          AND (h.id IS NOT NULL OR c.laeq_night > 40 OR c.laeq_day > 50)
        ORDER BY p.id, h.rank NULLS LAST"""),
            {"r": run.id, "c": city.id},
        )
        .mappings()
        .all()
    )
    fc = _fc(list(rows))
    fc["features"].sort(key=lambda f: -(f["properties"]["exceeds_by"] or 0))
    return fc


# What each database dataset feeds, for grouping on the Data page (additive fields).
DB_SOURCE_KIND = {
    "noisecapture-india": "noise",
    "cpcb-nanmn-2019-2020": "noise",
    "cpcb-nanmn-2015": "noise",
    "cpcb-nanmn-2011-2014": "noise",
    "decibreath-contributions": "noise",
    "kspcb-stations-2019-2021": "noise",
    "barcelona-xarxasoroll": "noise",
    "sonyc": "noise",
    "nyc-311-noise": "validation",
    "osm-overpass": "base",
}
DB_SOURCE_COVERAGE = {
    "cpcb-nanmn-2019-2020": "70 stations in 7 cities: Bengaluru, Chennai, Delhi, Hyderabad, "
    "Kolkata, Lucknow, Mumbai",
    "cpcb-nanmn-2015": "7 metropolitan cities",
    "cpcb-nanmn-2011-2014": "7 metropolitan cities",
    "decibreath-contributions": "Wherever people record; only aggregates are published",
    "osm-overpass": "Chennai and Bengaluru (land use, roads, schools, hospitals, courts)",
}
DB_SOURCE_UPDATES = {
    "cpcb-nanmn-2019-2020": "Annual figures; latest published year 2020",
    "cpcb-nanmn-2015": "One year (2015)",
    "cpcb-nanmn-2011-2014": "Annual, 2011–2014",
    "noisecapture-india": "Export re-read when we rebuild the India data",
    "decibreath-contributions": "Continuous",
    "osm-overpass": "Read when a city model is rebuilt",
}
# Links that do not open anything useful for a reader.
DB_SOURCE_URL_OVERRIDE: dict[str, str | None] = {"decibreath-contributions": None}
STATUS_ORDER = {
    "live": 0,
    "verified": 1,
    "degraded": 2,
    "stale": 3,
    "warming-up": 4,
    "error": 5,
    "not-configured": 6,
    "reference": 7,
    "in-use": 8,
    "validation-only": 9,
    "unavailable": 10,
}


def _india_noise_coverage() -> str | None:
    """Coverage of the NoiseCapture India layer, from the committed artifacts (no database)."""
    from decibreath.api.routes.places import get_store

    try:
        places = get_store().places
    except HTTPException:
        return None
    states = {p["state"] for p in places}
    cells = sum(int(p["stats"].get("publishable_cells") or 0) for p in places)
    return (
        f"{len(places)} places in {len(states)} states and union territories; "
        f"{cells} measured 150 m squares"
    )


def _db_sources(db: Session) -> list[dict[str, Any]]:
    out = []
    noise_coverage = _india_noise_coverage()
    for s in db.scalars(select(DataSource).order_by(DataSource.id)).all():
        row: dict[str, Any] = {
            k: getattr(s, k)
            for k in (
                "id",
                "name",
                "publisher",
                "url",
                "licence",
                "licence_url",
                "provenance",
                "status",
                "notes",
                "retrieved_at",
                "record_count",
            )
        }
        if s.id in DB_SOURCE_URL_OVERRIDE:
            row["url"] = DB_SOURCE_URL_OVERRIDE[s.id]
        row["kind"] = DB_SOURCE_KIND.get(s.id, "noise")
        row["coverage"] = (
            noise_coverage if s.id == "noisecapture-india" else DB_SOURCE_COVERAGE.get(s.id)
        )
        row["updates"] = DB_SOURCE_UPDATES.get(s.id)
        out.append(row)
    return out


@router.get("/sources")
def sources(db: DB, air: AirSvc, response: Response) -> list[dict[str, Any]]:
    """Every dataset, standard and service the app uses, with licence, link and status.

    Database datasets (noise) come first in the contract's original shape; air entries carry
    their live state from the air service. Added fields: kind, coverage, updates, live."""
    public_cache(response, max_age=300, swr=600)
    rows = _db_sources(db) + air_entries(air) + static_entries()
    rows.sort(key=lambda r: (STATUS_ORDER.get(str(r["status"]), 99), str(r["id"])))
    return rows


@router.get("/legal")
def legal(response: Response) -> dict[str, Any]:
    _cache(response, 86400)
    return {
        "instrument": "Noise Pollution (Regulation and Control) Rules, 2000 — Schedule",
        "day": "06:00–22:00",
        "night": "22:00–06:00",
        "unit": "Leq dB(A)",
        "limits": {z.value: {"day": lim.day, "night": lim.night} for z, lim in LIMITS.items()},
        "silence_zone": "Not less than 100 m around hospitals, educational institutions and courts "
        "(and religious places / areas declared by the competent authority).",
        "cpcb_cities": list(CPCB_CITIES),
        # Additive: air standards and the AQI table, next to the noise limits.
        "air": {"naaqs": standards.naaqs(), "naqi": standards.naqi_table()},
    }
