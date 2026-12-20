"""Raw pulls → versioned snapshots in data/snapshots (committed, so every number is auditable).

    decibreath fetch            # all sources
    decibreath fetch --only osm

Snapshots, not live calls, feed the database. That keeps the app reproducible and keeps us
from hammering volunteer-run public services.
"""

import csv
import gzip
import hashlib
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from decibreath.cities import CITIES
from decibreath.config import get_settings
from decibreath.ingest import cpcb, noisecapture, nyc311, osm
from decibreath.ingest.http import download
from decibreath.services import geocode

# Hand-written queries for station names that Nominatim cannot resolve as printed.
# Locations are approximate: CPCB does not publish station coordinates.
STATION_QUERIES: dict[tuple[str, str], str] = {
    ("Chennai", "Eye Hospital"): "Regional Institute of Ophthalmology, Egmore, Chennai",
    ("Chennai", "T.Nagar"): "Thyagaraya Nagar, Chennai",
    ("Chennai", "Guindy"): "Guindy Industrial Estate, Chennai",
    ("Chennai", "Pallikarnai"): "Pallikaranai, Chennai",
    ("Chennai", "Anna Nagar"): "Anna Nagar, Chennai",
    ("Chennai", "Sowcarpet"): "Sowcarpet, Chennai",
    ("Bengaluru", "ParisarBhawan"): "Brigade Road, Bengaluru",
    ("Bengaluru", "Peeniya"): "Peenya Industrial Area, Bengaluru",
    ("Bengaluru", "NisargaBhawan"): "Shivanagar, Rajajinagar, Bengaluru",
    ("Bengaluru", "Marathali"): "Marathahalli, Bengaluru",
    ("Bengaluru", "BTM"): "BTM Layout, Bengaluru",
    ("Bengaluru", "Yeshwantpur"): "Yeswanthpur, Bengaluru",
    ("Bengaluru", "R.V.C.E."): "R V College of Engineering, Bengaluru",
    ("Bengaluru", "Whitefield"): "Whitefield, Bengaluru",
    ("Bengaluru", "Dolmur"): "Domlur, Bengaluru",
    ("Bengaluru", "Nihmans"): "NIMHANS, Bengaluru",
    ("Delhi", "CPCB HQ."): "Vishwas Nagar, Shahdara, Delhi",
    ("Delhi", "DCE"): "Delhi Technological University, Delhi",
    ("Delhi", "NSIT"): "Netaji Subhas University of Technology, Dwarka, Delhi",
    ("Delhi", "AnandVihar"): "Anand Vihar, Delhi",
    ("Delhi", "MandirMarg"): "Mandir Marg, New Delhi",
    ("Hyderabad", "Zoo"): "Nehru Zoological Park, Hyderabad",
    ("Hyderabad", "Jublee Hills"): "Jubilee Hills, Hyderabad",
    ("Hyderabad", "Gaddapothram"): "Gaddapotharam, Telangana",
    ("Kolkata", "Head Quarter"): "Bidhannagar, Kolkata",
    ("Kolkata", "Patauli"): "Patuli, Kolkata",
    ("Kolkata", "Gole Park"): "Gol Park, Kolkata",
    ("Kolkata", "Birati N."): "Birati, Kolkata",
    ("Kolkata", "RG Kar"): "R G Kar Medical College and Hospital",
    ("Kolkata", "SSKM Hospital"): "SSKM Hospital, Kolkata",
    ("Lucknow", "P.G.I."): "Raebareli Road, Lucknow",
    ("Lucknow", "HajratGunj"): "Hazratganj, Lucknow",
    ("Lucknow", "IT College"): "Isabella Thoburn College, Lucknow",
    ("Lucknow", "CSS Airport"): "Chaudhary Charan Singh International Airport, Lucknow",
    ("Lucknow", "RSC Aliganj"): "Aliganj, Lucknow",
    ("Lucknow", "UPPCB HQ."): "Gomti Nagar, Lucknow",
    ("Mumbai", "Vashi Hospital"): "Vashi, Navi Mumbai",
    ("Mumbai", "Ashp"): "Asiatic Society, Fort, Mumbai",
    ("Mumbai", "MPCB, Head Qarter"): "Sion, Mumbai",
    ("Mumbai", "M&M Kandivali"): "Kandivali East, Mumbai",
    ("Mumbai", "CST"): "Chhatrapati Shivaji Maharaj Terminus, Mumbai",
    ("Mumbai", "L&T Powai"): "Powai, Mumbai",
    ("Mumbai", "PepsicoChembur"): "Chembur, Mumbai",
    ("Mumbai", "Thane"): "Thane railway station",
}


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_geojson(path: Path, features: list[dict[str, Any]]) -> None:
    path.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, separators=(",", ":")),
        encoding="utf-8",
    )


def build_cpcb(raw_dir: Path, snap: Path) -> dict[str, Any]:
    paths = cpcb.fetch_all(raw_dir)
    base = cpcb.parse_records(json.loads(paths["cpcb-nanmn-2019-2020"].read_text("utf-8")))
    unmatched = cpcb.merge_years(
        base,
        cpcb.parse_records(
            json.loads(paths["cpcb-nanmn-2015"].read_text("utf-8")), single_year=2015
        ),
    )
    unmatched += cpcb.merge_years(
        base, cpcb.parse_records(json.loads(paths["cpcb-nanmn-2011-2014"].read_text("utf-8")))
    )

    stations_csv = snap / "cpcb_stations.csv"
    readings_csv = snap / "cpcb_readings.csv"
    with (
        stations_csv.open("w", newline="", encoding="utf-8") as fs,
        readings_csv.open("w", newline="", encoding="utf-8") as fr,
    ):
        ws, wr = csv.writer(fs), csv.writer(fr)
        ws.writerow(
            [
                "city",
                "station",
                "zone",
                "limit_day",
                "limit_night",
                "lat",
                "lon",
                "geocode_query",
                "geocode_label",
            ]
        )
        wr.writerow(["city", "station", "year", "period", "leq_db"])
        for row in base:
            query = STATION_QUERIES.get((row.city, row.name), f"{row.name}, {row.city}")
            places = geocode.search(query, limit=1, timeout=20)
            lat, lon, label = (
                (places[0].lat, places[0].lon, places[0].label) if places else ("", "", "")
            )
            ws.writerow(
                [
                    row.city,
                    row.name,
                    row.zone.value,
                    row.limit_day,
                    row.limit_night,
                    lat,
                    lon,
                    query,
                    label,
                ]
            )
            for (year, period), leq in sorted(row.values.items()):
                wr.writerow([row.city, row.name, year, period, leq])
    return {
        "stations": len(base),
        "unmatched_older_rows": unmatched,
        "files": {p.name: _sha256(p) for p in (stations_csv, readings_csv)},
    }


def build_noisecapture(raw_dir: Path, snap: Path) -> dict[str, Any]:
    zip_path = download(noisecapture.EXPORT_URL, raw_dir / "noisecapture" / "India.zip")
    out: dict[str, Any] = {}
    for city in CITIES.values():
        df, report = noisecapture.clean(noisecapture.read_city(zip_path, city))
        dest = snap / f"noisecapture_{city.id}.csv.gz"
        with gzip.open(dest, "wt", encoding="utf-8", newline="") as fh:
            df.to_csv(fh, index=False)
        out[city.id] = {**report.__dict__, "sha256": _sha256(dest)}
    return out


def build_osm(_raw_dir: Path, snap: Path) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for city in CITIES.values():
        counts = {}
        for layer, fn in (
            ("pois", osm.fetch_pois),
            ("roads", osm.fetch_roads),
            ("landuse", osm.fetch_landuse),
        ):
            dest = snap / f"osm_{city.id}_{layer}.geojson"
            if not (dest.exists() and time.time() - dest.stat().st_mtime < 24 * 3600):
                _write_geojson(dest, fn(city))
            counts[layer] = len(json.loads(dest.read_text("utf-8"))["features"])
        out[city.id] = counts
    return out


def build_nyc311(_raw_dir: Path, snap: Path) -> dict[str, Any]:
    rows = nyc311.fetch_sample()
    dest = snap / "nyc311_noise_sample.csv.gz"
    nyc311.write(rows, dest)
    return {"rows": len(rows), "window": nyc311.WINDOW, "sha256": _sha256(dest)}


BUILDERS = {
    "cpcb": build_cpcb,
    "noisecapture": build_noisecapture,
    "osm": build_osm,
    "nyc311": build_nyc311,
}


def run(only: list[str] | None = None) -> dict[str, Any]:
    settings = get_settings()
    snap = settings.snapshot_dir
    snap.mkdir(parents=True, exist_ok=True)
    manifest_path = snap / "manifest.json"
    manifest: dict[str, Any] = (
        json.loads(manifest_path.read_text("utf-8")) if manifest_path.exists() else {}
    )
    for name, builder in BUILDERS.items():
        if only and name not in only:
            continue
        result = builder(settings.raw_dir, snap)
        manifest[name] = {"retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"), **result}
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest
