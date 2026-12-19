"""The address report: what is it like here, by day and by night, how sure are we, and why."""

from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from maunam.cities import CityDef
from maunam.legal import LIMITS, SILENCE_BUFFER_M, ZoneClass
from maunam.ml.interpolate import MASK_STD_DB, sample_raster
from maunam.services.runs import current_run, point_wkt, surface, within_m

Confidence = Literal["high", "medium", "low", "insufficient"]

SOURCE_KINDS = {
    "market",
    "mall",
    "bus_station",
    "rail_station",
    "nightlife",
    "construction",
    "industrial_works",
    "place_of_worship",
}
ROAD_WEIGHT = {"motorway": 5, "trunk": 4, "primary": 3, "secondary": 2, "tertiary": 1}


def confidence(std_db: float | None, n_tracks_nearby: int) -> Confidence:
    if std_db is None or std_db > MASK_STD_DB:
        return "insufficient"
    if std_db <= 2.5 and n_tracks_nearby >= 5:
        return "high"
    if std_db <= 3.5 and n_tracks_nearby >= 2:
        return "medium"
    return "low"


def zone_at(db: Session, city_id: str, lon: float, lat: float) -> tuple[ZoneClass, str]:
    sens = within_m(
        db,
        "poi",
        lon,
        lat,
        SILENCE_BUFFER_M,
        "AND city_id = :c AND is_sensitive",
        {"c": city_id},
        limit=1,
    )
    if sens:
        return (
            ZoneClass.silence,
            f"Within 100 m of {sens[0]['name'] or sens[0]['kind']} (silence zone)",
        )
    row = db.execute(
        text(
            "SELECT zone_class FROM landuse WHERE city_id = :c AND ST_Contains(geom, ST_GeomFromEWKT(:p)) "
            "ORDER BY CASE zone_class WHEN 'industrial' THEN 0 WHEN 'commercial' THEN 1 ELSE 2 END LIMIT 1"
        ),
        {"c": city_id, "p": point_wkt(lon, lat)},
    ).scalar()
    if row:
        return ZoneClass(row), "OpenStreetMap land use"
    return ZoneClass.residential, "Assumed residential (no land-use data here)"


def build(db: Session, city: CityDef, lon: float, lat: float) -> dict[str, Any]:
    run = current_run(db, city.id)
    zone, zone_basis = zone_at(db, city.id, lon, lat)
    limit = LIMITS[zone]

    evidence = (
        db.execute(
            text(
                "SELECT count(DISTINCT COALESCE(track_ref, contributor_id::text)) AS tracks, count(*) AS samples, "
                "min(measured_at) AS first, max(measured_at) AS last FROM measurement "
                "WHERE city_id = :c AND ST_DWithin(geom::geography, ST_GeogFromText(:p), 300)"
            ),
            {"c": city.id, "p": point_wkt(lon, lat)},
        )
        .mappings()
        .one()
    )

    periods: dict[str, Any] = {}
    for period in ("day", "night"):
        r = surface(db, run.id, period)
        level, std = sample_raster(r, lon, lat) if r else (None, None)
        lim = limit.day if period == "day" else limit.night
        periods[period] = {
            "level_db": None if level is None else round(level, 1),
            "uncertainty_db": None if std is None else round(std, 1),
            "limit_db": lim,
            "exceeds_by_db": None if level is None else round(level - lim, 1),
            "confidence": confidence(std, int(evidence["tracks"] or 0)),
        }

    roads = within_m(db, "road", lon, lat, 250, "AND city_id = :c", {"c": city.id}, limit=40)
    seen: set[str] = set()
    road_out = []
    for rd in sorted(
        roads, key=lambda r: (-ROAD_WEIGHT.get(str(r["highway"]), 0), float(r["dist_m"]))
    ):
        key = str(rd["name"] or rd["highway"])
        if key in seen:
            continue
        seen.add(key)
        road_out.append(
            {"name": rd["name"], "class": rd["highway"], "distance_m": round(float(rd["dist_m"]))}
        )
    pois = within_m(db, "poi", lon, lat, 400, "AND city_id = :c", {"c": city.id}, limit=60)
    sources = [
        {"kind": p["kind"], "name": p["name"], "distance_m": round(float(p["dist_m"]))}
        for p in pois
        if p["kind"] in SOURCE_KINDS
    ][:8]
    sensitive = [
        {"kind": p["kind"], "name": p["name"], "distance_m": round(float(p["dist_m"]))}
        for p in pois
        if p["is_sensitive"]
    ][:6]

    hotspots = (
        db.execute(
            text(
                "SELECT id, rank, label, laeq_night, exceed_night, ST_Distance(geom::geography, ST_GeogFromText(:p)) AS d "
                "FROM hotspot WHERE run_id = :r AND ST_DWithin(geom::geography, ST_GeogFromText(:p), 1000) ORDER BY d LIMIT 3"
            ),
            {"r": run.id, "p": point_wkt(lon, lat)},
        )
        .mappings()
        .all()
    )

    stations = within_m(db, "station", lon, lat, 3000, "AND geom IS NOT NULL", limit=1)
    station = None
    if stations:
        st = stations[0]
        readings = (
            db.execute(
                text(
                    "SELECT year, period, leq_db FROM station_reading WHERE station_id = :s AND year = 2020"
                ),
                {"s": st["id"]},
            )
            .mappings()
            .all()
        )
        station = {
            "name": st["name"],
            "zone": st["zone_class"],
            "distance_m": round(float(st["dist_m"])),
            "readings_2020": {r["period"]: r["leq_db"] for r in readings},
            "location_note": st["location_note"],
            "provenance": "official",
        }

    return {
        "city": city.id,
        "point": {"lat": lat, "lon": lon},
        "zone": {
            "class": zone.value,
            "basis": zone_basis,
            "limits": {"day": limit.day, "night": limit.night},
        },
        "day": periods["day"],
        "night": periods["night"],
        "nearby_roads": road_out[:5],
        "nearby_sources": sources,
        "sensitive_sites": sensitive,
        "hotspots_nearby": [{**dict(h), "distance_m": round(float(h["d"]))} for h in hotspots],
        "official_station": station,
        "evidence": {
            "crowd_tracks_within_300m": int(evidence["tracks"] or 0),
            "samples_within_300m": int(evidence["samples"] or 0),
            "first": evidence["first"],
            "last": evidence["last"],
            "provenance": "crowd",
            "model_run": run.id,
        },
    }
