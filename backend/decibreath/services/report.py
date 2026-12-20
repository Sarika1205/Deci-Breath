"""The address report: what is it like here, by day and by night, how sure are we, and why.

Two kinds, one response shape for the shared parts:

* ``city``: inside a modelled city (Chennai, Bengaluru): the noise model by day and night,
  the legal zone and its limit, roads, sources, sensitive sites and the CPCB noise station.
* ``india``: anywhere else in India: measured phone cells within 300 m and the coverage of the
  surrounding place (from the committed India registry), modelled air now and its forecast,
  and an explicit list of what we don't know. The land-use zone is unknown there, so no
  legal-limit verdict is ever given; the limits are listed for reference only.

Both kinds carry ``measured_noise`` and ``air`` so a city report whose model is masked at a
point still shows whatever was measured nearby.
"""

from typing import Any, Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from decibreath.cities import CityDef
from decibreath.legal import LIMITS, SILENCE_BUFFER_M, ZoneClass
from decibreath.ml.raster import MASK_STD_DB, sample_raster
from decibreath.services.runs import current_run, point_wkt, surface, within_m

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


ZoneBasis = Literal["silence", "osm", "assumed"]


def zone_at(
    db: Session, city_id: str, lon: float, lat: float
) -> tuple[ZoneClass, str, ZoneBasis, str | None]:
    """Legal zone at a point: (zone, English basis, basis code, name of the sensitive site)."""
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
        name = sens[0]["name"] or sens[0]["kind"]
        return (
            ZoneClass.silence,
            f"Within 100 m of {name} (silence zone)",
            "silence",
            sens[0]["name"],
        )
    row = db.execute(
        text(
            "SELECT zone_class FROM landuse WHERE city_id = :c AND ST_Contains(geom, ST_GeomFromEWKT(:p)) "
            "ORDER BY CASE zone_class WHEN 'industrial' THEN 0 WHEN 'commercial' THEN 1 ELSE 2 END LIMIT 1"
        ),
        {"c": city_id, "p": point_wkt(lon, lat)},
    ).scalar()
    if row:
        return ZoneClass(row), "OpenStreetMap land use", "osm", None
    return ZoneClass.residential, "Assumed residential (no land-use data here)", "assumed", None


def build(db: Session, city: CityDef, lon: float, lat: float) -> dict[str, Any]:
    run = current_run(db, city.id)
    zone, zone_basis, basis_code, basis_name = zone_at(db, city.id, lon, lat)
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
        "kind": "city",
        "city": city.id,
        "point": {"lat": lat, "lon": lon},
        "zone": {
            "class": zone.value,
            "basis": zone_basis,
            "basis_code": basis_code,
            "basis_name": basis_name,
            "known": basis_code != "assumed",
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


# --------------------------------------------------------------------------- India-wide parts
# Pure functions over plain dicts, so they are testable without a database or network.

NoiseStatus = Literal["ok", "unavailable"]
AirStatus = Literal["ok", "warming_up", "unavailable"]
BEST_HOURS = 3


def limits_reference() -> list[dict[str, Any]]:
    """The legal limits for every zone, for reference where the zone itself is unknown."""
    return [
        {"zone": z.value, "day": LIMITS[z].day, "night": LIMITS[z].night}
        for z in (
            ZoneClass.industrial,
            ZoneClass.commercial,
            ZoneClass.residential,
            ZoneClass.silence,
        )
    ]


def place_summary(place: dict[str, Any] | None) -> dict[str, Any] | None:
    """The nearest registry place with measurements, trimmed to what the report shows.

    `distance_m` is how far its nearest measurement is from the point (None if unknown)."""
    if not place:
        return None
    stats = place.get("stats") or {}
    match = place.get("match") or {}
    return {
        "id": place["id"],
        "name": place["name"],
        "name_local": place.get("name_local"),
        "state": place.get("state"),
        "tier": place.get("tier"),
        "tracks": int(stats.get("tracks") or 0),
        "cells": int(stats.get("publishable_cells") or stats.get("cells") or 0),
        "date_range": stats.get("date_range"),
        "distance_m": match.get("distance_m"),
    }


def _num(v: Any) -> float | None:
    return None if v is None else round(float(v), 1)


def measured_noise(
    place: dict[str, Any] | None,
    cells: list[dict[str, Any]],
    *,
    status: NoiseStatus = "ok",
    attribution: str | None = None,
) -> dict[str, Any]:
    """Phone-measured 150 m cells within 300 m, with a summary. Levels only, never a verdict."""
    out_cells = [
        {
            "lat": c["lat"],
            "lon": c["lon"],
            "distance_m": round(float(c["distance_m"])),
            "laeq_day": _num(c.get("laeq_day")),
            "laeq_night": _num(c.get("laeq_night")),
            "recordings": int(c.get("n_tracks_day") or 0) + int(c.get("n_tracks_night") or 0),
        }
        for c in cells
    ]

    def span(key: str) -> dict[str, float] | None:
        vals = [c[key] for c in out_cells if c[key] is not None]
        return {"min": min(vals), "max": max(vals)} if vals else None

    return {
        "status": status,
        "radius_m": 300,
        "provenance": "crowd",
        "basis": "measured",
        "cells": out_cells,
        "nearest_m": out_cells[0]["distance_m"] if out_cells else None,
        "day": span("laeq_day"),
        "night": span("laeq_night"),
        "place": place_summary(place),
        "attribution": attribution,
    }


def _hour(f: dict[str, Any]) -> dict[str, Any]:
    return {"hour": f["hour"], "naqi": f["naqi"], "category": f.get("category")}


def forecast_summary(forecast: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Lowest, highest and best hours of a forecast (hours without a value are skipped)."""
    valid = [(i, f) for i, f in enumerate(forecast) if isinstance(f.get("naqi"), int | float)]
    if not valid:
        return None
    low = min(valid, key=lambda t: (t[1]["naqi"], t[0]))[1]
    high = max(valid, key=lambda t: (t[1]["naqi"], -t[0]))[1]
    best = sorted(sorted(valid, key=lambda t: (t[1]["naqi"], t[0]))[:BEST_HOURS])
    return {
        "hours": len(forecast),
        "from": forecast[0]["hour"],
        "to": forecast[-1]["hour"],
        "lowest": _hour(low),
        "highest": _hour(high),
        "best": [_hour(f) for _, f in best],
    }


def air_section(payload: dict[str, Any] | None, *, status: AirStatus = "ok") -> dict[str, Any]:
    """Modelled air now, the forecast and (if configured) the nearest CPCB station.

    The station's values are CPCB's per-pollutant sub-indices as published; they are kept apart
    from the modelled index and are never presented as our AQI.
    """
    if payload is None or status != "ok":
        return {"status": "unavailable" if status == "ok" else status}
    modelled = payload.get("modelled")
    forecast = list(payload.get("forecast") or [])
    return {
        "status": "ok",
        "modelled": None
        if modelled is None
        else {
            "naqi": modelled.get("naqi"),
            "category": modelled.get("category"),
            "prominent": modelled.get("prominent"),
            "pollutants": modelled.get("pollutants"),
            "units": modelled.get("units"),
            "hour": modelled.get("hour"),
            "grid_point": modelled.get("grid_point"),
            "distance_km": modelled.get("distance_km"),
            "provenance": "modelled",
        },
        "forecast": [_hour(f) for f in forecast],
        "forecast_summary": forecast_summary(forecast),
        "measured": payload.get("measured"),
        "advice": payload.get("advice"),
        "generated_at": payload.get("generated_at"),
        "stale": bool(payload.get("stale")),
        "service_status": payload.get("status"),
        "attribution": payload.get("attribution"),
    }


def unknowns(
    *, kind: Literal["city", "india"], noise: dict[str, Any], air: dict[str, Any]
) -> list[str]:
    """Codes for what this report cannot tell (the frontend words each one)."""
    out: list[str] = []
    if kind == "india":
        out += ["zone_unknown", "no_noise_model"]
    if noise["status"] != "ok":
        out.append("noise_unavailable")
    elif not noise["cells"]:
        out.append("no_measured_cells")
    elif noise["place"] and noise["place"]["tier"] == "sparse":
        out.append("thin_coverage")
    if air["status"] == "ok":
        out.append("air_modelled")
        if air.get("measured") is None:
            out.append("no_air_station")
    else:
        out.append("air_unavailable")
    out.append("phones_uncalibrated")
    return out


def india(
    lon: float,
    lat: float,
    *,
    noise: dict[str, Any],
    air: dict[str, Any],
    city_note: str | None = None,
) -> dict[str, Any]:
    """The report for a point outside the modelled cities (or a city whose model is not ready)."""
    return {
        "kind": "india",
        "city": None,
        "point": {"lat": lat, "lon": lon},
        "city_note": city_note,
        "zone": {"class": "unknown", "known": False, "limits_reference": limits_reference()},
        "measured_noise": noise,
        "air": air,
        "unknowns": unknowns(kind="india", noise=noise, air=air),
    }


def with_extras(
    city_report: dict[str, Any], *, noise: dict[str, Any], air: dict[str, Any]
) -> dict[str, Any]:
    """A city report plus the India-wide parts (measured cells, air) and its unknowns."""
    extra_unknowns = unknowns(kind="city", noise=noise, air=air)
    zone = city_report["zone"]
    if not zone.get("known", True):
        extra_unknowns.insert(0, "zone_assumed")
    if city_report["night"]["level_db"] is None and city_report["day"]["level_db"] is None:
        extra_unknowns.insert(0, "model_masked")
    return {
        **city_report,
        "zone": {**zone, "limits_reference": limits_reference()},
        "measured_noise": noise,
        "air": air,
        "unknowns": extra_unknowns,
    }
