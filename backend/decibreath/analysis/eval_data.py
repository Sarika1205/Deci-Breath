"""Snapshot files → points → 150 m cells → legal zones → land-use covariates, with no database.

The evaluation in `decibreath.analysis.evaluation` must see exactly the cells `decibreath validate` sees,
but it runs on a plain CI runner without PostGIS. Every step below reuses the production code
or mirrors a database step line for line, and says which:

* points: `data/snapshots/noisecapture_<city>.csv.gz` is already the output of
  `ingest.noisecapture.clean`; it is re-cleaned here (a no-op that is checked) and converted
  to local time exactly as `ml.validation.load_snapshot_points` does after `decibreath load`.
* cells: `ml.aggregate.prepare_points` + `ml.aggregate.aggregate_cells` (unchanged).
* zones: `ml.zoning.assign_zones` fed from the OSM GeoJSON snapshots, i.e. what
  `ingest.load.load_osm` writes to the `poi` / `land_use` tables and `ml.pipeline.build_cells`
  reads back (sensitive POIs → silence buffer; land-use polygons → zone class).

No scikit-learn import here, so the module is testable on machines that cannot load it.
"""

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from shapely import STRtree, points
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from decibreath.cities import CityDef
from decibreath.ingest.noisecapture import clean
from decibreath.legal import LIMITS, ZoneClass
from decibreath.ml import aggregate
from decibreath.ml.grid import MetricGrid
from decibreath.ml.zoning import assign_zones

TZ = "Asia/Kolkata"  # = ml.pipeline.TZ (not imported: pipeline pulls in scikit-learn)

# POI kinds that are themselves noise sources (ingest/osm.py POI_SELECTORS minus sensitive).
NOISE_SOURCE_KINDS = frozenset(
    {
        "market",
        "mall",
        "bus_station",
        "rail_station",
        "nightlife",
        "construction",
        "industrial_works",
    }
)
ROAD_CLASSES = ("motorway_trunk", "primary", "secondary", "tertiary")
POI_RADII_M = (100.0, 300.0)
ROAD_RADII_M = (100.0, 300.0)


# --- snapshot integrity -----------------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_hashes(manifest: dict[str, Any]) -> dict[str, str]:
    """File name → sha256 recorded in manifest.json (same rule as ml/validation.py)."""
    out: dict[str, str] = {}
    out.update(manifest.get("cpcb", {}).get("files", {}))
    out.update(manifest.get("osm", {}).get("files", {}))
    for key, val in manifest.get("noisecapture", {}).items():
        if isinstance(val, dict) and "sha256" in val:
            out[f"noisecapture_{key}.csv.gz"] = val["sha256"]
    nyc = manifest.get("nyc311", {})
    if "sha256" in nyc:
        out["nyc311_noise_sample.csv.gz"] = nyc["sha256"]
    return out


def city_snapshot_files(snap: Path, city_id: str) -> list[str]:
    names = [f"noisecapture_{city_id}.csv.gz"]
    names += [
        f"osm_{city_id}_{layer}.geojson"
        for layer in ("pois", "roads", "landuse")
        if (snap / f"osm_{city_id}_{layer}.geojson").exists()
    ]
    return names


def verify_files(snap: Path, manifest: dict[str, Any], names: list[str]) -> dict[str, str]:
    """sha256 of each named file; raises unless every one matches manifest.json."""
    expected = manifest_hashes(manifest)
    actual = {name: sha256_file(snap / name) for name in names}
    bad = [
        f"{name}: manifest {expected.get(name, '<missing>')} vs file {digest}"
        for name, digest in actual.items()
        if expected.get(name) != digest
    ]
    if bad:
        raise RuntimeError("snapshot files do not match manifest.json:\n  " + "\n  ".join(bad))
    return actual


# --- points -----------------------------------------------------------------------------------


def load_points(snap: Path, city_id: str, manifest: dict[str, Any]) -> pd.DataFrame:
    """Columns lon, lat, t (Asia/Kolkata), laeq, track; ordered by track then time, the order
    of validation.load_snapshot_points (ORDER BY track_ref, measured_at, id)."""
    raw = pd.read_csv(snap / f"noisecapture_{city_id}.csv.gz", dtype={"track": str})
    df, report = clean(raw)
    kept = manifest.get("noisecapture", {}).get(city_id, {}).get("kept")
    if kept is not None and report.kept != int(kept):
        raise RuntimeError(f"{city_id}: re-cleaning kept {report.kept} rows, manifest {kept}")
    if report.kept != len(raw):
        raise RuntimeError(f"{city_id}: snapshot is not already clean ({len(raw)} → {report.kept})")
    out = df[["lon", "lat", "laeq", "track"]].copy()
    out["track"] = out["track"].astype(str)
    out["t"] = pd.to_datetime(df["time"], format="ISO8601", utc=True).dt.tz_convert(TZ)
    out = out.sort_values(["track", "t"], kind="stable").reset_index(drop=True)
    return out[["lon", "lat", "t", "laeq", "track"]]


# --- city context (zoning inputs and covariate sources) ---------------------------------------


@dataclass
class CityContext:
    city: CityDef
    grid: MetricGrid
    sensitive_xy: NDArray[np.float64]
    landuse: list[tuple[BaseGeometry, ZoneClass]]
    roads: list[tuple[BaseGeometry, str]]
    poi_xy: NDArray[np.float64]
    poi_kind: NDArray[np.str_]
    poi_sensitive: NDArray[np.bool_]
    layers: dict[str, bool] = field(default_factory=dict)


def _features(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    feats: list[dict[str, Any]] = json.loads(path.read_text("utf-8"))["features"]
    return feats


def _road_class(highway: str) -> str:
    h = highway.replace("_link", "")
    return "motorway_trunk" if h in ("motorway", "trunk") else h


def load_city_context(snap: Path, city: CityDef) -> CityContext:
    grid = MetricGrid(city.utm_epsg)
    pois = _features(snap / f"osm_{city.id}_pois.geojson")
    lonlat = np.array([f["geometry"]["coordinates"][:2] for f in pois], dtype=float).reshape(-1, 2)
    poi_xy = (
        np.column_stack(grid.to_xy(lonlat[:, 0], lonlat[:, 1])) if len(lonlat) else np.empty((0, 2))
    )
    kind = np.array([str(f["properties"]["kind"]) for f in pois], dtype=str)
    sensitive = np.array([bool(f["properties"]["sensitive"]) for f in pois], dtype=bool)
    landuse_f = _features(snap / f"osm_{city.id}_landuse.geojson")
    roads_f = _features(snap / f"osm_{city.id}_roads.geojson")
    landuse = [
        (grid.wgs84_to_utm(shape(f["geometry"])), ZoneClass(f["properties"]["zone"]))
        for f in landuse_f
    ]
    roads = [
        (grid.wgs84_to_utm(shape(f["geometry"])), _road_class(str(f["properties"]["highway"])))
        for f in roads_f
    ]
    return CityContext(
        city=city,
        grid=grid,
        sensitive_xy=poi_xy[sensitive] if len(poi_xy) else np.empty((0, 2)),
        landuse=landuse,
        roads=roads,
        poi_xy=poi_xy,
        poi_kind=kind,
        poi_sensitive=sensitive,
        layers={"pois": bool(pois), "landuse": bool(landuse_f), "roads": bool(roads_f)},
    )


# --- cells ------------------------------------------------------------------------------------


def prepare(pts: pd.DataFrame, ctx: CityContext) -> pd.DataFrame:
    return aggregate.prepare_points(pts, ctx.grid)


def build_cells(prepared: pd.DataFrame, ctx: CityContext) -> pd.DataFrame:
    """Same as ml.pipeline.build_cells, with zoning inputs from the snapshots."""
    cells = aggregate.aggregate_cells(prepared, ctx.grid)
    if cells.empty:
        return cells
    zones = assign_zones(
        cells["x"].to_numpy(), cells["y"].to_numpy(), ctx.sensitive_xy, ctx.landuse
    )
    cells["zone"] = [z.value for z in zones.zone]
    cells["zone_basis"] = zones.basis
    return cells


def limit_for(zones: "pd.Series[str] | NDArray[np.str_]", period: str) -> NDArray[np.float64]:
    return np.array(
        [LIMITS[ZoneClass(z)].for_period("day" if period == "day" else "night") for z in zones],
        dtype=float,
    )


def dominant_track(prepared: pd.DataFrame, period: str | None = None) -> dict[str, str]:
    """cell_key → the track contributing most samples (used as the bootstrap group)."""
    sub = prepared if period is None else prepared[prepared["period"] == period]
    if sub.empty:
        return {}
    counts = sub.groupby(["i", "j", "track"], sort=True).size().reset_index(name="n")
    counts = counts.sort_values(["i", "j", "n", "track"], ascending=[True, True, False, True])
    top = counts.drop_duplicates(["i", "j"])
    return {
        f"{int(i)}:{int(j)}": str(t)
        for i, j, t in zip(top["i"], top["j"], top["track"], strict=True)
    }


def headline_counts(cells: pd.DataFrame) -> dict[str, Any]:
    """The measured-cell counts of validation.headline (Leq rounded to 0.1 dB, > limit)."""
    out: dict[str, Any] = {"n_cells_measured": len(cells)}
    for period in ("day", "night"):
        lim = limit_for(cells["zone"], period)
        measured = cells[f"laeq_{period}"].round(1).to_numpy(dtype=float)
        has = ~np.isnan(measured)
        out[period] = {
            "n_measured_cells": int(has.sum()),
            "n_over_limit": int((has & (np.nan_to_num(measured, nan=-1e9) > lim)).sum()),
        }
    return out


# --- covariates for the land-use regression ---------------------------------------------------


def covariates(x: NDArray[np.float64], y: NDArray[np.float64], ctx: CityContext) -> pd.DataFrame:
    """Land-use-regression predictors at cell centres (metres, city UTM).

    Roads and land use exist only where the OSM snapshot has them (Bengaluru has neither:
    Overpass timed out), so those columns are absent rather than zero-filled.
    """
    pts = points(np.column_stack([x, y]))
    cols: dict[str, NDArray[np.float64]] = {}

    if ctx.roads:
        geoms = [g for g, _ in ctx.roads]
        cls = np.array([c for _, c in ctx.roads], dtype=str)
        tree = STRtree(geoms)
        nearest = tree.nearest(pts)
        dist = np.array([pts[k].distance(geoms[int(n)]) for k, n in enumerate(nearest)])
        cols["log_dist_major_road_m"] = np.log(10.0 + dist)
        near_cls = cls[np.asarray(nearest, dtype=int)]
        for c in ROAD_CLASSES[:-1]:  # tertiary is the reference level
            cols[f"nearest_road_{c}"] = (near_cls == c).astype(float)
        for r in ROAD_RADII_M:
            lengths = np.zeros(len(pts))
            p_idx, g_idx = tree.query(pts, predicate="dwithin", distance=r)
            for p, g in zip(p_idx, g_idx, strict=True):
                lengths[int(p)] += (
                    pts[int(p)].buffer(r, quad_segs=8).intersection(geoms[int(g)]).length
                )
            cols[f"major_road_km_{int(r)}m"] = lengths / 1000.0

    if ctx.landuse:
        tree = STRtree([g for g, _ in ctx.landuse])
        p_idx, g_idx = tree.query(pts, predicate="within")
        for zone in (ZoneClass.residential, ZoneClass.commercial, ZoneClass.industrial):
            hit = np.zeros(len(pts))
            for p, g in zip(p_idx, g_idx, strict=True):
                if ctx.landuse[int(g)][1] == zone:
                    hit[int(p)] = 1.0
            cols[f"landuse_{zone.value}"] = hit

    if len(ctx.poi_xy):
        tree = STRtree(points(ctx.poi_xy))
        groups = {
            "all": np.ones(len(ctx.poi_xy), dtype=bool),
            "sensitive": ctx.poi_sensitive,
            "noise_source": np.isin(ctx.poi_kind, sorted(NOISE_SOURCE_KINDS)),
            "worship": ctx.poi_kind == "place_of_worship",
        }
        for r in POI_RADII_M:
            p_idx, q_idx = tree.query(pts, predicate="dwithin", distance=r)
            for name, member in groups.items():
                keep = member[np.asarray(q_idx, dtype=int)]
                counts = np.bincount(np.asarray(p_idx, dtype=int)[keep], minlength=len(pts))
                cols[f"log1p_poi_{name}_{int(r)}m"] = np.log1p(counts.astype(float))
    return pd.DataFrame(cols)
