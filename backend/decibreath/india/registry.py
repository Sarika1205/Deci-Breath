"""India-wide noise registry: NoiseCapture India export → places, tiers and measured cells.

Reuses the city pipeline's rules so numbers stay comparable with Chennai and Bengaluru:
the cleaning in `decibreath.ingest.noisecapture.clean`, the 150 m UTM grid in `decibreath.ml.grid`
and the legal day/night split in `decibreath.legal`. A cell's level is the energetic Leq of
per-track Leqs (each phone track counts once), exactly as in `decibreath.ml.aggregate`.

Only numpy, pandas and pyproj are used here, so the registry builds without scikit-learn.
Every cell is a measurement aggregate; nothing in this module models or interpolates.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
import zipfile
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from decibreath.ingest import noisecapture
from decibreath.legal import DAY_START_HOUR, NIGHT_START_HOUR
from decibreath.ml.grid import MetricGrid

TZ = "Asia/Kolkata"
POINTS_SUFFIX = ".points.geojson"
MAX_ID_LEN = 32  # city.id is String(32) elsewhere in the schema
# Same rule as decibreath.ml.pipeline: a cell built only from Deci-Breath contributors ("c:" tracks)
# needs at least this many distinct contributors before it is published. NoiseCapture tracks
# are never contributor tracks, so every NoiseCapture cell passes. Kept in sync by a test.
MIN_PRIVATE_CONTRIBUTORS = 3
CELL_COLUMNS = ("lon", "lat", "laeq_day", "laeq_night", "n_tracks_day", "n_tracks_night")
PACKAGE_DIR = Path(__file__).resolve().parent


def load_rules(path: Path | None = None) -> dict[str, Any]:
    return dict(json.loads((path or PACKAGE_DIR / "rules.json").read_text("utf-8")))


def load_overrides(path: Path | None = None) -> dict[str, Any]:
    return dict(json.loads((path or PACKAGE_DIR / "overrides.json").read_text("utf-8")))


# ------------------------------------------------------------------------------- names, ids
def fold(text: str) -> str:
    """Case- and diacritic-insensitive form used for ids and search."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold()


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", fold(text)).strip("-")


def utm_epsg_for(lon: float, lat: float) -> int:
    zone = min(60, max(1, math.floor((lon + 180.0) / 6.0) + 1))
    return (32600 if lat >= 0 else 32700) + zone


@dataclass
class PlaceDef:
    id: str
    name: str
    state: str
    kind: str
    sources: list[str]
    name_local: str | None = None
    aliases: list[str] = field(default_factory=list)


def district_key(member: str) -> str:
    """'India_Tamil Nadu_Chennai.points.geojson' → 'Tamil Nadu_Chennai'."""
    stem = member.removesuffix(POINTS_SUFFIX)
    return stem.split("_", 1)[1] if stem.startswith("India_") else stem


def plan_places(district_keys: list[str], overrides: dict[str, Any]) -> list[PlaceDef]:
    """One place per district, except districts folded into a curated metro merge."""
    states: dict[str, str] = overrides.get("states", {})
    present = set(district_keys)
    merged: set[str] = set()
    places: list[PlaceDef] = []
    for m in overrides.get("merges", []):
        used = [d for d in m["districts"] if d in present]
        if not used:
            continue
        merged.update(used)
        places.append(
            PlaceDef(
                id=m["id"],
                name=m["name"],
                state=m["state"],
                kind="metro",
                sources=sorted(used),
                name_local=m.get("name_local"),
                aliases=list(m.get("aliases", [])),
            )
        )
    custom: dict[str, dict[str, Any]] = overrides.get("places", {})
    rest = sorted(d for d in present if d not in merged)
    base_slugs = Counter(slugify(d.split("_", 1)[1]) for d in rest)
    for key in rest:
        raw_state, district = key.split("_", 1)
        o = custom.get(key, {})
        slug = slugify(district)
        if base_slugs[slug] > 1:  # same district name in two states
            slug = f"{slug}-{slugify(raw_state)}"
        name = o.get("name", district)
        aliases = list(o.get("aliases", []))
        if district != name:
            aliases.insert(0, district)
        places.append(
            PlaceDef(
                id=o.get("id", slug),
                name=name,
                state=o.get("state", states.get(raw_state, raw_state)),
                kind=o.get("kind", "district"),
                sources=[key],
                name_local=o.get("name_local"),
                aliases=aliases,
            )
        )
    ids = [p.id for p in places]
    dupes = sorted(i for i, n in Counter(ids).items() if n > 1)
    bad = sorted(i for i in ids if len(i) > MAX_ID_LEN or not re.fullmatch(r"[a-z0-9-]+", i))
    if dupes or bad:
        raise ValueError(f"place ids must be unique slugs ≤ {MAX_ID_LEN}: dupes={dupes} bad={bad}")
    return sorted(places, key=lambda p: p.id)


# ---------------------------------------------------------------------------------- reading
def read_member(z: zipfile.ZipFile, member: str) -> tuple[pd.DataFrame, int]:
    """Point features of one district file → the columns `noisecapture.clean` expects.

    Returns the frame and the number of features without a usable point geometry."""
    data = json.loads(z.read(member))
    track: list[str] = []
    time: list[object] = []
    lat: list[object] = []
    lon: list[object] = []
    laeq: list[object] = []
    acc: list[object] = []
    speed: list[object] = []
    no_geom = 0
    for f in data.get("features", []):
        geom = f.get("geometry") or {}
        coords = geom.get("coordinates") if isinstance(geom, dict) else None
        if not isinstance(coords, list) or len(coords) < 2:
            no_geom += 1
            continue
        p = f.get("properties") or {}
        lon.append(coords[0])
        lat.append(coords[1])
        track.append(str(p.get("pk_track")))
        time.append(p.get("time_ISO8601"))
        laeq.append(p.get("noise_level"))
        acc.append(p.get("accuracy"))
        speed.append(p.get("speed"))
    df = pd.DataFrame(
        {
            "track": pd.Series(track, dtype=object),
            "time": pd.Series(time, dtype=object),
            "lat": pd.to_numeric(pd.Series(lat, dtype=object), errors="coerce").round(6),
            "lon": pd.to_numeric(pd.Series(lon, dtype=object), errors="coerce").round(6),
            "laeq": pd.to_numeric(pd.Series(laeq, dtype=object), errors="coerce"),
            "accuracy": pd.to_numeric(pd.Series(acc, dtype=object), errors="coerce"),
            "speed": pd.to_numeric(pd.Series(speed, dtype=object), errors="coerce"),
        }
    )
    return df, no_geom


@dataclass
class Cleaned:
    points: pd.DataFrame  # lon, lat, t (local), laeq, track
    raw: int
    dropped: dict[str, int]


def clean_points(frames: list[pd.DataFrame], no_geom: int) -> Cleaned:
    """Existing NoiseCapture cleaning, plus two guards for malformed rows in untrusted input."""
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    raw = len(df) + no_geom
    dropped: Counter[str] = Counter({"no_geometry": no_geom})
    if df.empty:
        return Cleaned(_empty_points(), raw, dict(dropped))
    bad_coord = ~(df["lat"].between(-90, 90) & df["lon"].between(-180, 180))
    dropped["bad_coordinates"] += int(bad_coord.sum())
    df = df[~bad_coord]
    t = pd.to_datetime(df["time"], format="ISO8601", utc=True, errors="coerce")
    dropped["bad_time"] += int(t.isna().sum())
    df = df[t.notna()].assign(time=t[t.notna()])
    if df.empty:
        return Cleaned(_empty_points(), raw, {k: int(v) for k, v in sorted(dropped.items())})
    df, report = noisecapture.clean(df)
    dropped.update(report.dropped)
    out = pd.DataFrame(
        {
            "lon": df["lon"].astype(float),
            "lat": df["lat"].astype(float),
            "t": df["time"].dt.tz_convert(TZ),
            "laeq": df["laeq"].astype(float),
            "track": df["track"].astype(str),
        }
    )
    return Cleaned(out, raw, {k: int(v) for k, v in sorted(dropped.items())})


def _empty_points() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "lon": pd.Series(dtype=float),
            "lat": pd.Series(dtype=float),
            "t": pd.Series(dtype="datetime64[ns, Asia/Kolkata]"),
            "laeq": pd.Series(dtype=float),
            "track": pd.Series(dtype=object),
        }
    )


# ------------------------------------------------------------------------------ aggregation
def aggregate(points: pd.DataFrame, grid: MetricGrid) -> pd.DataFrame:
    """One row per occupied cell: day/night Leq of per-track Leqs and track counts per band.

    Numerically the same as `decibreath.ml.aggregate.aggregate_cells` for these columns
    (a test checks this), vectorised so 2 million points aggregate in seconds."""
    x, y = grid.to_xy(points["lon"].to_numpy(), points["lat"].to_numpy())
    i, j = grid.cell_index(x, y)
    hour = points["t"].dt.hour.to_numpy()
    period = np.where((hour >= DAY_START_HOUR) & (hour < NIGHT_START_HOUR), "day", "night")
    df = pd.DataFrame(
        {
            "i": i,
            "j": j,
            "period": period,
            "track": points["track"].to_numpy(),
            "e": np.power(10.0, points["laeq"].to_numpy(dtype=float) / 10.0),
        }
    )
    per_track = df.groupby(["i", "j", "period", "track"], sort=True)["e"].mean()
    per_band = per_track.groupby(level=["i", "j", "period"], sort=True).agg(["mean", "size"])
    bands = ["day", "night"]
    level = (10.0 * np.log10(per_band["mean"])).unstack("period").reindex(columns=bands)
    n = per_band["size"].unstack("period").reindex(columns=bands).fillna(0).astype(int)
    cells = pd.DataFrame(index=level.index)
    for band in bands:
        cells[f"laeq_{band}"] = level[band]
        cells[f"n_tracks_{band}"] = n[band]
    tracks = df.groupby(["i", "j"], sort=True)["track"]
    cells["n_tracks"] = tracks.nunique()
    contrib = df[df["track"].str.startswith("c:")].groupby(["i", "j"])["track"].nunique()
    cells["n_contributors"] = contrib.reindex(cells.index).fillna(0).astype(int)
    cells["publishable"] = [
        is_publishable(int(t), int(c))
        for t, c in zip(cells["n_tracks"], cells["n_contributors"], strict=True)
    ]
    cells = cells.reset_index()
    cx, cy = (cells["i"] + 0.5) * grid.cell_m, (cells["j"] + 0.5) * grid.cell_m
    cells["lon"], cells["lat"] = grid.to_lonlat(cx.to_numpy(float), cy.to_numpy(float))
    return cells


def is_publishable(n_tracks: int, n_contributors: int) -> bool:
    """The city pipeline's rule: publish unless only Deci-Breath contributors, and fewer than 3."""
    only_contributors = n_tracks == n_contributors
    return not (only_contributors and n_contributors < MIN_PRIVATE_CONTRIBUTORS)


def tier_for(tracks: int, publishable_cells: int, rules: dict[str, Any]) -> str | None:
    for t in rules["tiers"]:
        if tracks >= t["min_tracks"] and publishable_cells >= t["min_publishable_cells"]:
            return str(t["name"])
    return None


def _r(v: float, nd: int) -> float | None:
    return None if v is None or not np.isfinite(v) else round(float(v), nd)


def bbox_of(points: pd.DataFrame, rules: dict[str, Any], lat0: float) -> list[float]:
    lo_p, hi_p = rules["bbox_percentiles"]
    lon = points["lon"].to_numpy(float)
    lat = points["lat"].to_numpy(float)
    pad = float(rules["bbox_pad_m"])
    dlat = pad / 111_320.0
    dlon = pad / (111_320.0 * math.cos(math.radians(lat0)))
    w, e = np.percentile(lon, [lo_p, hi_p])
    s, n = np.percentile(lat, [lo_p, hi_p])
    return [round(w - dlon, 5), round(s - dlat, 5), round(e + dlon, 5), round(n + dlat, 5)]


@dataclass
class PlaceResult:
    place: dict[str, Any] | None  # None when nothing survives cleaning
    cells: dict[str, Any] | None
    dropped: dict[str, int]
    raw: int


def build_place(pdef: PlaceDef, cleaned: Cleaned, rules: dict[str, Any]) -> PlaceResult:
    pts = cleaned.points
    if pts.empty:
        return PlaceResult(None, None, cleaned.dropped, cleaned.raw)
    lon0 = float(np.median(pts["lon"]))
    lat0 = float(np.median(pts["lat"]))
    epsg = utm_epsg_for(lon0, lat0)
    grid = MetricGrid(utm_epsg=epsg, cell_m=float(rules["cell_m"]))
    cells = aggregate(pts, grid)
    pub = cells[cells["publishable"]]
    tracks = int(pts["track"].nunique())
    tier = tier_for(tracks, len(pub), rules)
    rows = [
        [
            _r(r.lon, 5),
            _r(r.lat, 5),
            _r(r.laeq_day, 1),
            _r(r.laeq_night, 1),
            int(r.n_tracks_day),
            int(r.n_tracks_night),
        ]
        for r in pub.itertuples(index=False)
    ]
    dates = pts["t"].dt.date
    place = {
        "id": pdef.id,
        "name": pdef.name,
        "name_local": pdef.name_local,
        "state": pdef.state,
        "kind": pdef.kind,
        "tier": tier,
        "aliases": pdef.aliases,
        "sources": pdef.sources,
        "bbox": bbox_of(pts, rules, lat0),
        "centroid": [round(lon0, 5), round(lat0, 5)],
        "utm_epsg": epsg,
        "stats": {
            "tracks": tracks,
            "points": len(pts),
            "raw_points": cleaned.raw,
            "publishable_cells": len(pub),
            "date_range": [dates.min().isoformat(), dates.max().isoformat()],
        },
        "cells_by_band": {
            "day": int(pub["laeq_day"].notna().sum()),
            "night": int(pub["laeq_night"].notna().sum()),
        },
    }
    cell_doc = {"place_id": pdef.id, "columns": list(CELL_COLUMNS), "rows": rows}
    return PlaceResult(place, cell_doc, cleaned.dropped, cleaned.raw)


# ------------------------------------------------------------------------------------ build
@dataclass
class Registry:
    places: list[dict[str, Any]]
    cells: dict[str, dict[str, Any]]
    excluded: list[dict[str, Any]]
    dropped: dict[str, int]
    raw_points: int


def build_registry(
    zip_path: Path,
    rules: dict[str, Any] | None = None,
    overrides: dict[str, Any] | None = None,
    only: set[str] | None = None,
) -> Registry:
    rules = rules or load_rules()
    overrides = overrides or load_overrides()
    with zipfile.ZipFile(zip_path) as z:
        members = sorted(n for n in z.namelist() if n.endswith(POINTS_SUFFIX) and "/" not in n)
        by_key = {district_key(m): m for m in members}
        plan = plan_places(sorted(by_key), overrides)
        places: list[dict[str, Any]] = []
        cells: dict[str, dict[str, Any]] = {}
        excluded: list[dict[str, Any]] = []
        dropped: Counter[str] = Counter()
        raw_total = 0
        for pdef in plan:
            if only is not None and pdef.id not in only:
                continue
            frames: list[pd.DataFrame] = []
            no_geom = 0
            for key in pdef.sources:
                df, ng = read_member(z, by_key[key])
                frames.append(df)
                no_geom += ng
            res = build_place(pdef, clean_points(frames, no_geom), rules)
            dropped.update(res.dropped)
            raw_total += res.raw
            if res.place is None or res.place["tier"] is None or res.cells is None:
                excluded.append({"id": pdef.id, "sources": pdef.sources, "raw_points": res.raw})
                continue
            places.append(res.place)
            cells[pdef.id] = res.cells
    return Registry(places, cells, excluded, dict(sorted(dropped.items())), raw_total)
