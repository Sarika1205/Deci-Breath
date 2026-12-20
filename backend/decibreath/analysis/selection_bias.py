"""Selection-bias analysis (milestone M2): how far do "share of cells over the limit" figures
computed along crowd-sampled routes generalise to the whole city?

The headline counts in data/validation/results.json describe only the 150 m cells that
NoiseCapture phones passed through. Phones go where people walk, which is not a random sample
of the city. This module compares the sampled cells with every cell in the city bbox (a lon/lat
rectangle, not a municipal boundary) on
covariates we can compute everywhere (distance to the nearest major OSM road, the class of that
road, OSM land use, the legal zone, POI density), then re-estimates the share of cells over the
day (and, with a loud warning, night) limit three ways:

1. naive: share over among sampled cells (must equal the headline);
2. post-stratified by road-distance band × land use, reporting strata with fewer than
   MIN_STRATUM_N sampled cells as unestimable instead of extrapolating into them (plus a variant
   that collapses thin strata into adjacent bands);
3. inverse-propensity weighting with a logistic model P(sampled | covariates), fitted here with
   Newton–Raphson (IRLS) in numpy, weights trimmed at their 99th percentile (untrimmed also
   reported).

Uncertainty comes from a track-cluster bootstrap: whole phone tracks are resampled with
replacement and the sampled-cell set and cell levels are rebuilt from the resampled tracks.

Everything runs from the committed snapshot files; no database and no scikit-learn. Where the
production code reads from PostGIS, the logic is replicated here with a pointer to the original
(see `load_points`, `load_layers`), and backend/tests/test_selection_bias.py checks the replicas.

    cd backend
    python -m decibreath.analysis.selection_bias --data-dir ../data \
        --out ../data/validation/selection_bias.json
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from importlib import metadata
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from scipy.special import expit
from shapely import STRtree, points
from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry

from decibreath.cities import CITIES, CityDef
from decibreath.ingest.noisecapture import clean as noisecapture_clean
from decibreath.legal import LIMITS, ZoneClass
from decibreath.ml import aggregate
from decibreath.ml.grid import MetricGrid
from decibreath.ml.zoning import assign_zones

log = logging.getLogger(__name__)

SCHEMA = "decibreath.selection_bias/1"
# decibreath.ml.pipeline.TZ. Not imported: pipeline.py pulls in the database layer.
TZ = "Asia/Kolkata"
BOOTSTRAP_SEED = 20261220
N_BOOTSTRAP = 1000
TRIM_PERCENTILE = 99.0
RIDGE = 1.0  # L2 penalty on standardised, non-intercept logistic coefficients
POI_RADIUS_M = 500.0
SENSITIVITY_DROP = (1, 3, 5)
# A post-stratum (or collapsed group) needs at least this many sampled cells to be estimable.
# Thinner strata are treated exactly like strata with no sampled cell: left out of the estimate
# and covered only by the bounds. One sampled cell must not stand for a quarter of the bbox.
MIN_STRATUM_N = 5
# Calibration sensitivity: every measured level shifted by these amounts (dB) before the
# over-limit test (phones are uncalibrated and often read high).
CALIBRATION_SHIFTS_DB = (-3.0, -5.0, -10.0)
WILSON_Z = 1.959963984540054
PACKAGES = ("numpy", "scipy", "pandas", "shapely", "pyproj", "decibreath")
PERIODS = ("day", "night")

# Distance from cell centre to the nearest major road (m): [lo, hi) bands.
ROAD_BANDS: tuple[tuple[str, float, float], ...] = (
    ("0-50", 0.0, 50.0),
    ("50-150", 50.0, 150.0),
    ("150-300", 150.0, 300.0),
    ("300-600", 300.0, 600.0),
    (">600", 600.0, np.inf),
)
# OSM POIs (any kind) within POI_RADIUS_M of the cell centre.
POI_BANDS: tuple[tuple[str, float, float], ...] = (
    ("0", 0.0, 1.0),
    ("1-4", 1.0, 5.0),
    ("5-14", 5.0, 15.0),
    (">=15", 15.0, np.inf),
)
LANDUSE_CLASSES = ("residential", "commercial", "industrial", "none")
ROAD_CLASSES = ("motorway", "trunk", "primary", "secondary", "tertiary")
ZONES = tuple(z.value for z in ZoneClass)

# Cities whose bbox runs into the sea on its east side (Bay of Bengal). For these, cells east of
# the easternmost mapped OSM feature in their latitude band are treated as sea (see sea_mask).
COAST_EAST = frozenset({"chennai"})
SEA_WINDOW_ROWS = 10  # ±10 rows of 150 m = ±1.5 km latitude band
SEA_MARGIN_CELLS = 1

NIGHT_WARNING = (
    "Night estimates use only cells with a MEASURED night level (imputed levels are excluded). "
    "So few cells qualify that every night estimate here is extremely uncertain and should not "
    "be quoted as a city-wide figure."
)
ASSUMPTION = (
    "Missing at random given the covariates: within a stratum (post-stratification) or at a "
    "given propensity (IPW), unsampled cells are assumed to exceed their limit as often as "
    "sampled ones. Nothing in the data can confirm this. Sampled cells are streets (the roads "
    "snapshot holds only major roads, so a cell far from a major road can still sit on a busy "
    "minor street), and phones may be switched on where it is noticeably loud; both would make "
    "every reweighted figure here an upper bound for the bbox rather than a city rate."
)
OUTCOME_NOTE = (
    "Each sampled cell's level is mostly a single short phone pass (see outcome_support), not a "
    "06-22 h (day) or 22-06 h (night) LAeq. Bootstrap CIs cover track sampling only: they "
    "exclude microphone calibration error and how representative a short pass is of the period."
)


# --- snapshots and provenance -----------------------------------------------------------------


def sha256_file(path: Path) -> str:
    """Same as decibreath.ml.validation.sha256_file (not imported: validation needs sklearn/DB)."""
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_hashes(manifest: dict[str, Any]) -> dict[str, str]:
    """Replica of decibreath.ml.validation.manifest_hashes (file name → sha256)."""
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


def files_used(snap: Path) -> list[str]:
    names: list[str] = []
    for city_id in CITIES:
        names.append(f"noisecapture_{city_id}.csv.gz")
        names += [
            f"osm_{city_id}_{layer}.geojson"
            for layer in ("pois", "roads", "landuse")
            if (snap / f"osm_{city_id}_{layer}.geojson").exists()
        ]
    return sorted(names)


def verify_snapshots(snap: Path, manifest: dict[str, Any]) -> dict[str, str]:
    expected = manifest_hashes(manifest)
    actual = {name: sha256_file(snap / name) for name in files_used(snap)}
    bad = [
        f"{k}: manifest {expected.get(k)} vs file {v}"
        for k, v in actual.items()
        if expected.get(k) != v
    ]
    if bad:
        raise RuntimeError("snapshot files do not match manifest.json:\n  " + "\n  ".join(bad))
    return actual


def git_sha() -> tuple[str, str]:
    env = os.environ.get("DECIBREATH_GIT_SHA")
    if env:
        return env, "DECIBREATH_GIT_SHA"
    git = shutil.which("git")
    if git is None:
        return "unknown", "git not available"
    try:
        proc = subprocess.run(  # noqa: S603 — fixed argv, no shell, no user input
            [git, "rev-parse", "HEAD"],
            cwd=Path(__file__).resolve().parent,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        return "unknown", "git rev-parse failed"
    return (proc.stdout.strip() or "unknown"), "git rev-parse HEAD"


def package_version(dist: str) -> str:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return "not installed"


# --- data loading (replicas of the DB path) -----------------------------------------------------


def load_points(path: Path) -> pd.DataFrame:
    """Snapshot CSV → the frame decibreath.ml.validation.load_snapshot_points returns from PostGIS.

    Replicates ingest/load.py:load_noisecapture (calibration offset 0, laeq as float) followed by
    validation.load_snapshot_points (timestamps converted to Asia/Kolkata, ordered by track, time
    and insertion order). The snapshot is already cleaned; see `cleaning_is_idempotent`.
    """
    raw = pd.read_csv(path, dtype={"track": str})
    t = pd.to_datetime(raw["time"], format="ISO8601", utc=True).dt.tz_convert(TZ)
    df = pd.DataFrame(
        {
            "lon": raw["lon"].astype(float),
            "lat": raw["lat"].astype(float),
            "t": t,
            "laeq": raw["laeq"].astype(float),
            "track": raw["track"].astype(str),
            "_row": np.arange(len(raw)),
        }
    )
    df = df.sort_values(["track", "t", "_row"], kind="stable").reset_index(drop=True)
    return df.drop(columns="_row")


def cleaning_is_idempotent(path: Path) -> bool:
    """Re-running ingest.noisecapture.clean on the committed (already cleaned) snapshot drops
    nothing, so the snapshot is exactly what the pipeline would load."""
    raw = pd.read_csv(path, dtype={"track": str})
    kept, report = noisecapture_clean(raw)
    return len(kept) == len(raw) and sum(report.dropped.values()) == 0


@dataclass
class Layers:
    roads: list[tuple[BaseGeometry, str]]
    landuse: list[tuple[BaseGeometry, ZoneClass]]
    poi_xy: NDArray[np.float64]
    sensitive_xy: NDArray[np.float64]
    has_roads: bool
    has_landuse: bool


def _features(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    feats: list[dict[str, Any]] = json.loads(path.read_text("utf-8"))["features"]
    return feats


def _xy(grid: MetricGrid, lonlat: NDArray[np.float64]) -> NDArray[np.float64]:
    if not len(lonlat):
        return np.empty((0, 2))
    x, y = grid.to_xy(lonlat[:, 0], lonlat[:, 1])
    return np.column_stack([x, y])


def load_layers(snap: Path, city: CityDef, grid: MetricGrid) -> Layers:
    """OSM snapshot layers in the city's UTM zone.

    Replicates what ml/pipeline.py:build_cells reads from PostGIS after ingest/load.py:load_osm:
    land-use polygons projected with grid.wgs84_to_utm, and sensitive POIs (properties.sensitive)
    as projected points.
    """
    roads_f = _features(snap / f"osm_{city.id}_roads.geojson")
    land_f = _features(snap / f"osm_{city.id}_landuse.geojson")
    poi_f = _features(snap / f"osm_{city.id}_pois.geojson")
    roads = [
        (grid.wgs84_to_utm(shape(f["geometry"])), str(f["properties"]["highway"])) for f in roads_f
    ]
    landuse = [
        (grid.wgs84_to_utm(shape(f["geometry"])), ZoneClass(f["properties"]["zone"]))
        for f in land_f
    ]
    lonlat = np.array([f["geometry"]["coordinates"][:2] for f in poi_f], dtype=float).reshape(-1, 2)
    sens = np.array([bool(f["properties"]["sensitive"]) for f in poi_f], dtype=bool)
    poi_xy = _xy(grid, lonlat)
    return Layers(
        roads=roads,
        landuse=landuse,
        poi_xy=poi_xy,
        sensitive_xy=poi_xy[sens] if len(poi_xy) else np.empty((0, 2)),
        has_roads=bool(roads),
        has_landuse=bool(landuse),
    )


# --- reference population -----------------------------------------------------------------------


def bbox_cells(city: CityDef, grid: MetricGrid) -> tuple[NDArray[np.int64], NDArray[np.int64]]:
    """(i, j) of every grid cell whose centre lies inside the city's lon/lat bbox."""
    w, s, e, n = city.bbox
    t = np.linspace(0.0, 1.0, 201)
    lon = np.concatenate([w + (e - w) * t, np.full_like(t, e), e - (e - w) * t, np.full_like(t, w)])
    lat = np.concatenate([np.full_like(t, s), s + (n - s) * t, np.full_like(t, n), n - (n - s) * t])
    x, y = grid.to_xy(lon, lat)
    i0, i1 = int(np.floor(x.min() / grid.cell_m)), int(np.floor(x.max() / grid.cell_m))
    j0, j1 = int(np.floor(y.min() / grid.cell_m)), int(np.floor(y.max() / grid.cell_m))
    gi, gj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1), indexing="ij")
    ii, jj = gi.ravel(), gj.ravel()
    clon, clat = grid.to_lonlat((ii + 0.5) * grid.cell_m, (jj + 0.5) * grid.cell_m)
    inside = (clon >= w) & (clon <= e) & (clat >= s) & (clat <= n)
    return ii[inside].astype(np.int64), jj[inside].astype(np.int64)


def sea_mask(
    cx: NDArray[np.float64],
    cy: NDArray[np.float64],
    feature_xy: NDArray[np.float64],
    cell_m: float,
    window_rows: int = SEA_WINDOW_ROWS,
    margin_cells: int = SEA_MARGIN_CELLS,
) -> NDArray[np.bool_]:
    """True for cells east of the easternmost mapped land feature in their latitude band.

    For each 150 m row, the "coast" is the largest x of any OSM road vertex, land-use vertex or
    POI within ±window_rows rows; a cell is sea if its centre is more than margin_cells cells east
    of it. Rows with no feature in the window are never masked. This only removes cells beyond
    all mapped land, so it errs towards keeping cells.
    """
    if not len(feature_xy):
        return np.zeros(len(cx), dtype=bool)
    frow = np.floor(feature_xy[:, 1] / cell_m).astype(np.int64)
    crow = np.floor(cy / cell_m).astype(np.int64)
    lo = int(min(frow.min(), crow.min())) - window_rows
    hi = int(max(frow.max(), crow.max())) + window_rows
    per_row = np.full(hi - lo + 1, -np.inf)
    np.maximum.at(per_row, frow - lo, feature_xy[:, 0])
    coast = (
        pd.Series(per_row).rolling(2 * window_rows + 1, center=True, min_periods=1).max().to_numpy()
    )
    edge = coast[crow - lo]
    return np.asarray(np.isfinite(edge) & (cx > edge + margin_cells * cell_m), dtype=bool)


def _feature_xy(layers: Layers) -> NDArray[np.float64]:
    parts: list[NDArray[np.float64]] = [layers.poi_xy]
    for g, _ in layers.roads:
        parts.append(np.asarray(g.coords, dtype=float)[:, :2])
    for g, _ in layers.landuse:
        polys = getattr(g, "geoms", [g])
        for p in polys:
            parts.append(np.asarray(p.exterior.coords, dtype=float)[:, :2])
    return (
        np.vstack([p for p in parts if len(p)]) if any(len(p) for p in parts) else np.empty((0, 2))
    )


def _band(values: NDArray[np.float64], bands: tuple[tuple[str, float, float], ...]) -> list[str]:
    out = np.empty(len(values), dtype=object)
    for label, lo, hi in bands:
        out[(values >= lo) & (values < hi)] = label
    return [str(v) for v in out]


def covariates(
    i: NDArray[np.int64], j: NDArray[np.int64], grid: MetricGrid, layers: Layers
) -> pd.DataFrame:
    """One row per cell: centre, nearest-road distance/class/band, land use, zone, POI density."""
    x = (i + 0.5) * grid.cell_m
    y = (j + 0.5) * grid.cell_m
    df = pd.DataFrame({"i": i, "j": j, "x": x, "y": y})
    df["cell_key"] = [f"{a}:{b}" for a, b in zip(i.tolist(), j.tolist(), strict=True)]
    pts = points(np.column_stack([x, y]))

    if layers.has_roads:
        tree = STRtree([g for g, _ in layers.roads])
        idx, dist = tree.query_nearest(pts, return_distance=True, all_matches=False)
        order = np.argsort(idx[0], kind="stable")
        nearest = idx[1][order]
        df["dist_road_m"] = dist[order]
        df["road_class"] = [layers.roads[int(k)][1] for k in nearest]
        df["road_band"] = _band(df["dist_road_m"].to_numpy(), ROAD_BANDS)
    else:
        df["dist_road_m"] = np.nan
        df["road_class"] = "unavailable"
        df["road_band"] = "unavailable"

    # Land use containing the centre, with ml/zoning.py's precedence (industrial > commercial >
    # residential), by running the production rule without sensitive sites.
    if layers.has_landuse:
        lu = assign_zones(x, y, np.empty((0, 2)), layers.landuse)
        df["landuse"] = [
            z.value if b == "osm-landuse" else "none"
            for z, b in zip(lu.zone, lu.basis, strict=True)
        ]
    else:
        df["landuse"] = "unavailable"

    zones = assign_zones(x, y, layers.sensitive_xy, layers.landuse)
    df["zone"] = [z.value for z in zones.zone]
    df["zone_basis"] = zones.basis

    if len(layers.poi_xy):
        ptree = STRtree(points(layers.poi_xy))
        hit, _ = ptree.query(pts, predicate="dwithin", distance=POI_RADIUS_M)
        df["poi_count"] = np.bincount(hit, minlength=len(df))
        pidx, pdist = ptree.query_nearest(pts, return_distance=True, all_matches=False)
        df["dist_poi_m"] = pdist[np.argsort(pidx[0], kind="stable")]
    else:
        df["poi_count"] = 0
        df["dist_poi_m"] = np.nan
    df["poi_band"] = _band(df["poi_count"].to_numpy().astype(float), POI_BANDS)
    df["silence"] = df["zone"] == ZoneClass.silence.value
    return df


# --- per-track cell energies (fast rebuild for the bootstrap) ----------------------------------


@dataclass
class TrackCells:
    """Energy mean per (track, cell, period): mean(10^(L/10)) of that track's samples there.

    A cell's measured period level is 10·log10 of the mean of these over the tracks that
    visited it, which is exactly aggregate._track_leq (leq_of_groups by track). Rebuilding with
    track multiplicities m_t (bootstrap copies) weights each track's energy by m_t, the same as
    giving each copy its own group, without inventing new track ids.
    """

    tracks: NDArray[np.str_]
    samples: NDArray[np.int64]
    period_samples: NDArray[np.int64]  # (n_tracks, 2): samples per track by day (0) / night (1)
    track: NDArray[np.int64]
    cell: NDArray[np.int64]
    period: NDArray[np.int64]
    energy: NDArray[np.float64]


def track_cells(prepared: pd.DataFrame, cell_index: dict[str, int]) -> TrackCells:
    tracks = np.array(sorted(prepared["track"].unique().tolist()), dtype=str)
    tid = {t: k for k, t in enumerate(tracks.tolist())}
    samples = prepared.groupby("track").size().reindex(tracks).to_numpy().astype(np.int64)
    period_samples = (
        prepared.groupby(["track", "period"])
        .size()
        .unstack("period")
        .reindex(index=tracks, columns=list(PERIODS))
        .fillna(0)
        .to_numpy()
        .astype(np.int64)
    )
    p = prepared.assign(
        e=np.power(10.0, prepared["laeq"].to_numpy() / 10.0),
        key=[
            f"{a}:{b}" for a, b in zip(prepared["i"].tolist(), prepared["j"].tolist(), strict=True)
        ],
    )
    g = p.groupby(["track", "key", "period"], sort=True)["e"].mean().reset_index()
    return TrackCells(
        tracks=tracks,
        samples=samples,
        period_samples=period_samples,
        track=g["track"].map(tid).to_numpy().astype(np.int64),
        cell=g["key"].map(cell_index).to_numpy().astype(np.int64),
        period=(g["period"] == "night").to_numpy().astype(np.int64),
        energy=g["e"].to_numpy().astype(float),
    )


def cell_levels(
    tc: TrackCells, mult: NDArray[np.int64], n_cells: int
) -> tuple[NDArray[np.float64], NDArray[np.float64]]:
    """(day, night) measured Leq per population cell; NaN where no (weighted) track measured."""
    w = mult[tc.track].astype(float)
    key = tc.cell * 2 + tc.period
    num = np.bincount(key, weights=w * tc.energy, minlength=2 * n_cells)
    den = np.bincount(key, weights=w, minlength=2 * n_cells)
    with np.errstate(divide="ignore", invalid="ignore"):
        lvl = np.where(den > 0, 10.0 * np.log10(num / np.where(den > 0, den, 1.0)), np.nan)
    return lvl[0::2], lvl[1::2]


def over_limit(level: NDArray[np.float64], limit: NDArray[np.float64]) -> NDArray[np.bool_]:
    """validation.headline's rule: measured Leq rounded to 0.1 dB, strictly above the limit."""
    return np.asarray(np.round(level, 1) > limit, dtype=bool)


# --- estimators ---------------------------------------------------------------------------------


def naive_share(sampled: NDArray[np.bool_], over: NDArray[np.bool_]) -> float:
    return float(over[sampled].mean()) if sampled.any() else float("nan")


def kish_ess(sizes: NDArray[np.float64] | NDArray[np.int64]) -> float:
    """Kish effective number of clusters: (Σ s)² / Σ s², s = each cluster's size (here: a
    track's number of samples, or of sampled cells). Equals the number of clusters when they
    are all the same size and approaches 1 when one cluster dominates."""
    s = np.asarray(sizes, dtype=float)
    s = s[s > 0]
    return float(s.sum() ** 2 / (s**2).sum()) if len(s) else float("nan")


def wilson(p: float, n_eff: float, z: float = WILSON_Z) -> tuple[float, float]:
    """Wilson score interval for a proportion p observed on an effective sample size n_eff."""
    if not (n_eff > 0 and np.isfinite(p)):
        return float("nan"), float("nan")
    z2 = z * z
    denom = 1.0 + z2 / n_eff
    centre = (p + z2 / (2.0 * n_eff)) / denom
    half = z * np.sqrt(p * (1.0 - p) / n_eff + z2 / (4.0 * n_eff**2)) / denom
    return float(max(0.0, centre - half)), float(min(1.0, centre + half))


@dataclass
class PostStrat:
    estimate: float
    unestimable_share: float  # population share in strata left out (no or too few sampled cells)
    unsampled_share: float  # population share in strata with no sampled cell at all
    bounds: tuple[float, float]
    n_strata: int
    n_estimable: int
    estimable: NDArray[np.bool_]
    failed: bool  # a stratum of a fixed estimable set had no sampled cell
    table: list[dict[str, Any]]


def post_stratify(
    strata: NDArray[np.int64],
    labels: list[str],
    sampled: NDArray[np.bool_],
    over: NDArray[np.bool_],
    min_n: int = MIN_STRATUM_N,
    estimable: NDArray[np.bool_] | None = None,
) -> PostStrat:
    """Σ_h N_h·ȳ_h / Σ_h N_h over the estimable strata (weights (N_h/N_est) ÷ (n_h/n_est)).

    By default a stratum is estimable when it has at least `min_n` sampled cells. Passing
    `estimable` fixes the set instead (the bootstrap holds it at the full-data set so every
    replicate estimates the same quantity); if a stratum in that fixed set has no sampled cell
    the estimate is undefined and `failed` is set.

    Unestimable strata are not extrapolated into: the estimate refers to the estimable part of
    the population, and `bounds` widens it to the whole population by setting the unestimable
    strata to 0% or 100% over. The bounds assume MAR inside the estimable strata and carry no
    sampling error.
    """
    k = len(labels)
    big_n = np.bincount(strata, minlength=k).astype(float)
    n = np.bincount(strata[sampled], minlength=k).astype(float)
    y = np.bincount(strata[sampled], weights=over[sampled].astype(float), minlength=k)
    ok = (n >= min_n) if estimable is None else np.asarray(estimable, dtype=bool).copy()
    failed = bool((n[ok] == 0).any())
    total = big_n.sum()
    pop_ok, n_ok = big_n[ok].sum(), n[ok].sum()
    unest = float(big_n[~ok].sum() / total) if total else float("nan")
    unsampled = float(big_n[n == 0].sum() / total) if total else float("nan")
    est = (
        float((big_n[ok] * (y[ok] / n[ok])).sum() / pop_ok)
        if ok.any() and not failed and pop_ok > 0
        else float("nan")
    )
    if ok.any():
        lo = est * (1 - unest)
        bounds = (lo, lo + unest)
    else:  # nothing estimable: the bounds are the trivial [0, 1]
        bounds = (0.0, 1.0)
    table = [
        {
            "stratum": labels[h],
            "population_cells": int(big_n[h]),
            "population_share": round(float(big_n[h] / total), 4),
            "sampled_cells": int(n[h]),
            "sampled_over": int(y[h]),
            "share_over": round(float(y[h] / n[h]), 4) if n[h] else None,
            "estimable": bool(ok[h]),
            # (share of the estimable population) ÷ (share of the estimable sample)
            "weight": (
                round(float((big_n[h] / pop_ok) / (n[h] / n_ok)), 3) if ok[h] and n[h] else None
            ),
        }
        for h in range(k)
        if big_n[h] > 0 or n[h] > 0
    ]
    return PostStrat(est, unest, unsampled, bounds, k, int(ok.sum()), ok, failed, table)


def collapse_strata(
    n_h: NDArray[np.int64] | NDArray[np.float64],
    shape: tuple[int, int],
    labels: list[str],
    min_n: int = MIN_STRATUM_N,
) -> tuple[NDArray[np.int64], list[str]]:
    """Merge thin strata into adjacent bands of the first (ordered) dimension.

    Strata are coded a·n_b + b, with a an ordered band (road distance or POI density) and b a
    category. Within each b, bands are walked in order and grouped until a group holds
    ≥ `min_n` sampled cells; a short tail joins the previous group. A category whose bands
    together hold fewer than `min_n` sampled cells stays one group, which is then unestimable.
    Returns (group id per stratum, group labels).
    """
    n_a, n_b = shape
    group = np.empty(n_a * n_b, dtype=np.int64)
    glabels: list[str] = []
    for b in range(n_b):
        closed: list[list[int]] = []
        cur: list[int] = []
        acc = 0.0
        for a in range(n_a):
            cur.append(a)
            acc += float(n_h[a * n_b + b])
            if acc >= min_n:
                closed.append(cur)
                cur, acc = [], 0.0
        if cur:
            if closed:
                closed[-1].extend(cur)
            else:
                closed.append(cur)
        for members in closed:
            for a in members:
                group[a * n_b + b] = len(glabels)
            bands = [labels[a * n_b + b].split(" × ", 1)[0] for a in members]
            cat = labels[members[0] * n_b + b].split(" × ", 1)[1]
            glabels.append(f"{' + '.join(bands)} × {cat}")
    return group, glabels


@dataclass
class Plan:
    """The full-data stratification a bootstrap replicate must reuse (fixed estimand)."""

    estimable: NDArray[np.bool_]
    groups: NDArray[np.int64]
    group_labels: list[str]
    group_estimable: NDArray[np.bool_]


def fit_logistic(
    x: NDArray[np.float64], y: NDArray[np.float64], ridge: float = RIDGE, max_iter: int = 100
) -> tuple[NDArray[np.float64], bool]:
    """Penalised logistic regression by Newton–Raphson (IRLS). Column 0 must be the intercept,
    which is not penalised. Returns (coefficients, converged)."""
    k = x.shape[1]
    beta = np.zeros(k)
    ybar = float(y.mean())
    if 0.0 < ybar < 1.0:
        beta[0] = np.log(ybar / (1.0 - ybar))
    pen = np.full(k, ridge)
    pen[0] = 0.0
    for _ in range(max_iter):
        p = expit(x @ beta)
        w = p * (1.0 - p)
        grad = x.T @ (y - p) - pen * beta
        hess = (x.T * w) @ x + np.diag(pen)
        step = np.linalg.solve(hess, grad)
        beta = beta + step
        if float(np.max(np.abs(step))) < 1e-9:
            return beta, True
    return beta, False


@dataclass
class Ipw:
    estimate: float
    estimate_untrimmed: float
    propensity: NDArray[np.float64]
    cap: float
    n_trimmed: int
    ess: float
    ess_untrimmed: float
    max_weight: float
    max_weight_untrimmed: float
    converged: bool
    beta: NDArray[np.float64]


def ipw_share(
    design: NDArray[np.float64],
    sampled: NDArray[np.bool_],
    over: NDArray[np.bool_],
    ridge: float = RIDGE,
    trim_pct: float = TRIM_PERCENTILE,
) -> Ipw:
    """Hájek IPW estimate of the population share over: Σ w·y / Σ w over sampled cells,
    w = 1 / P(sampled | covariates), weights capped at their `trim_pct` percentile."""
    beta, conv = fit_logistic(design, sampled.astype(float), ridge)
    p = expit(design @ beta)
    w = 1.0 / p[sampled]
    cap = float(np.percentile(w, trim_pct))
    wt = np.minimum(w, cap)
    y = over[sampled].astype(float)
    return Ipw(
        estimate=float((wt * y).sum() / wt.sum()),
        estimate_untrimmed=float((w * y).sum() / w.sum()),
        propensity=p,
        cap=cap,
        n_trimmed=int((w > cap).sum()),
        ess=float(wt.sum() ** 2 / (wt**2).sum()),
        ess_untrimmed=float(w.sum() ** 2 / (w**2).sum()),
        max_weight=float(wt.max()),
        max_weight_untrimmed=float(w.max()),
        converged=conv,
        beta=beta,
    )


def design_matrix(
    cov: pd.DataFrame, has_roads: bool, has_landuse: bool
) -> tuple[NDArray[np.float64], list[str]]:
    """Intercept + standardised covariates (dummies for categories; constant columns dropped)."""
    cols: dict[str, NDArray[np.float64]] = {}
    if has_roads:
        cols["log1p_dist_road_m"] = np.log1p(cov["dist_road_m"].to_numpy())
        ref = "tertiary"
        for c in ROAD_CLASSES:
            if c != ref:
                cols[f"road_class={c}"] = (cov["road_class"] == c).to_numpy().astype(float)
    else:
        cols["log1p_dist_poi_m"] = np.log1p(cov["dist_poi_m"].to_numpy())
    if has_landuse:
        for c in ("residential", "commercial", "industrial"):
            cols[f"landuse={c}"] = (cov["landuse"] == c).to_numpy().astype(float)
    cols["silence_zone"] = cov["silence"].to_numpy().astype(float)
    cols["log1p_poi_count"] = np.log1p(cov["poi_count"].to_numpy().astype(float))
    names = ["intercept"]
    mats = [np.ones(len(cov))]
    for name, v in cols.items():
        sd = float(v.std())
        if sd == 0.0:
            continue
        names.append(name)
        mats.append((v - v.mean()) / sd)
    return np.column_stack(mats), names


def _codes(values: pd.Series, order: list[str], name: str) -> NDArray[np.int64]:
    """Category → index in `order`; any value outside it (NaN, None, 'unavailable') is an error
    rather than a silently wrong stratum code."""
    mapped = values.map({v: k for k, v in enumerate(order)})
    bad = mapped.isna()
    if bad.any():
        seen = sorted({str(v) for v in values[bad].tolist()})
        raise ValueError(f"{name}: {int(bad.sum())} cell(s) with values outside {order}: {seen}")
    return mapped.to_numpy().astype(np.int64)


def strata_codes(
    cov: pd.DataFrame, has_roads: bool, has_landuse: bool = True
) -> tuple[NDArray[np.int64], list[str], str, tuple[int, int]]:
    """Post-stratum code a·n_b + b per cell, with a an ordered band and b a category.

    Roads and land use: road-distance band × land use. Roads without land use: road-distance
    band × silence zone (land use would be 'unavailable' everywhere). No roads: POI-density band
    × silence zone. Returns (codes, labels, description, (n_a, n_b)).
    """
    silence = (["False", "True"], ["other zone", "silence zone"])
    if has_roads:
        a, la = "road_band", [lbl for lbl, _, _ in ROAD_BANDS]
        shown_a = [f"{x} m" for x in la]
        if has_landuse:
            b, lb, shown_b = "landuse", list(LANDUSE_CLASSES), list(LANDUSE_CLASSES)
            desc = "road-distance band × OSM land use"
        else:
            b, (lb, shown_b) = "silence", silence
            desc = "road-distance band × silence zone"
    else:
        a, la = "poi_band", [lbl for lbl, _, _ in POI_BANDS]
        shown_a = [f"{x} POIs" for x in la]
        b, (lb, shown_b) = "silence", silence
        desc = "POI-density band × silence zone"
    ia = _codes(cov[a].map(lambda v: None if pd.isna(v) else str(v)), la, a)
    ib = _codes(cov[b].map(lambda v: None if pd.isna(v) else str(v)), lb, b)
    codes = (ia * len(lb) + ib).astype(np.int64)
    labels = [f"{x} × {y}" for x in shown_a for y in shown_b]
    return codes, labels, desc, (len(la), len(lb))


# --- per-city analysis --------------------------------------------------------------------------


def _r(x: float, nd: int = 4) -> float | None:
    return None if x is None or not np.isfinite(x) else round(float(x), nd)


def _ci(vals: list[float]) -> list[float | None]:
    v = np.asarray([x for x in vals if np.isfinite(x)])
    if not len(v):
        return [None, None]
    return [_r(float(np.percentile(v, 2.5))), _r(float(np.percentile(v, 97.5)))]


def _shares(values: pd.Series, order: list[str]) -> dict[str, float]:
    counts = values.astype(str).value_counts()
    total = float(len(values))
    return {k: round(float(counts.get(k, 0)) / total, 4) for k in order}


def compare_covariates(
    cov: pd.DataFrame, sampled: NDArray[np.bool_], layers: Layers
) -> dict[str, Any]:
    specs: list[tuple[str, list[str]]] = []
    if layers.has_roads:
        specs += [
            ("road_band", [lbl for lbl, _, _ in ROAD_BANDS]),
            ("road_class", list(ROAD_CLASSES)),
        ]
    if layers.has_landuse:
        specs.append(("landuse", list(LANDUSE_CLASSES)))
    specs += [("zone", list(ZONES)), ("poi_band", [lbl for lbl, _, _ in POI_BANDS])]
    out: dict[str, Any] = {}
    for col, order in specs:
        pop = _shares(cov[col], order)
        smp = _shares(cov.loc[sampled, col], order)
        tvd = 0.5 * sum(abs(pop[k] - smp[k]) for k in order)
        out[col] = {"population": pop, "sampled": smp, "tvd": round(tvd, 4)}
    numeric: dict[str, Any] = {}
    for col in ("dist_road_m", "poi_count", "dist_poi_m"):
        if cov[col].notna().any():
            numeric[col] = {
                "population_median": _r(float(cov[col].median()), 1),
                "sampled_median": _r(float(cov.loc[sampled, col].median()), 1),
            }
    out["numeric"] = numeric
    return out


def _quantiles(v: NDArray[np.float64]) -> dict[str, float | None]:
    qs = (0, 1, 5, 25, 50, 75, 95, 99, 100)
    return {f"p{q}": (float(f"{np.percentile(v, q):.3g}") if len(v) else None) for q in qs}


@dataclass
class CityData:
    city: CityDef
    cov: pd.DataFrame
    tc: TrackCells
    limits: dict[str, NDArray[np.float64]]
    design: NDArray[np.float64]
    design_names: list[str]
    strata: NDArray[np.int64]
    strata_labels: list[str]
    strata_desc: str
    strata_shape: tuple[int, int]


IPW_OK, IPW_FAILED, IPW_NOT_CONVERGED = 0, 1, 2
BOOT_KEYS = (
    "naive",
    "post_stratified",
    "post_stratified_collapsed",
    "ipw",
    "ipw_untrimmed",
    "n_sampled",
    "ps_failed",
    "psc_failed",
    "ipw_status",
)


def make_plan(cd: CityData, sampled: NDArray[np.bool_], min_n: int = MIN_STRATUM_N) -> Plan:
    """Estimable strata (≥ min_n sampled cells) and the collapsed grouping for one sample."""
    n_h = np.bincount(cd.strata[sampled], minlength=len(cd.strata_labels))
    groups, glabels = collapse_strata(n_h, cd.strata_shape, cd.strata_labels, min_n)
    g_n = np.bincount(groups, weights=n_h.astype(float), minlength=len(glabels))
    return Plan(n_h >= min_n, groups, glabels, g_n >= min_n)


def period_levels(
    cd: CityData, mult: NDArray[np.int64]
) -> tuple[tuple[str, NDArray[np.float64]], ...]:
    day, night = cell_levels(cd.tc, mult, len(cd.cov))
    return (("day", day), ("night", night))


def estimate_once(
    cd: CityData,
    mult: NDArray[np.int64],
    plans: dict[str, Plan] | None = None,
    shift_db: float = 0.0,
) -> dict[str, dict[str, float]]:
    """All estimators on one (re)sample. `plans` fixes the stratification (bootstrap: the
    full-data plan); without it the plan is derived from this sample. `shift_db` is added to
    every measured level before the over-limit test (calibration sensitivity)."""
    out: dict[str, dict[str, float]] = {}
    for period, lvl in period_levels(cd, mult):
        sampled = ~np.isnan(lvl)
        over = over_limit(np.nan_to_num(lvl + shift_db, nan=-np.inf), cd.limits[period]) & sampled
        plan = plans[period] if plans is not None else make_plan(cd, sampled)
        ps = post_stratify(cd.strata, cd.strata_labels, sampled, over, estimable=plan.estimable)
        psc = post_stratify(
            plan.groups[cd.strata],
            plan.group_labels,
            sampled,
            over,
            estimable=plan.group_estimable,
        )
        ipw, ipw_u, status = float("nan"), float("nan"), IPW_FAILED
        if sampled.sum() >= 2:
            try:
                fit = ipw_share(cd.design, sampled, over)
            except np.linalg.LinAlgError:
                fit = None
            if fit is not None:
                if fit.converged and np.isfinite(fit.estimate):
                    ipw, ipw_u, status = fit.estimate, fit.estimate_untrimmed, IPW_OK
                else:
                    status = IPW_NOT_CONVERGED
        out[period] = {
            "n_sampled": float(sampled.sum()),
            "n_over": float(over.sum()),
            "naive": naive_share(sampled, over),
            "post_stratified": ps.estimate,
            "unestimable_share": ps.unestimable_share,
            "post_stratified_collapsed": psc.estimate,
            "ps_failed": float(ps.failed),
            "psc_failed": float(psc.failed),
            "ipw": float(ipw),
            "ipw_untrimmed": float(ipw_u),
            "ipw_status": float(status),
        }
    return out


def full_data_plans(cd: CityData) -> dict[str, Plan]:
    ones = np.ones(len(cd.tc.tracks), dtype=np.int64)
    return {p: make_plan(cd, ~np.isnan(lvl)) for p, lvl in period_levels(cd, ones)}


def bootstrap(cd: CityData, n_boot: int, seed: int) -> dict[str, dict[str, list[float]]]:
    """Track-cluster bootstrap: draw len(tracks) tracks with replacement; each drawn track enters
    with its multiplicity (see TrackCells). Tracks are taken in sorted-id order, so the draw
    depends only on the seed.

    The post-stratified estimand is held fixed: every replicate uses the full-data set of
    estimable strata (and the full-data collapsed grouping). A replicate in which one of those
    strata has no sampled cell is a failed replicate for that estimator (NaN, counted), and the
    CI is conditional on success. IPW replicates whose fit fails or does not converge are
    likewise NaN and counted."""
    rng = np.random.default_rng(seed)
    t = len(cd.tc.tracks)
    plans = full_data_plans(cd)
    acc: dict[str, dict[str, list[float]]] = {p: {k: [] for k in BOOT_KEYS} for p in PERIODS}
    for _ in range(n_boot):
        mult = np.bincount(rng.integers(0, t, size=t), minlength=t).astype(np.int64)
        est = estimate_once(cd, mult, plans)
        for p in PERIODS:
            for k in acc[p]:
                acc[p][k].append(est[p][k])
    return acc


def prepare_city(snap: Path, city: CityDef) -> tuple[CityData, dict[str, Any], Layers]:
    grid = MetricGrid(city.utm_epsg)
    layers = load_layers(snap, city, grid)
    pts = load_points(snap / f"noisecapture_{city.id}.csv.gz")
    prepared = aggregate.prepare_points(pts, grid)

    # Production path for the headline cells (aggregate_cells + assign_zones, as build_cells).
    cells = aggregate.aggregate_cells(prepared, grid)
    zones = assign_zones(
        cells["x"].to_numpy(), cells["y"].to_numpy(), layers.sensitive_xy, layers.landuse
    )
    cells["zone"] = [z.value for z in zones.zone]

    ii, jj = bbox_cells(city, grid)
    n_bbox = len(ii)
    feature_xy = _feature_xy(layers)
    cx, cy = (ii + 0.5) * grid.cell_m, (jj + 0.5) * grid.cell_m
    sea = (
        sea_mask(cx, cy, feature_xy, grid.cell_m)
        if city.id in COAST_EAST
        else np.zeros(n_bbox, bool)
    )
    keys_bbox = {f"{a}:{b}" for a, b in zip(ii.tolist(), jj.tolist(), strict=True)}
    measured_keys = set(cells["cell_key"])
    sea_keys = {f"{a}:{b}" for a, b in zip(ii[sea].tolist(), jj[sea].tolist(), strict=True)}
    keep = ~sea | np.array(
        [f"{a}:{b}" in measured_keys for a, b in zip(ii.tolist(), jj.tolist(), strict=True)],
        dtype=bool,
    )
    extra = cells[~cells["cell_key"].isin(keys_bbox)]
    pop_i = np.concatenate([ii[keep], extra["i"].to_numpy().astype(np.int64)])
    pop_j = np.concatenate([jj[keep], extra["j"].to_numpy().astype(np.int64)])
    order = np.lexsort((pop_j, pop_i))
    cov = covariates(pop_i[order], pop_j[order], grid, layers)
    index = {k: n for n, k in enumerate(cov["cell_key"].tolist())}
    tc = track_cells(prepared, index)
    limits = {
        p: cov["zone"]
        .map(lambda z, p=p: LIMITS[ZoneClass(z)].for_period(p))
        .to_numpy()
        .astype(float)
        for p in PERIODS
    }
    design, names = design_matrix(cov, layers.has_roads, layers.has_landuse)
    codes, labels, desc, shape = strata_codes(cov, layers.has_roads, layers.has_landuse)
    cd = CityData(city, cov, tc, limits, design, names, codes, labels, desc, shape)

    population = {
        "name": "cells in the bbox",
        "definition": (
            "every 150 m cell of the pipeline grid (ml/grid.py, EPSG:"
            f"{city.utm_epsg}) whose centre lies inside the city's lon/lat bbox "
            f"{list(city.bbox)}"
            + (
                "; minus cells whose centre lies more than "
                f"{SEA_MARGIN_CELLS} cell ({SEA_MARGIN_CELLS * grid.cell_m:g} m) east of the "
                "easternmost mapped OSM feature (road vertex, land-use vertex or POI) within "
                f"±{SEA_WINDOW_ROWS * grid.cell_m:g} m of its latitude (treated as Bay of Bengal)"
                if city.id in COAST_EAST
                else "; no cells excluded (inland city)"
            )
            + "; measured cells are always kept"
        ),
        "not_a_city_boundary": (
            "the bbox is a lon/lat rectangle, not a municipal boundary: it includes peri-urban "
            "land, lakes, tanks and rivers. No water layer is in the committed snapshots, so "
            "inland water is not masked"
        ),
        "n_cells_bbox": n_bbox,
        "n_excluded_as_sea": len(sea_keys - measured_keys),
        "n_measured_cells_in_sea_mask_kept": len(sea_keys & measured_keys),
        "n_measured_cells_outside_bbox_added": len(extra),
        "n_cells": len(cov),
        "area_km2": round(len(cov) * grid.cell_m**2 / 1e6, 1),
    }
    support = outcome_support(prepared, index)
    return (
        cd,
        {"population": population, "cells": cells, "pts": pts, "support": support},
        layers,
    )


def outcome_support(prepared: pd.DataFrame, index: dict[str, int]) -> dict[str, Any]:
    """What a sampled cell's period level rests on: tracks, samples and recording time.

    Recording time of a (track, cell, period) pass = last minus first sample time; a cell's
    time is the sum over its passes (passes of one track on different days are counted as
    the span between them, so this is an upper bound for multi-day passes of one track)."""
    p = prepared.assign(
        key=[
            f"{a}:{b}" for a, b in zip(prepared["i"].tolist(), prepared["j"].tolist(), strict=True)
        ]
    )
    p = p[p["key"].isin(list(index))]
    per_pass = p.groupby(["key", "period", "track"], sort=True).agg(
        n=("laeq", "size"), t0=("t", "min"), t1=("t", "max")
    )
    per_pass["sec"] = (per_pass["t1"] - per_pass["t0"]).dt.total_seconds()
    per_cell = per_pass.groupby(level=["key", "period"]).agg(
        tracks=("n", "size"), samples=("n", "sum"), seconds=("sec", "sum")
    )
    out: dict[str, Any] = {}
    for period in PERIODS:
        c = (
            per_cell.xs(period, level="period")
            if period in per_cell.index.get_level_values("period")
            else per_cell.iloc[0:0]
        )
        out[period] = {
            "n_cells": len(c),
            "single_track_share": _r(float((c["tracks"] == 1).mean())) if len(c) else None,
            "median_tracks": _r(float(c["tracks"].median()), 1) if len(c) else None,
            "median_samples": _r(float(c["samples"].median()), 1) if len(c) else None,
            "median_recording_seconds": _r(float(c["seconds"].median()), 1) if len(c) else None,
            "p90_recording_seconds": (
                _r(float(np.percentile(c["seconds"], 90)), 1) if len(c) else None
            ),
        }
    return out


def reproduce(
    cd: CityData, cells: pd.DataFrame, pts: pd.DataFrame, expected: dict[str, Any] | None
) -> dict[str, Any]:
    """Headline counts two ways: (a) the production aggregate_cells path with validation.headline's
    rule, (b) this module's per-track rebuild; both against results.json."""
    prod: dict[str, Any] = {
        "n_points": len(pts),
        "n_tracks": int(pts["track"].nunique()),
        "n_cells_measured": len(cells),
    }
    for p in PERIODS:
        lim = cells["zone"].map(lambda z, p=p: LIMITS[ZoneClass(z)].for_period(p))
        m = cells[f"laeq_{p}"].round(1)
        has = m.notna()
        prod[p] = {"n_measured_cells": int(has.sum()), "n_over_limit": int((has & (m > lim)).sum())}
    mult = np.ones(len(cd.tc.tracks), dtype=np.int64)
    day, night = cell_levels(cd.tc, mult, len(cd.cov))
    fast: dict[str, Any] = {"n_cells_measured": int((~np.isnan(day) | ~np.isnan(night)).sum())}
    idx = cd.cov.set_index("cell_key").index
    mismatch = 0
    for p, lvl in (("day", day), ("night", night)):
        s = ~np.isnan(lvl)
        fast[p] = {
            "n_measured_cells": int(s.sum()),
            "n_over_limit": int(
                (over_limit(np.nan_to_num(lvl, nan=-np.inf), cd.limits[p]) & s).sum()
            ),
        }
        ref = pd.Series(lvl, index=idx).reindex(cells["cell_key"]).round(1).to_numpy()
        mine = cells[f"laeq_{p}"].round(1).to_numpy()
        mismatch += int((~((ref == mine) | (np.isnan(ref) & np.isnan(mine)))).sum())
    out: dict[str, Any] = {
        "production_path": prod,
        "bootstrap_rebuild_path": fast,
        "cell_levels_differing_at_0.1_dB": mismatch,
    }
    if expected:
        want = {
            "n_points": expected.get("n_points"),
            "n_tracks": expected.get("n_tracks"),
            "n_cells_measured": expected.get("n_cells_measured"),
            **{
                p: {
                    "n_measured_cells": expected.get(p, {}).get("n_measured_cells"),
                    "n_over_limit": expected.get(p, {}).get("n_over_limit"),
                }
                for p in PERIODS
            },
        }
        out["results_json_headline"] = want
        out["matches_results_json"] = bool(
            prod == want
            and all(fast[p] == want[p] for p in PERIODS)
            and fast["n_cells_measured"] == want["n_cells_measured"]
        )
    else:
        out["matches_results_json"] = None
    return out


def _boot_summary(b: dict[str, list[float]]) -> dict[str, Any]:
    status = np.asarray(b["ipw_status"])
    return {
        "replicates": len(b["naive"]),
        "post_stratified_failed": int(np.sum(b["ps_failed"])),
        "post_stratified_collapsed_failed": int(np.sum(b["psc_failed"])),
        "ipw_fit_failed": int((status == IPW_FAILED).sum()),
        "ipw_not_converged": int((status == IPW_NOT_CONVERGED).sum()),
        "valid": {
            k: int(np.isfinite(np.asarray(b[k])).sum())
            for k in (
                "naive",
                "post_stratified",
                "post_stratified_collapsed",
                "ipw",
                "ipw_untrimmed",
            )
        },
        "sampled_cells_range": [int(np.min(b["n_sampled"])), int(np.max(b["n_sampled"]))],
        "ci_conditional_on": (
            "successful replicates: post-stratified replicates fail when a stratum of the "
            "full-data estimable set has no sampled cell; IPW replicates fail when the logistic "
            "fit is singular or does not converge"
        ),
    }


def _bounds(ps: PostStrat) -> list[float | None]:
    return [_r(ps.bounds[0]), _r(ps.bounds[1])]


BOUNDS_NOTE = (
    "bounds over unestimable strata: those strata set to 0% / 100% over; missing at random is "
    "still assumed inside the estimable strata, and the bounds exclude sampling error"
)
CI_NOTE = (
    "2.5th-97.5th percentile of the track-cluster bootstrap. Few effective tracks and a share "
    "near 100% make percentile intervals likely too narrow; an upper end of 100% means the "
    "bootstrap cannot exclude every cell being over, not that every cell is over"
)


def _naive_block(
    lvl: NDArray[np.float64],
    sampled: NDArray[np.bool_],
    over: NDArray[np.bool_],
    limits: NDArray[np.float64],
    boot_naive: list[float],
) -> dict[str, Any]:
    n = int(sampled.sum())
    p = naive_share(sampled, over)
    margin = np.round(lvl[sampled], 1) - limits[sampled]
    v = np.asarray([x for x in boot_naive if np.isfinite(x)])
    binom_var = p * (1.0 - p) / n if n else float("nan")
    deff = float(np.var(v, ddof=1) / binom_var) if len(v) > 1 and binom_var > 0 else float("nan")
    n_eff = n / deff if np.isfinite(deff) and deff > 0 else float("nan")
    lo, hi = wilson(p, n_eff)
    return {
        "estimate": _r(p),
        "ci95": _ci(boot_naive),
        "ci95_note": CI_NOTE,
        "scope": "sampled cells only (along measured routes); equals the headline share",
        "n_not_over": n - int(over.sum()),
        "median_margin_over_limit_db": _r(float(np.median(margin)), 1) if n else None,
        "design_effect_bootstrap": _r(deff, 2),
        "effective_n_cells": _r(n_eff, 1),
        "wilson95_design_effect_adjusted": [_r(lo), _r(hi)],
        "wilson_note": (
            "Wilson score interval on n / design effect, design effect = bootstrap variance of "
            "the naive share ÷ p(1-p)/n; undefined when p is 0 or 1"
        ),
    }


def _track_support(tc: TrackCells, period_index: int) -> dict[str, Any]:
    samples = tc.period_samples[:, period_index]
    cells = np.bincount(tc.track[tc.period == period_index], minlength=len(tc.tracks))
    return {
        "n_tracks": int((samples > 0).sum()),
        "kish_ess_tracks_by_samples": _r(kish_ess(samples), 1),
        "kish_ess_tracks_by_cells": _r(kish_ess(cells), 1),
        "definition": (
            "Kish effective number of tracks (Σ s)² / Σ s², s = a track's share of the period's "
            "samples (by_samples) or of its sampled cells (by_cells); the bootstrap resamples "
            "tracks, so this, not the cell count, bounds how much information the CIs rest on"
        ),
    }


def _levels_by_band(
    cov: pd.DataFrame, lvl: NDArray[np.float64], sampled: NDArray[np.bool_]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    bands = cov["road_band"].to_numpy()
    for label, _, _ in ROAD_BANDS:
        m = sampled & (bands == label)
        out[label] = {
            "n_sampled_cells": int(m.sum()),
            "median_laeq_db": _r(float(np.median(np.round(lvl[m], 1))), 1) if m.any() else None,
        }
    return out


def analyse_city(
    snap: Path, city: CityDef, expected: dict[str, Any] | None, n_boot: int, seed: int
) -> dict[str, Any]:
    cd, extra, layers = prepare_city(snap, city)
    cells, pts = extra["cells"], extra["pts"]
    cov = cd.cov
    ones = np.ones(len(cd.tc.tracks), dtype=np.int64)
    day, night = cell_levels(cd.tc, ones, len(cov))
    sampled_any = ~np.isnan(day) | ~np.isnan(night)
    plans = full_data_plans(cd)

    log.info(
        "%s: %d population cells, %d sampled; bootstrap %d",
        city.id,
        len(cov),
        sampled_any.sum(),
        n_boot,
    )
    boot = bootstrap(cd, n_boot, seed)

    estimates: dict[str, Any] = {}
    overlap: dict[str, Any] = {}
    for pi, (period, lvl) in enumerate((("day", day), ("night", night))):
        sampled = ~np.isnan(lvl)
        over = over_limit(np.nan_to_num(lvl, nan=-np.inf), cd.limits[period]) & sampled
        plan = plans[period]
        ps = post_stratify(cd.strata, cd.strata_labels, sampled, over)
        psc = post_stratify(
            plan.groups[cd.strata],
            plan.group_labels,
            sampled,
            over,
            estimable=plan.group_estimable,
        )
        ipw = ipw_share(cd.design, sampled, over)
        b = boot[period]
        estimates[period] = {
            "n_sampled_cells": int(sampled.sum()),
            "n_over_limit": int(over.sum()),
            "naive": _naive_block(lvl, sampled, over, cd.limits[period], b["naive"]),
            "tracks": _track_support(cd.tc, pi),
            "post_stratified": {
                "estimate": _r(ps.estimate),
                "ci95": _ci(b["post_stratified"]),
                "strata": cd.strata_desc,
                "n_strata": ps.n_strata,
                "n_strata_estimable": ps.n_estimable,
                "min_sampled_cells_per_stratum": MIN_STRATUM_N,
                "unestimable_population_share": _r(ps.unestimable_share),
                "unsampled_population_share": _r(ps.unsampled_share),
                "unestimable_rule": (
                    f"strata with fewer than {MIN_STRATUM_N} sampled cells (including none) are "
                    "left out of the estimate and covered only by the bounds"
                ),
                "scope": (
                    f"cells in the bbox that lie in strata with ≥ {MIN_STRATUM_N} sampled cells"
                ),
                "bounds_over_unestimable_strata": _bounds(ps),
                "bounds_note": BOUNDS_NOTE,
                "table": ps.table,
                "collapsed": {
                    "estimate": _r(psc.estimate),
                    "ci95": _ci(b["post_stratified_collapsed"]),
                    "rule": (
                        "within each category, thin strata are merged with adjacent bands (in "
                        f"band order) until each group has ≥ {MIN_STRATUM_N} sampled cells; a "
                        "short tail joins the previous group; a category with fewer than "
                        f"{MIN_STRATUM_N} sampled cells in all bands stays unestimable. Merging "
                        "assumes adjacent bands share an over-limit rate"
                    ),
                    "n_groups": psc.n_strata,
                    "n_groups_estimable": psc.n_estimable,
                    "unestimable_population_share": _r(psc.unestimable_share),
                    "bounds_over_unestimable_strata": _bounds(psc),
                    "groups": psc.table,
                },
            },
            "ipw": {
                "estimate": _r(ipw.estimate),
                "ci95": _ci(b["ipw"]),
                "estimate_untrimmed": _r(ipw.estimate_untrimmed),
                "ci95_untrimmed": _ci(b["ipw_untrimmed"]),
                "model": "logistic P(sampled | covariates), Newton–Raphson, ridge "
                f"{RIDGE:g} on standardised non-intercept coefficients",
                "ridge_note": (
                    f"a ridge of {RIDGE:g} on standardised coefficients with tens of thousands "
                    "of cells is effectively unpenalised; it only keeps rare categories finite"
                ),
                "covariates": cd.design_names[1:],
                "coefficients_standardised": {
                    n: _r(float(v), 3) for n, v in zip(cd.design_names, ipw.beta, strict=True)
                },
                "converged": ipw.converged,
                "trim": f"weights capped at their {TRIM_PERCENTILE:g}th percentile",
                "weight_cap": _r(ipw.cap, 1),
                "n_weights_trimmed": ipw.n_trimmed,
                "max_weight_after_trim": _r(ipw.max_weight, 1),
                "max_weight_untrimmed": _r(ipw.max_weight_untrimmed, 1),
                "effective_sample_size": _r(ipw.ess, 1),
                "effective_sample_size_untrimmed": _r(ipw.ess_untrimmed, 1),
                "scope": "all cells in the bbox, extrapolating through the logistic model",
            },
            "bootstrap": _boot_summary(b),
        }
        if period == "night":
            estimates[period]["warning"] = NIGHT_WARNING
        p = ipw.propensity
        min_sampled = float(p[sampled].min())
        overlap[period] = {
            "propensity_sampled": _quantiles(p[sampled]),
            "propensity_unsampled": _quantiles(p[~sampled]),
            "population_share_below_min_sampled_propensity": _r(float((p < min_sampled).mean())),
            "population_share_in_unestimable_strata": _r(ps.unestimable_share),
            "population_share_in_strata_without_sampled_cells": _r(ps.unsampled_share),
        }

    calibration: dict[str, Any] = {}
    for shift in CALIBRATION_SHIFTS_DB:
        est = estimate_once(cd, ones, plans, shift_db=shift)
        calibration[f"{shift:+g} dB"] = {
            "shift_db": shift,
            **{
                p: {
                    "n_over_limit": int(est[p]["n_over"]),
                    "naive": _r(est[p]["naive"]),
                    "post_stratified": _r(est[p]["post_stratified"]),
                    "post_stratified_collapsed": _r(est[p]["post_stratified_collapsed"]),
                    "ipw": _r(est[p]["ipw"]),
                    "ipw_untrimmed": _r(est[p]["ipw_untrimmed"]),
                }
                for p in PERIODS
            },
        }

    sensitivity: dict[str, Any] = {}
    order = sorted(
        range(len(cd.tc.tracks)), key=lambda k: (-int(cd.tc.samples[k]), str(cd.tc.tracks[k]))
    )
    for k in SENSITIVITY_DROP:
        mult = np.ones(len(cd.tc.tracks), dtype=np.int64)
        dropped = order[:k]
        mult[dropped] = 0
        est = estimate_once(cd, mult)
        sensitivity[f"drop_top_{k}"] = {
            "dropped_tracks": [str(cd.tc.tracks[d]) for d in dropped],
            "dropped_samples": int(cd.tc.samples[dropped].sum()),
            **{
                p: {
                    "n_sampled_cells": int(est[p]["n_sampled"]),
                    "n_over_limit": int(est[p]["n_over"]),
                    "naive": _r(est[p]["naive"]),
                    "post_stratified": _r(est[p]["post_stratified"]),
                    "unestimable_population_share": _r(est[p]["unestimable_share"]),
                    "ipw": _r(est[p]["ipw"]),
                }
                for p in PERIODS
            },
        }

    return {
        "layers": {
            "roads": layers.has_roads,
            "landuse": layers.has_landuse,
            "pois": bool(len(layers.poi_xy)),
            "note": (
                "roads snapshot holds only OSM motorway/trunk/primary/secondary/tertiary (links "
                "merged into their class); minor and residential streets are absent, so "
                "'distance to nearest road' means distance to the nearest MAJOR road"
                if layers.has_roads
                else "no OSM roads or land-use snapshot for this city (Overpass timeouts); only "
                "POI density, distance to the nearest POI and the silence-zone flag are available, "
                "and every non-silence cell is zoned residential by assumption"
            ),
        },
        "population": extra["population"],
        "reproduction": reproduce(cd, cells, pts, expected),
        "cleaning_idempotent": cleaning_is_idempotent(snap / f"noisecapture_{city.id}.csv.gz"),
        "covariates": compare_covariates(cov, sampled_any, layers),
        "outcome_support": extra["support"],
        "sampled_day_level_by_road_band": (
            _levels_by_band(cov, day, ~np.isnan(day)) if layers.has_roads else None
        ),
        "estimates": estimates,
        "overlap": overlap,
        "calibration_sensitivity": calibration,
        "sensitivity": sensitivity,
        "n_tracks": len(cd.tc.tracks),
    }


def run(data_dir: Path, n_boot: int = N_BOOTSTRAP, seed: int = BOOTSTRAP_SEED) -> dict[str, Any]:
    snap = data_dir / "snapshots"
    manifest: dict[str, Any] = json.loads((snap / "manifest.json").read_text("utf-8"))
    hashes = verify_snapshots(snap, manifest)
    results_path = data_dir / "validation" / "results.json"
    results = json.loads(results_path.read_text("utf-8")) if results_path.exists() else {}
    sha, sha_src = git_sha()
    out: dict[str, Any] = {
        "schema": SCHEMA,
        "provenance": {
            "code_version": {"git_sha": sha, "source": sha_src},
            "python": platform.python_version(),
            "packages": {p: package_version(p) for p in PACKAGES},
            "seeds": {"bootstrap_track_resample": seed},
            "bootstraps": n_boot,
            "snapshots": dict(sorted(hashes.items())),
            "snapshots_verified_against": "data/snapshots/manifest.json",
            "crowd_source": "noisecapture-india (committed snapshot CSVs; no app contributions)",
        },
        "method": {
            "outcome": (
                "cell over its zone's limit: measured Leq (0.1 dB) > limit, imputed levels never "
                "used"
            ),
            "outcome_note": OUTCOME_NOTE,
            "assumption": ASSUMPTION,
            "population": "cells in the bbox (a lon/lat rectangle, not a municipal boundary)",
            "bootstrap": (
                "track-cluster bootstrap: resample all tracks with replacement, rebuild sampled "
                "cells and their levels from the resampled tracks; a track drawn m times enters "
                "each cell's track-weighted Leq with weight m (equivalent to m separate groups) "
                "and is never given a new id or counted as m distinct tracks; 95% CI = 2.5th and "
                "97.5th percentiles; the same seed is used for each city. Post-stratification "
                "holds the full-data estimable strata (and collapsed groups) fixed in every "
                "replicate; a replicate where one of them has no sampled cell is counted as failed "
                "and the CI is conditional on the successful replicates. IPW replicates whose fit "
                "fails or does not converge are counted and excluded likewise"
            ),
            "ci_note": CI_NOTE,
            "min_sampled_cells_per_stratum": MIN_STRATUM_N,
            "calibration_shifts_db": list(CALIBRATION_SHIFTS_DB),
            "determinism": (
                "output is identical across runs at a fixed commit and environment; provenance "
                "embeds the git SHA (DECIBREATH_GIT_SHA if set, else git rev-parse HEAD), Python and "
                "package versions, which change with them"
            ),
            "road_bands_m": [lbl for lbl, _, _ in ROAD_BANDS],
            "poi_radius_m": POI_RADIUS_M,
            "poi_bands": [lbl for lbl, _, _ in POI_BANDS],
            "ipw_trim_percentile": TRIM_PERCENTILE,
            "ridge": RIDGE,
            "sensitivity": "drop the 1, 3, 5 tracks with the most samples and re-estimate",
        },
        "cities": {},
    }
    for city in CITIES.values():
        expected = results.get("cities", {}).get(city.id, {}).get("headline")
        out["cities"][city.id] = analyse_city(snap, city, expected, n_boot, seed)
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Selection-bias analysis from the committed snapshots")
    ap.add_argument("--data-dir", type=Path, default=Path("../data"))
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--bootstraps", type=int, default=N_BOOTSTRAP)
    ap.add_argument("--seed", type=int, default=BOOTSTRAP_SEED)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    res = run(args.data_dir, args.bootstraps, args.seed)
    out = args.out or args.data_dir / "validation" / "selection_bias.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    bad = [
        c for c, v in res["cities"].items() if v["reproduction"]["matches_results_json"] is False
    ]
    for c in bad:
        print(f"{c}: cells/levels do NOT reproduce the results.json headline", file=sys.stderr)
    return 2 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
