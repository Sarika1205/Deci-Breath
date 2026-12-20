"""data/snapshots → PostGIS. Idempotent: each load replaces the reference tables it owns."""

import csv
import json
import logging
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from decibreath.cities import CITIES
from decibreath.config import get_settings
from decibreath.db import new_session
from decibreath.ingest.sources import SOURCES
from decibreath.legal import ZoneClass, period_of
from decibreath.models import (
    City,
    DataSource,
    LandUse,
    Measurement,
    PipelineRun,
    Poi,
    Road,
    Station,
    StationReading,
)

log = logging.getLogger(__name__)


def _bbox_wkt(b: tuple[float, float, float, float]) -> str:
    w, s, e, n = b
    return f"SRID=4326;POLYGON(({w} {s},{e} {s},{e} {n},{w} {n},{w} {s}))"


def load_sources(db: Session, manifest: dict[str, Any]) -> None:
    retrieved = {
        "cpcb-nanmn-2019-2020": manifest.get("cpcb", {}).get("retrieved_at"),
        "cpcb-nanmn-2015": manifest.get("cpcb", {}).get("retrieved_at"),
        "cpcb-nanmn-2011-2014": manifest.get("cpcb", {}).get("retrieved_at"),
        "noisecapture-india": manifest.get("noisecapture", {}).get("retrieved_at"),
        "osm-overpass": manifest.get("osm", {}).get("retrieved_at"),
        "nyc-311-noise": manifest.get("nyc311", {}).get("retrieved_at"),
    }
    for s in SOURCES:
        when = retrieved.get(s.id)
        db.merge(
            DataSource(
                id=s.id,
                name=s.name,
                publisher=s.publisher,
                url=s.url,
                licence=s.licence,
                licence_url=s.licence_url,
                provenance=s.provenance,
                status=s.status,
                notes=s.notes,
                retrieved_at=datetime.fromisoformat(when) if when else None,
            )
        )


def load_cities(db: Session) -> None:
    for c in CITIES.values():
        db.merge(
            City(
                id=c.id,
                name=c.name,
                name_ta=c.name_ta,
                state=c.state,
                bbox=_bbox_wkt(c.bbox),
                utm_epsg=c.utm_epsg,
                is_modelled=True,
            )
        )


def load_stations(db: Session, snap: Path) -> int:
    db.execute(delete(StationReading))
    db.execute(delete(Station))
    city_by_cpcb = {c.cpcb_name: c.id for c in CITIES.values()}
    ids: dict[tuple[str, str], int] = {}
    with (snap / "cpcb_stations.csv").open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            has_loc = bool(row["lat"])
            st = Station(
                city_name=row["city"],
                city_id=city_by_cpcb.get(row["city"]),
                name=row["station"],
                zone_class=ZoneClass(row["zone"]),
                geom=f"SRID=4326;POINT({row['lon']} {row['lat']})" if has_loc else None,
                location_note=(
                    f"Approximate — geocoded from the published station name ({row['geocode_query']})."
                    if has_loc
                    else "Location not published by CPCB and could not be geocoded."
                ),
                source_id="cpcb-nanmn-2019-2020",
            )
            db.add(st)
            db.flush()
            ids[(row["city"], row["station"])] = st.id
    source_for_year = {
        2019: "cpcb-nanmn-2019-2020",
        2020: "cpcb-nanmn-2019-2020",
        2015: "cpcb-nanmn-2015",
    }
    with (snap / "cpcb_readings.csv").open(encoding="utf-8") as fh:
        for row in csv.DictReader(fh):
            year = int(row["year"])
            db.add(
                StationReading(
                    station_id=ids[(row["city"], row["station"])],
                    year=year,
                    period=row["period"],
                    leq_db=float(row["leq_db"]),
                    source_id=source_for_year.get(year, "cpcb-nanmn-2011-2014"),
                )
            )
    return len(ids)


def load_noisecapture(db: Session, snap: Path) -> dict[str, int]:
    db.execute(delete(Measurement).where(Measurement.source_id == "noisecapture-india"))
    counts: dict[str, int] = {}
    conn = db.connection()
    for city in CITIES.values():
        path = snap / f"noisecapture_{city.id}.csv.gz"
        df = pd.read_csv(path, dtype={"track": str})
        ts = pd.to_datetime(df["time"], format="ISO8601")
        rows = [
            {
                "city": city.id,
                "lon": r.lon,
                "lat": r.lat,
                "t": t.to_pydatetime(),
                "db": float(r.laeq),
                "period": period_of(t.to_pydatetime()),
                "track": r.track,
                "acc": float(r.accuracy),
            }
            for r, t in zip(df.itertuples(index=False), ts, strict=True)
        ]
        conn.execute(
            text(
                "INSERT INTO measurement (city_id, geom, measured_at, laeq_db, period, provenance, "
                "source_id, track_ref, accuracy_m, confidence, calibration_offset_db) VALUES "
                "(:city, ST_SetSRID(ST_MakePoint(:lon, :lat), 4326), :t, :db, :period, 'crowd', "
                "'noisecapture-india', :track, :acc, 0.5, 0)"
            ),
            rows,
        )
        counts[city.id] = len(rows)
    return counts


def load_osm(db: Session, snap: Path) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for city in CITIES.values():
        for model in (Poi, Road, LandUse):
            db.execute(delete(model).where(model.city_id == city.id))
        counts = {"pois": 0, "roads": 0, "landuse": 0}
        for layer in counts:
            path = snap / f"osm_{city.id}_{layer}.geojson"
            if not path.exists():
                log.warning("missing %s", path.name)
                continue
            for f in json.loads(path.read_text("utf-8"))["features"]:
                geom = "SRID=4326;" + _to_wkt(f["geometry"])
                p = f["properties"]
                if layer == "pois":
                    db.add(
                        Poi(
                            city_id=city.id,
                            osm_ref=p["osm"],
                            kind=p["kind"],
                            name=p["name"],
                            is_sensitive=p["sensitive"],
                            geom=geom,
                        )
                    )
                elif layer == "roads":
                    db.add(
                        Road(
                            city_id=city.id,
                            osm_ref=p["osm"],
                            highway=p["highway"],
                            name=p["name"],
                            geom=geom,
                        )
                    )
                else:
                    db.add(
                        LandUse(
                            city_id=city.id,
                            osm_ref=p["osm"],
                            zone_class=ZoneClass(p["zone"]),
                            geom=geom,
                        )
                    )
                counts[layer] += 1
        out[city.id] = counts
    return out


def _to_wkt(geometry: dict[str, Any]) -> str:
    from shapely.geometry import shape

    return shape(geometry).wkt


def load_all() -> dict[str, Any]:
    snap = get_settings().snapshot_dir
    manifest = json.loads((snap / "manifest.json").read_text("utf-8"))
    with new_session() as db:
        load_sources(db, manifest)
        load_cities(db)
        db.flush()
        result: dict[str, Any] = {
            "stations": load_stations(db, snap),
            "measurements": load_noisecapture(db, snap),
            "osm": load_osm(db, snap),
        }
        cpcb_src = db.get(DataSource, "cpcb-nanmn-2019-2020")
        if cpcb_src:
            cpcb_src.record_count = result["stations"]
        nc = db.get(DataSource, "noisecapture-india")
        if nc:
            nc.record_count = sum(result["measurements"].values())
        db.commit()
    result["loaded_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    return result


def cities_without_model(db: Session) -> list[str]:
    """Modelled cities that have no current pipeline run (their map and report answer 503)."""
    built = set(db.scalars(select(PipelineRun.city_id).where(PipelineRun.is_current)))
    return [c for c in CITIES if c not in built]


def bootstrap() -> None:
    """First-start convenience for `docker compose up`: load data and build missing models.

    Checked per city: if one city's build failed or was killed (out of memory on a small host),
    the next start builds that city again instead of seeing "a model exists" and stopping.
    """
    from decibreath.auth.users import ensure_bootstrap_admin
    from decibreath.ml.pipeline import run_all

    with new_session() as db:
        has_data = db.scalar(select(DataSource.id).limit(1)) is not None
        missing = cities_without_model(db)
    if not has_data:
        log.info("loading snapshots: %s", load_all())
    failed: list[str] = []
    for city in missing:
        try:
            log.info("running pipeline: %s", run_all(city))
        except Exception:  # one city must not stop the others; retried at the next start
            log.exception("pipeline for %s failed", city)
            failed.append(city)
    ensure_bootstrap_admin()
    if failed:
        raise RuntimeError(f"pipeline failed for {', '.join(failed)}; retried at the next start")
