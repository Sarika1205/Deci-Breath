"""Ground-truth field campaign: site selection, frozen model predictions, evaluation.

    # 1. choose sites (deterministic for a given seed and snapshot)
    python -m decibreath.field.campaign plan --data-dir data --city chennai --n 36 --seed 1 \
        --out data/field/site_plan.csv
    # 2. freeze the model's predictions at those sites BEFORE measuring — both exports:
    #    (a) what the app shows (masked where its uncertainty > 4.5 dB)
    python -m decibreath.field.campaign predict --sites data/field/site_plan.csv \
        --field-sites data/field/field_sites.csv \
        --base-url https://deci-breath.onrender.com --out data/field/predictions.csv
    #    (b) the unmasked Gaussian-process posterior, rebuilt from the snapshots (no database;
    #        needs scikit-learn — CI runs it: .github/workflows/field-predictions.yml)
    python -m decibreath.field.campaign predict-offline --data-dir data \
        --sites data/field/site_plan.csv --field-sites data/field/field_sites.csv \
        --out data/field/predictions_offline.csv
    # 3. after the campaign
    python -m decibreath.field.campaign evaluate --visits data/field/field_visits.csv \
        --predictions data/field/predictions.csv \
        --predictions-offline data/field/predictions_offline.csv --plan data/field/site_plan.csv \
        --sites data/field/field_sites.csv --out data/field/field_results.json

The plan uses only snapshot data (NoiseCapture cells, OSM roads / land use / sensitive POIs,
CPCB stations). It does not need the database or the Gaussian-process model: strata are data
status (measured / near measured / no data), legal zone class and distance to a major road, plus
the measured-level band where a cell has measurements. Model predictions enter at step 2.

`--field-sites` is optional: rows in it (e.g. the surveyed position of a CPCB monitor, recorded
before predictions are frozen) replace the plan's coordinates for those sites.
"""

import argparse
import gzip
import json
import math
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from shapely import STRtree, points
from shapely.geometry import shape

from decibreath.cities import CITIES, CityDef
from decibreath.field._schema import Col, SchemaError, load, sha256_of
from decibreath.legal import LIMITS, ZoneClass, period_of
from decibreath.ml import aggregate
from decibreath.ml.acoustics import exposure_leq
from decibreath.ml.grid import MetricGrid
from decibreath.ml.zoning import assign_zones

TZ = "Asia/Kolkata"
STATUSES = ("measured", "near_measured", "no_data")
ZONES = tuple(
    z.value
    for z in (ZoneClass.silence, ZoneClass.residential, ZoneClass.commercial, ZoneClass.industrial)
)
ROAD_BANDS = ((50.0, "0-50m"), (200.0, "50-200m"), (1000.0, ">200m"))
LEVEL_BANDS = ((55.0, "<55"), (65.0, "55-65"), (75.0, "65-75"), (math.inf, ">=75"))
MIN_VISIT_MIN = 15.0
Z90 = 1.6448536269514722

# --------------------------------------------------------------------------- snapshot → cells


def _geojson(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    feats: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))["features"]
    return feats


def road_band(dist_m: float) -> str:
    if not np.isfinite(dist_m):
        return "unknown"
    for edge, label in ROAD_BANDS:
        if dist_m <= edge:
            return label
    return ">1000m"


def level_band(level: float) -> str:
    if level is None or not np.isfinite(level):
        return "unmeasured"
    for edge, label in LEVEL_BANDS:
        if level < edge:
            return label
    return LEVEL_BANDS[-1][1]


def candidate_cells(
    data_dir: Path, city: CityDef, near_m: float = 450.0, max_road_m: float = 1000.0
) -> pd.DataFrame:
    """Every 150 m grid cell in the city bbox that is within `max_road_m` of a mapped major road
    (this drops the sea and large empty tracts), with zone, road distance and data status."""
    snap = data_dir / "snapshots"
    grid = MetricGrid(city.utm_epsg)
    w, s, e, n = city.bbox
    corners_x, corners_y = grid.to_xy(np.array([w, e, w, e]), np.array([s, s, n, n]))
    i0, j0 = grid.cell_index(np.array([corners_x.min()]), np.array([corners_y.min()]))
    i1, j1 = grid.cell_index(np.array([corners_x.max()]), np.array([corners_y.max()]))
    gi, gj = np.meshgrid(np.arange(i0[0], i1[0] + 1), np.arange(j0[0], j1[0] + 1))
    ii, jj = gi.ravel(), gj.ravel()
    x, y = (ii + 0.5) * grid.cell_m, (jj + 0.5) * grid.cell_m
    lon, lat = grid.to_lonlat(x, y)
    inside = (lon >= w) & (lon <= e) & (lat >= s) & (lat <= n)
    cells = pd.DataFrame({"i": ii, "j": jj, "x": x, "y": y, "lon": lon, "lat": lat})[inside]
    cells = cells.reset_index(drop=True)
    pts = points(np.column_stack([cells["x"], cells["y"]]))

    roads = _geojson(snap / f"osm_{city.id}_roads.geojson")
    if roads:
        geoms = [grid.wgs84_to_utm(shape(f["geometry"])) for f in roads]
        tree = STRtree(geoms)
        (p_idx, r_idx), dist = tree.query_nearest(
            pts, max_distance=max_road_m, return_distance=True, all_matches=False
        )
        d = np.full(len(cells), np.inf)
        rname = np.full(len(cells), "", dtype=object)
        rclass = np.full(len(cells), "", dtype=object)
        d[p_idx] = dist
        rname[p_idx] = [roads[k]["properties"].get("name") or "" for k in r_idx]
        rclass[p_idx] = [roads[k]["properties"].get("highway") or "" for k in r_idx]
        cells["road_dist_m"], cells["road_name"], cells["road_class"] = d, rname, rclass
        cells = cells[np.isfinite(cells["road_dist_m"])].reset_index(drop=True)
    else:
        cells["road_dist_m"], cells["road_name"], cells["road_class"] = np.nan, "", ""
    cells["road_band"] = [road_band(v) for v in cells["road_dist_m"]]

    pois = [
        f["geometry"]["coordinates"]
        for f in _geojson(snap / f"osm_{city.id}_pois.geojson")
        if f["properties"].get("sensitive")
    ]
    if pois:
        arr = np.asarray(pois, dtype=float)
        s_xy = np.column_stack(grid.to_xy(arr[:, 0], arr[:, 1]))
    else:
        s_xy = np.empty((0, 2))
    landuse = [
        (grid.wgs84_to_utm(shape(f["geometry"])), ZoneClass(f["properties"]["zone"]))
        for f in _geojson(snap / f"osm_{city.id}_landuse.geojson")
    ]
    z = assign_zones(cells["x"].to_numpy(), cells["y"].to_numpy(), s_xy, landuse)
    cells["zone"] = [v.value for v in z.zone]
    cells["zone_basis"] = z.basis

    measured = measured_cells(snap / f"noisecapture_{city.id}.csv.gz", grid)
    cells = cells.merge(
        measured[["i", "j", "laeq_day", "laeq_night", "n_tracks"]], on=["i", "j"], how="left"
    )
    cells["n_tracks"] = cells["n_tracks"].fillna(0).astype(int)
    is_meas = cells["laeq_day"].notna() | cells["laeq_night"].notna()
    if is_meas.any():
        tree_m = cKDTree(cells.loc[is_meas, ["x", "y"]].to_numpy())
        dist_m, _ = tree_m.query(cells[["x", "y"]].to_numpy())
    else:
        dist_m = np.full(len(cells), np.inf)
    cells["data_status"] = np.where(
        is_meas, "measured", np.where(dist_m <= near_m, "near_measured", "no_data")
    )
    cells["level_band"] = [
        level_band(d) if st == "measured" else "unmeasured"
        for d, st in zip(cells["laeq_day"], cells["data_status"], strict=True)
    ]
    cells["cell_key"] = [f"{a}:{b}" for a, b in zip(cells["i"], cells["j"], strict=True)]
    return cells


def snapshot_points(path: Path) -> pd.DataFrame:
    """NoiseCapture snapshot rows as the pipeline sees them after `decibreath load`: lon, lat,
    local time, LAeq (offset 0 for NoiseCapture), track. Ordered like
    `validation.load_snapshot_points` (track, time, file order) so cells come out in the same
    order and the GP's hyper-parameter subsample, when one is drawn, is the same."""
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        df = pd.read_csv(fh, dtype={"track": str})
    df["t"] = pd.to_datetime(df["time"], utc=True).dt.tz_convert(TZ)
    df = df.sort_values(["track", "t"], kind="stable").reset_index(drop=True)
    return df[["lon", "lat", "t", "laeq", "track"]]


def measured_cells(path: Path, grid: MetricGrid) -> pd.DataFrame:
    return aggregate.aggregate_cells(aggregate.prepare_points(snapshot_points(path), grid), grid)


# --------------------------------------------------------------------------- selection


def _allocate(sizes: dict[str, int], n: int) -> dict[str, int]:
    """Equal allocation across strata (oversamples rare strata on purpose), capped by stratum
    size; leftovers go to the largest strata first."""
    alloc = dict.fromkeys(sizes, 0)
    remaining = n
    while remaining > 0:
        open_ = [k for k in sizes if alloc[k] < sizes[k]]
        if not open_:
            break
        open_.sort(key=lambda k: (alloc[k], -sizes[k], k))
        alloc[open_[0]] += 1
        remaining -= 1
    return alloc


def _far_enough(xy: np.ndarray, chosen: list[np.ndarray], min_m: float) -> np.ndarray:
    if not chosen:
        return np.ones(len(xy), dtype=bool)
    c = np.vstack(chosen)
    d = np.sqrt(((xy[:, None, :] - c[None, :, :]) ** 2).sum(axis=2)).min(axis=1)
    return d >= min_m


def cpcb_sites(data_dir: Path, city: CityDef) -> pd.DataFrame:
    st = pd.read_csv(data_dir / "snapshots" / "cpcb_stations.csv")
    return st[(st["city"] == city.cpcb_name) & st["lat"].notna() & st["lon"].notna()]


def plan_sites(
    cells: pd.DataFrame,
    stations: pd.DataFrame,
    city: CityDef,
    n: int,
    seed: int,
    n_cpcb: int = 5,
    min_spacing_m: float = 1000.0,
    reserve_spacing_m: float = 300.0,
) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    grid = MetricGrid(city.utm_epsg)
    prefix = city.id[:3].upper()
    rows: list[dict[str, Any]] = []
    chosen: list[np.ndarray] = []

    # 1. Sites near CPCB monitors, cycling through zone classes so each class appears once first.
    #    "Near", not "co-located": the coordinates are geocoded locality centroids until the
    #    team finds the monitor and records its GPS position (field_sites.csv).
    st = stations.sample(frac=1.0, random_state=seed).reset_index(drop=True)
    picked: list[int] = []
    while len(picked) < min(n_cpcb, len(st)):
        for zone in ZONES:
            idx = [k for k in st.index[st["zone"] == zone] if k not in picked]
            if idx and len(picked) < n_cpcb:
                picked.append(idx[0])
    for k in picked:
        r = st.loc[k]
        sx, sy = grid.to_xy(np.array([r["lon"]]), np.array([r["lat"]]))
        ci, cj = grid.cell_index(sx, sy)
        key = f"{int(ci[0])}:{int(cj[0])}"
        match = cells[cells["cell_key"] == key]
        base = match.iloc[0].to_dict() if len(match) else {}
        chosen.append(np.array([[sx[0], sy[0]]]))
        rows.append(
            {
                **{
                    c: base.get(c)
                    for c in (
                        "road_dist_m",
                        "road_name",
                        "road_class",
                        "road_band",
                        "data_status",
                        "level_band",
                        "laeq_day",
                        "laeq_night",
                        "n_tracks",
                    )
                },
                "role": "cpcb",
                "cell_key": key,
                "lat": float(r["lat"]),
                "lon": float(r["lon"]),
                "zone": r["zone"],
                "zone_basis": "cpcb-station",
                "stratum": "cpcb",
                "cpcb_station": r["station"],
                "notes": "Near CPCB monitor. Coordinates geocoded from the station's locality "
                "name, not surveyed: find the actual monitor, record its GPS position in "
                "field_sites.csv and re-export predictions BEFORE any visit.",
            }
        )

    # 2. Stratified sites: data status × zone; road band (and level band) cycled within.
    pool = cells.copy()
    pool["stratum"] = pool["data_status"] + "|" + pool["zone"]
    pool["secondary"] = pool["road_band"] + "|" + pool["level_band"]
    sizes = {k: int(v) for k, v in pool["stratum"].value_counts().items()}
    order = [f"{s}|{z}" for s in STATUSES for z in ZONES if f"{s}|{z}" in sizes]
    alloc = _allocate({k: sizes[k] for k in order}, n - len(rows))
    xy_all = pool[["x", "y"]].to_numpy()
    primaries: list[tuple[str, int, str]] = []
    shortfall = 0
    for stratum in order:
        sub = pool.index[pool["stratum"] == stratum].to_numpy()
        secondaries = sorted(pool.loc[sub, "secondary"].unique())
        rng.shuffle(secondaries)
        got, misses = 0, 0
        while got < alloc[stratum] and misses < len(secondaries):
            for sec in list(secondaries):
                if got >= alloc[stratum]:
                    break
                cand = sub[pool.loc[sub, "secondary"].to_numpy() == sec]
                cand = cand[_far_enough(xy_all[cand], chosen, min_spacing_m)]
                if len(cand) == 0:
                    misses += 1
                    secondaries.remove(sec)
                    continue
                pick = int(rng.choice(cand))
                chosen.append(xy_all[[pick]])
                primaries.append((stratum, pick, sec))
                got += 1
        shortfall += alloc[stratum] - got

    reserve_xy: list[np.ndarray] = []
    exhausted: list[tuple[int, str, str]] = []  # (row position, stratum, secondary)
    for stratum, pick, sec in primaries:
        r = pool.loc[pick]
        rows.append({**r.to_dict(), "role": "primary", "cpcb_station": "", "notes": ""})
        cand = pool.index[(pool["stratum"] == stratum) & (pool["secondary"] == sec)].to_numpy()
        cand = cand[_far_enough(xy_all[cand], chosen + reserve_xy, reserve_spacing_m)]
        if len(cand) == 0:
            cand = pool.index[pool["stratum"] == stratum].to_numpy()
            cand = cand[_far_enough(xy_all[cand], chosen + reserve_xy, reserve_spacing_m)]
        if len(cand):
            rp = int(rng.choice(cand))
            reserve_xy.append(xy_all[[rp]])
            rows.append(
                {**pool.loc[rp].to_dict(), "role": "reserve", "cpcb_station": "", "notes": ""}
            )
        else:
            exhausted.append((len(rows), stratum, sec))

    # Strata with no cell left for a reserve (e.g. only 2 measured industrial cells exist): take
    # one with the same zone (and road band where possible) from the nearest data status, and
    # say so. Done after all regular reserves, with its own generator, so it changes no other
    # reserve. The row keeps its own `stratum`, so the evaluation counts it where it belongs.
    rng_fallback = np.random.default_rng([seed, 1])
    for pos, stratum, sec in reversed(exhausted):
        status, zone = stratum.split("|")
        road = sec.split("|")[0]
        alts = sorted(
            (s for s in STATUSES if s != status),
            key=lambda s: abs(STATUSES.index(s) - STATUSES.index(status)),
        )
        cand = np.array([], dtype=int)
        for alt, same_road in ((a, sr) for a in alts for sr in (True, False)):
            mask = pool["stratum"] == f"{alt}|{zone}"
            if same_road:
                mask &= pool["road_band"] == road
            cand = pool.index[mask].to_numpy()
            cand = cand[_far_enough(xy_all[cand], chosen + reserve_xy, reserve_spacing_m)]
            if len(cand):
                break
        if not len(cand):
            continue
        rp = int(rng_fallback.choice(cand))
        reserve_xy.append(xy_all[[rp]])
        rows.insert(
            pos,
            {
                **pool.loc[rp].to_dict(),
                "role": "reserve",
                "cpcb_station": "",
                "notes": f"Fallback reserve: no unused cell left in {stratum}; taken from "
                f"{pool.loc[rp, 'stratum']}. Results for it count in that stratum.",
            },
        )

    plan = pd.DataFrame(rows)
    n_main = 0
    ids: list[str] = []
    replaces: list[str] = []
    for role in plan["role"]:
        if role == "reserve":
            ids.append(f"{ids[-1]}R")
            replaces.append(ids[-2])
        else:
            n_main += 1
            ids.append(f"{prefix}-{n_main:02d}")
            replaces.append("")
    plan.insert(0, "site_id", ids)
    plan.insert(2, "replaces", replaces)
    plan["stratum_size"] = [sizes.get(s, np.nan) for s in plan["stratum"]]
    n_h = plan[plan["role"] == "primary"]["stratum"].value_counts()
    plan["design_weight"] = [
        round(sizes[s] / n_h[s], 1) if role == "primary" else np.nan
        for s, role in zip(plan["stratum"], plan["role"], strict=True)
    ]
    plan["seed"] = seed
    if shortfall:
        print(
            f"warning: {shortfall} site(s) could not be placed at {min_spacing_m:g} m spacing",
            file=sys.stderr,
        )
    cols = [
        "site_id",
        "role",
        "replaces",
        "stratum",
        "data_status",
        "zone",
        "zone_basis",
        "road_band",
        "road_dist_m",
        "road_name",
        "road_class",
        "level_band",
        "laeq_day",
        "laeq_night",
        "n_tracks",
        "cell_key",
        "lat",
        "lon",
        "cpcb_station",
        "stratum_size",
        "design_weight",
        "seed",
        "notes",
    ]
    out = plan[cols].copy()
    out["lat"] = out["lat"].astype(float).round(6)
    out["lon"] = out["lon"].astype(float).round(6)
    for c in ("road_dist_m", "laeq_day", "laeq_night"):
        out[c] = pd.to_numeric(out[c]).round(1)
    return out


# --------------------------------------------------------------------------- sheet specs

FIELD_SITE_COLUMNS = (
    Col("site_id", "str", doc="ID from site_plan.csv (use the reserve's ID if you used it)"),
    Col("lat", "float", lo=-90, hi=90, unit="deg", doc="Where the SLM actually stood"),
    Col("lon", "float", lo=-180, hi=180, unit="deg"),
    Col("gps_accuracy_m", "float", lo=0, hi=500, unit="m", doc="Accuracy shown by the GPS app"),
    Col("location_desc", "str", doc="e.g. 'footpath outside bus stop, east side'"),
    Col("reflect_m", "float", lo=0, hi=100, unit="m", doc="Distance to nearest wall/vehicle"),
    Col("road_dist_observed_m", "float", required=False, lo=0, hi=2000, unit="m"),
    Col(
        "zone_observed",
        "enum",
        required=False,
        allowed=ZONES,
        doc="Your judgement on site. Used for the exceedance comparison where given; "
        "otherwise the plan's zone is used unless it was only assumed",
    ),
    Col("permission", "enum", allowed=("not_needed", "obtained", "refused")),
    Col("photo_refs", "str", required=False, doc="File names; no identifiable faces"),
    Col("notes", "str", required=False),
)

VISIT_COLUMNS = (
    Col("visit_id", "str", doc="e.g. CHE-04-D1 (site, D/N, visit number)"),
    Col("site_id", "str"),
    Col("start_local", "datetime", doc="SLM start, local time with offset"),
    Col("end_local", "datetime", doc="SLM stop"),
    Col("period", "enum", allowed=("day", "night"), doc="day 06:00–22:00, night 22:00–06:00"),
    Col("laeq_db", "float", lo=20, hi=140, unit="dB(A)", doc="SLM LAeq over the whole visit"),
    Col(
        "laeq_at_10min_db",
        "float",
        required=False,
        lo=20,
        hi=140,
        unit="dB(A)",
        doc="LAeq shown at 10 min; if it differs from the final by > 1 dB, run 30 min",
    ),
    Col("lafmax_db", "float", required=False, lo=20, hi=150, unit="dB(A)"),
    Col("la10_db", "float", required=False, lo=20, hi=150, unit="dB(A)"),
    Col("la90_db", "float", required=False, lo=20, hi=150, unit="dB(A)"),
    Col("slm_model", "str"),
    Col("slm_class", "enum", allowed=("1", "2")),
    Col("calibrator_level_db", "float", lo=90, hi=125, unit="dB"),
    Col("cal_before_db", "float", lo=80, hi=130, unit="dB"),
    Col("cal_after_db", "float", lo=80, hi=130, unit="dB"),
    Col("height_m", "float", lo=0.5, hi=3.0, unit="m", doc="Microphone height, target 1.2–1.5"),
    Col("windscreen", "yesno"),
    Col(
        "wind_ms",
        "float",
        required=False,
        lo=0,
        hi=40,
        unit="m/s",
        doc="Leave empty if not measured; the results count such visits",
    ),
    Col("rain", "enum", allowed=("none", "drizzle", "rain")),
    Col("road_dry", "yesno", doc="Road surface dry (wet roads add tyre noise); no = excluded"),
    Col(
        "dominant_sources",
        "str",
        required=False,
        doc="Semicolon list: traffic; horns; construction; people; music; aircraft; rail; "
        "religious; industry; generator; animals; other",
    ),
    Col("operator", "str", doc="Initials"),
    Col("valid", "yesno", doc="no = interrupted, meter moved, etc."),
    Col("notes", "str", required=False),
)

PREDICTION_COLUMNS = (
    Col("site_id", "str"),
    Col("period", "enum", allowed=("day", "night")),
    Col(
        "pred_db",
        "float",
        required=False,
        lo=0,
        hi=150,
        unit="dB(A)",
        doc="Model level. API export: empty where the app masks it; offline: unmasked GP mean",
    ),
    Col(
        "pred_sd_db",
        "float",
        required=False,
        lo=0,
        hi=50,
        unit="dB",
        doc="Predictive SD: GP latent SD plus the fitted white-noise (nugget) term — the "
        "app's 'uncertainty'. Coverage is scored with this",
    ),
    Col("pred_lo90_db", "float", required=False, lo=0, hi=150, unit="dB(A)"),
    Col("pred_hi90_db", "float", required=False, lo=0, hi=150, unit="dB(A)"),
    Col("lat", "float", required=False, lo=-90, hi=90),
    Col("lon", "float", required=False, lo=-180, hi=180),
    Col(
        "retrieved_at",
        "datetime",
        doc="When the prediction was frozen; must be earlier than the first visit",
    ),
    Col(
        "latent_sd_db",
        "float",
        required=False,
        lo=0,
        hi=50,
        unit="dB",
        doc="Offline export only: SD of the smooth GP surface, without the nugget",
    ),
    Col(
        "masked",
        "yesno",
        required=False,
        doc="Offline export only: yes where the app would mask (predictive SD > 4.5 dB)",
    ),
)

SITE_COORD_COLUMNS = (
    Col("site_id", "str"),
    Col("lat", "float", lo=-90, hi=90, unit="deg"),
    Col("lon", "float", lo=-180, hi=180, unit="deg"),
)

# --------------------------------------------------------------------------- predictions


def load_sites(sites_path: Path, field_sites_path: Path | None = None) -> pd.DataFrame:
    """Site IDs and coordinates to predict at. Rows in `field_sites_path` (positions the team
    recorded with GPS, e.g. the actual CPCB monitor) replace the plan's coordinates."""
    sites = load(sites_path, SITE_COORD_COLUMNS, key="site_id")[["site_id", "lat", "lon"]]
    sites["coord_source"] = sites_path.stem
    if field_sites_path is None or not field_sites_path.exists():
        return sites.reset_index(drop=True)
    fs = load(field_sites_path, SITE_COORD_COLUMNS, key="site_id")
    unknown = sorted(set(fs["site_id"]) - set(sites["site_id"]))
    if unknown:
        raise SchemaError(
            [f"{field_sites_path.name}: site_id {u!r} not in {sites_path.name}" for u in unknown]
        )
    pos = fs.set_index("site_id")
    hit = sites["site_id"].isin(pos.index)
    sites.loc[hit, "lat"] = sites.loc[hit, "site_id"].map(pos["lat"]).astype(float)
    sites.loc[hit, "lon"] = sites.loc[hit, "site_id"].map(pos["lon"]).astype(float)
    sites.loc[hit, "coord_source"] = f"{field_sites_path.stem} (recorded GPS)"
    return sites.reset_index(drop=True)


def predictions_from_report(
    site_id: str, lat: float, lon: float, rep: dict[str, Any]
) -> list[dict[str, Any]]:
    """Rows for one site from the app's /api/v1/report response. The 90% interval assumes a
    Gaussian posterior: level ± 1.645·uncertainty. Masked (low-confidence) levels stay empty.
    The API samples a stored raster at its nearest node (0.0025° ≈ 275 m spacing), not the
    exact point."""
    out = []
    for period in ("day", "night"):
        p = rep.get(period) or {}
        lvl, sd = p.get("level_db"), p.get("uncertainty_db")
        lo = hi = None
        if lvl is not None and sd is not None:
            lo, hi = round(lvl - Z90 * sd, 1), round(lvl + Z90 * sd, 1)
        out.append(
            {
                "site_id": site_id,
                "period": period,
                "lat": lat,
                "lon": lon,
                "pred_db": lvl,
                "pred_sd_db": sd,
                "pred_lo90_db": lo,
                "pred_hi90_db": hi,
                "limit_db": p.get("limit_db"),
                "confidence": p.get("confidence"),
            }
        )
    return out


def _get_json(url: str, attempts: int = 4) -> dict[str, Any]:
    """GET with retries: a free-tier host may take a minute or more to wake up."""
    for attempt in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=120) as resp:  # noqa: S310 — http(s) only
                data: dict[str, Any] = json.loads(resp.read())
                return data
        except (TimeoutError, urllib.error.URLError):
            if attempt == attempts - 1:
                raise
            time.sleep(15 * (attempt + 1))
    raise RuntimeError("unreachable")


def fetch_predictions(sites: pd.DataFrame, base_url: str, pause_s: float = 1.5) -> pd.DataFrame:
    if urllib.parse.urlparse(base_url).scheme not in ("http", "https"):
        raise ValueError("base URL must be http(s)")
    rows: list[dict[str, Any]] = []
    now = datetime.now(UTC).isoformat(timespec="seconds")
    for r in sites.itertuples(index=False):
        q = urllib.parse.urlencode({"lat": r.lat, "lon": r.lon})
        url = f"{base_url.rstrip('/')}/api/v1/report?{q}"
        rep = _get_json(url)
        for row in predictions_from_report(str(r.site_id), float(r.lat), float(r.lon), rep):
            rows.append(
                {
                    **row,
                    "coord_source": getattr(r, "coord_source", ""),
                    "retrieved_at": now,
                    "source": base_url,
                }
            )
        time.sleep(pause_s)
    return pd.DataFrame(rows)


# ---- offline, unmasked GP export (no database) ------------------------------------------------

# (mean, latent SD, predictive SD) at metric coordinates
PredictFn = Callable[[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray, np.ndarray]]


def git_sha() -> tuple[str, str]:
    """Commit that produced an export: DECIBREATH_GIT_SHA (set by CI to the checked-out commit),
    else GITHUB_SHA, else `git rev-parse HEAD`, else "unknown"."""
    for var in ("DECIBREATH_GIT_SHA", "GITHUB_SHA"):
        val = os.environ.get(var)
        if val:
            return val, var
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


def snapshot_provenance(data_dir: Path, city: CityDef) -> dict[str, str]:
    """sha256 of the NoiseCapture snapshot used, checked against data/snapshots/manifest.json."""
    snap = data_dir / "snapshots"
    name = f"noisecapture_{city.id}.csv.gz"
    digest = sha256_of(snap / name)
    manifest_path = snap / "manifest.json"
    if manifest_path.exists():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        expected = manifest.get("noisecapture", {}).get(city.id, {}).get("sha256")
        if expected is not None and expected != digest:
            raise RuntimeError(f"{name}: sha256 {digest} differs from manifest {expected}")
    return {"snapshot_file": name, "snapshot_sha256": digest}


def offline_prediction_rows(
    sites: pd.DataFrame,
    grid: MetricGrid,
    predictors: dict[str, PredictFn],
    mask_sd_db: float,
    meta: dict[str, dict[str, Any]],
    common: dict[str, Any],
) -> pd.DataFrame:
    """One row per site and period. `pred_db` is the unmasked posterior mean; `masked` says
    whether the app would hide it. Periods without a fitted surface get empty values."""
    x, y = grid.to_xy(sites["lon"].to_numpy(dtype=float), sites["lat"].to_numpy(dtype=float))
    rows: list[dict[str, Any]] = []
    out_by_period: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {
        period: fn(x, y) for period, fn in predictors.items()
    }
    for k, r in enumerate(sites.itertuples(index=False)):
        for period in ("day", "night"):
            row: dict[str, Any] = {
                "site_id": r.site_id,
                "period": period,
                "lat": round(float(r.lat), 6),
                "lon": round(float(r.lon), 6),
                "coord_source": getattr(r, "coord_source", ""),
            }
            if period in out_by_period:
                mean, latent, pred = (float(a[k]) for a in out_by_period[period])
                row.update(
                    pred_db=round(mean, 2),
                    latent_sd_db=round(latent, 2),
                    pred_sd_db=round(pred, 2),
                    pred_lo90_db=round(mean - Z90 * pred, 2),
                    pred_hi90_db=round(mean + Z90 * pred, 2),
                    masked="yes" if pred > mask_sd_db else "no",
                )
            else:
                row.update(
                    pred_db=None,
                    latent_sd_db=None,
                    pred_sd_db=None,
                    pred_lo90_db=None,
                    pred_hi90_db=None,
                    masked=None,
                )
            row["mask_sd_db"] = mask_sd_db
            row.update(meta.get(period, {}))
            row.update(common)
            rows.append(row)
    return pd.DataFrame(rows)


def masked_summary(preds: pd.DataFrame) -> dict[str, str]:
    """'k of n' sites per period where the app would mask the level (for the protocol)."""
    out: dict[str, str] = {}
    for period, g in preds.groupby("period"):
        known = g["masked"].notna()
        out[str(period)] = f"{int((g['masked'] == 'yes').sum())} of {int(known.sum())}"
    return out


def _white_noise_variance(kernel: Any) -> float:
    """Sum of WhiteKernel noise levels in a fitted (sum) kernel: the nugget variance that
    sklearn includes in `predict(return_std=True)`."""
    from sklearn.gaussian_process.kernels import Sum, WhiteKernel

    if isinstance(kernel, WhiteKernel):
        return float(kernel.noise_level)
    if isinstance(kernel, Sum):
        return _white_noise_variance(kernel.k1) + _white_noise_variance(kernel.k2)
    return 0.0


def gp_predictor(surface: Any) -> PredictFn:
    """Wrap a fitted `interpolate.FittedSurface`: predictive SD is what the app reports
    (latent + nugget; the crowd per-observation noise α is not added because a field SLM is
    not a phone), latent SD removes the nugget."""

    def fn(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        mean, sd = surface.predict(x, y)
        nugget = _white_noise_variance(surface.gp.kernel_)
        latent = np.sqrt(np.clip(sd**2 - nugget, 0.0, None))
        return mean, latent, sd

    return fn


def predict_offline(
    data_dir: Path, city: CityDef, sites: pd.DataFrame
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Rebuild cells from the NoiseCapture snapshot exactly as `decibreath load` + the pipeline
    would (offset 0, Asia/Kolkata periods, `aggregate`), fit the same day/night GPs with
    `pipeline.fit_surfaces`, and evaluate at the sites without the app's mask.

    Needs scikit-learn. Differs from the live app in two documented ways: (1) only the
    NoiseCapture snapshot is used (no Deci-Breath contributions — the same data as
    data/validation/results.json); (2) values are at the exact site, not the nearest node of the
    app's 0.0025° (~275 m) raster."""
    import inspect
    from importlib import metadata

    from decibreath.ml import interpolate
    from decibreath.ml.pipeline import fit_surfaces

    grid = MetricGrid(city.utm_epsg)
    prov = snapshot_provenance(data_dir, city)
    cells = measured_cells(data_dir / "snapshots" / prov["snapshot_file"], grid)
    surfaces = fit_surfaces(cells, with_bands=False)
    sha, sha_source = git_sha()
    common = {
        **prov,
        "model": "decibreath.ml.pipeline.fit_surfaces (day, night; seed "
        f"{inspect.signature(interpolate.fit).parameters['seed'].default})",
        "sklearn_version": metadata.version("scikit-learn"),
        "git_sha": sha,
        "git_sha_source": sha_source,
        "retrieved_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": "offline-gp (NoiseCapture snapshot, unmasked)",
    }
    meta = {
        period: {
            "kernel": s.kernel_repr,
            "n_train": int(s.gp.X_train_.shape[0]),
            "prior_mean_db": round(s.prior_mean, 2),
        }
        for period, s in surfaces.items()
    }
    predictors = {period: gp_predictor(s) for period, s in surfaces.items()}
    rows = offline_prediction_rows(sites, grid, predictors, interpolate.MASK_STD_DB, meta, common)
    info = {"n_cells": len(cells), "periods": sorted(surfaces), **common}
    return rows, info


# --------------------------------------------------------------------------- evaluation

SITE_PERIOD_COLUMNS = ("site_id", "period", "measured_db", "n_visits", "visit_sd_db", "minutes")
LOCAL = ZoneInfo(TZ)


def screen_visits(v: pd.DataFrame, drift_tol: float = 0.5, max_wind: float = 5.0) -> pd.DataFrame:
    problems: list[str] = []
    reasons: list[str | None] = []
    durations: list[float] = []
    for r in v.itertuples(index=False):
        dur = (r.end_local - r.start_local).total_seconds() / 60
        durations.append(round(dur, 1))
        if dur <= 0:
            problems.append(f"visit {r.visit_id}: end is not after start")
        # The sheet may carry any UTC offset; the legal periods are Indian local time.
        start, end = r.start_local.astimezone(LOCAL), r.end_local.astimezone(LOCAL)
        p0 = period_of(start)
        p1 = period_of(end - timedelta(seconds=1))
        if p0 != p1:
            problems.append(f"visit {r.visit_id}: straddles the 06:00/22:00 boundary — split it")
        elif p0 != r.period:
            problems.append(
                f"visit {r.visit_id}: period {r.period!r} but starts at {start:%H:%M} IST ({p0})"
            )
        why = []
        if r.valid == "no":
            why.append("marked invalid")
        if dur < MIN_VISIT_MIN:
            why.append(f"shorter than {MIN_VISIT_MIN:g} min")
        if abs(r.cal_after_db - r.cal_before_db) > drift_tol:
            why.append(f"SLM drift > {drift_tol} dB")
        if abs(r.cal_before_db - r.calibrator_level_db) > drift_tol:
            why.append("SLM not adjusted to calibrator")
        if r.rain != "none":
            why.append("rain")
        if r.road_dry != "yes":
            why.append("wet road surface")
        if r.wind_ms is not None and not pd.isna(r.wind_ms) and r.wind_ms > max_wind:
            why.append(f"wind > {max_wind:g} m/s")
        if r.windscreen != "yes":
            why.append("no windscreen")
        reasons.append("; ".join(why) or None)
    if problems:
        raise SchemaError(problems)
    out = v.copy()
    out["duration_min"] = durations
    out["excluded_reason"] = reasons
    return out


def site_period_levels(visits: pd.DataFrame) -> pd.DataFrame:
    """Duration-weighted energetic mean of valid visits per site and period."""
    rows: list[dict[str, Any]] = []
    if visits.empty:
        return pd.DataFrame(rows, columns=list(SITE_PERIOD_COLUMNS))
    for (site, period), g in visits.groupby(["site_id", "period"]):
        w = g["duration_min"].to_numpy(dtype=float)
        lvl = exposure_leq(list(zip(g["laeq_db"].astype(float), w, strict=True)))
        rows.append(
            {
                "site_id": site,
                "period": period,
                "measured_db": float(lvl),
                "n_visits": len(g),
                "visit_sd_db": float(g["laeq_db"].std(ddof=1)) if len(g) >= 2 else np.nan,
                "minutes": float(w.sum()),
            }
        )
    return pd.DataFrame(rows, columns=list(SITE_PERIOD_COLUMNS))


def _boot(err: np.ndarray, rng: np.random.Generator, n_boot: int) -> dict[str, list[float] | None]:
    if len(err) < 5:
        return {"bias": None, "mae": None, "rmse": None}
    idx = rng.integers(0, len(err), size=(n_boot, len(err)))
    e = err[idx]
    pct: dict[str, list[float] | None] = {}
    for name, vals in (
        ("bias", e.mean(axis=1)),
        ("mae", np.abs(e).mean(axis=1)),
        ("rmse", np.sqrt((e**2).mean(axis=1))),
    ):
        lo, hi = np.percentile(vals, [2.5, 97.5])
        pct[name] = [round(float(lo), 2), round(float(hi), 2)]
    return pct


def _wilson(k: int, n: int) -> list[float] | None:
    if n == 0:
        return None
    z = 1.959963984540054
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(centre - half, 3), round(centre + half, 3)]


EXCEEDANCE_CAVEAT = (
    "The Schedule to the Noise Rules gives day (06–22) and night (22–06) limits in dB(A) Leq; "
    "a 15–30 min sample compared with them is indicative only, not a compliance finding"
)


def metrics(pairs: pd.DataFrame, rng: np.random.Generator, n_boot: int) -> dict[str, Any]:
    have = pairs[pairs["pred_db"].notna()]
    err = (have["pred_db"] - have["measured_db"]).to_numpy(dtype=float)
    out: dict[str, Any] = {
        "n_sites": len(pairs),
        "n_with_prediction": len(have),
        "share_masked": round(1 - len(have) / len(pairs), 3) if len(pairs) else None,
    }
    if "masked" in pairs and pairs["masked"].notna().any():
        out["n_app_would_mask"] = int((pairs["masked"] == "yes").sum())
    if len(err) == 0:
        return out
    out.update(
        bias_db=round(float(err.mean()), 2),
        mae_db=round(float(np.abs(err).mean()), 2),
        rmse_db=round(float(np.sqrt((err**2).mean())), 2),
        ci95=_boot(err, rng, n_boot),
    )
    iv = have[have["pred_sd_db"].notna()]
    if len(iv):
        sd = iv["pred_sd_db"].to_numpy(dtype=float)
        e = (iv["pred_db"] - iv["measured_db"]).to_numpy(dtype=float)
        k = int((np.abs(e) <= Z90 * sd).sum())
        out["coverage90"] = {
            "n": len(iv),
            "covered": k,
            "rate": round(k / len(iv), 3),
            "ci95_wilson": _wilson(k, len(iv)),
            "interval": "pred_db ± 1.645 × pred_sd_db (predictive SD)",
        }
    zoned = have[have["limit_db"].notna()]
    out["exceedance_agreement"] = {
        "n": len(zoned),
        "n_excluded_assumed_zone": int(have["limit_db"].isna().sum()),
        "zone_rule": "zone_observed if recorded, else the plan's zone unless its basis is "
        "'assumed' (no land-use data); assumed-residential sites are excluded",
        "caveat": EXCEEDANCE_CAVEAT,
    }
    if len(zoned):
        lim = zoned["limit_db"].to_numpy(dtype=float)
        pm = zoned["pred_db"].to_numpy(dtype=float) > lim
        mm = zoned["measured_db"].to_numpy(dtype=float) > lim
        out["exceedance_agreement"].update(
            both_exceed=int((pm & mm).sum()),
            model_only=int((pm & ~mm).sum()),
            measured_only=int((~pm & mm).sum()),
            neither=int((~pm & ~mm).sum()),
        )
    return out


def _load_predictions(path: Path, problems: list[str]) -> pd.DataFrame | None:
    try:
        return load(path, PREDICTION_COLUMNS)
    except SchemaError as exc:
        problems += exc.problems
        return None


def _frozen_before(
    preds: pd.DataFrame, label: str, first_visit: datetime | None, problems: list[str]
) -> None:
    if first_visit is None:
        return
    late = preds[[t >= first_visit for t in preds["retrieved_at"]]]
    if len(late):
        problems.append(
            f"{label}: {len(late)} row(s) retrieved at or after the first visit "
            f"({first_visit.isoformat()}), e.g. {late['retrieved_at'].iloc[0].isoformat()} — "
            "predictions must be frozen before fieldwork"
        )


def _pair(meas: pd.DataFrame, preds: pd.DataFrame) -> pd.DataFrame:
    cols = ["site_id", "period", "pred_db", "pred_sd_db"]
    if "masked" in preds:
        cols.append("masked")
    return meas.merge(preds[cols], on=["site_id", "period"], how="left")


def _clean(v: Any) -> Any:
    if isinstance(v, float):
        return None if math.isnan(v) else round(v, 2)
    return v


def evaluate(
    visits_path: Path,
    predictions_path: Path,
    plan_path: Path | None,
    sites_path: Path | None,
    seed: int = 1,
    n_boot: int = 2000,
    max_move_m: float = 100.0,
    predictions_offline_path: Path | None = None,
) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    problems: list[str] = []
    visits = None
    try:
        visits = load(visits_path, VISIT_COLUMNS, key="visit_id")
    except SchemaError as exc:
        problems += exc.problems
    preds = _load_predictions(predictions_path, problems)
    offline = (
        _load_predictions(predictions_offline_path, problems)
        if predictions_offline_path is not None
        else None
    )
    field_sites = None
    if sites_path is not None:
        try:
            field_sites = load(sites_path, FIELD_SITE_COLUMNS, key="site_id")
        except SchemaError as exc:
            problems += exc.problems
    if problems or visits is None or preds is None:
        raise SchemaError(problems)
    first_visit = min(visits["start_local"]) if len(visits) else None
    _frozen_before(preds, predictions_path.name, first_visit, problems)
    if offline is not None and predictions_offline_path is not None:
        _frozen_before(offline, predictions_offline_path.name, first_visit, problems)
    if problems:
        raise SchemaError(problems)

    visits = screen_visits(visits)
    excluded = visits["excluded_reason"].value_counts().to_dict()
    ok = visits[visits["excluded_reason"].isna()]
    meas = site_period_levels(ok)

    plan = pd.read_csv(plan_path, dtype={"site_id": str}) if plan_path else None
    if plan is not None:
        meas = meas.merge(
            plan[["site_id", "stratum", "zone", "zone_basis"]], on="site_id", how="left"
        )
        meas["stratum"] = meas["stratum"].fillna("unplanned")
    else:
        meas["stratum"], meas["zone"], meas["zone_basis"] = "all", None, None
    observed = (
        field_sites.set_index("site_id")["zone_observed"].to_dict()
        if field_sites is not None
        else {}
    )
    zone_used: list[str | None] = []
    for site, zone, basis in zip(meas["site_id"], meas["zone"], meas["zone_basis"], strict=True):
        obs = observed.get(site)
        if isinstance(obs, str) and obs in ZONES:
            zone_used.append(obs)
        elif isinstance(zone, str) and zone in ZONES and basis != "assumed":
            zone_used.append(zone)
        else:
            zone_used.append(None)
    meas["zone_used"] = zone_used
    meas["limit_db"] = [
        LIMITS[ZoneClass(z)].for_period(p) if z is not None else np.nan
        for z, p in zip(zone_used, meas["period"], strict=True)
    ]

    sets: dict[str, pd.DataFrame] = {"api": _pair(meas, preds)}
    if offline is not None:
        sets["offline_unmasked"] = _pair(meas, offline)

    warnings: list[str] = []
    missing = sorted(set(meas["site_id"]) - set(preds["site_id"]))
    if missing:
        warnings.append(f"no prediction rows for sites: {', '.join(missing)}")
    if offline is not None:
        missing_off = sorted(set(meas["site_id"]) - set(offline["site_id"]))
        if missing_off:
            warnings.append(f"no offline prediction rows for sites: {', '.join(missing_off)}")
    if field_sites is not None:
        for label, p in (("API", preds), ("offline", offline)):
            if p is None or not p["lat"].notna().any():
                continue
            pp = p.dropna(subset=["lat", "lon"]).drop_duplicates("site_id")
            j = field_sites.merge(pp[["site_id", "lat", "lon"]], on="site_id", suffixes=("", "_p"))
            for r in j.itertuples(index=False):
                d = _haversine_m(r.lat, r.lon, r.lat_p, r.lon_p)
                if d > max_move_m:
                    warnings.append(
                        f"{r.site_id}: measured {d:.0f} m from the frozen {label} prediction "
                        "point — report this site separately (predictions cannot be re-exported "
                        "once fieldwork has started)"
                    )
    wind_missing = int(ok["wind_ms"].isna().sum()) if len(ok) else 0
    repeat = meas["visit_sd_db"].dropna()
    inputs = (visits_path, predictions_path, predictions_offline_path, plan_path, sites_path)
    result: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "inputs": {p.name: sha256_of(p) for p in inputs if p},
        "definition": "error = model prediction − measured LAeq (site-period energetic mean of "
        "valid visits); positive = model too loud",
        "prediction_sets": {
            "api": "what the app shows (/api/v1/report): masked where predictive SD > 4.5 dB; "
            "nearest node of a ~275 m raster",
            "offline_unmasked": "GP posterior mean at the exact site from the NoiseCapture "
            "snapshot, never masked; `n_app_would_mask` counts where the app would hide it",
        },
        "first_visit": first_visit.isoformat() if first_visit is not None else None,
        "n_visits": len(visits),
        "n_visits_used": len(ok),
        "n_visits_used_wind_not_measured": wind_missing,
        "excluded_visits": {str(k): int(v) for k, v in excluded.items()},
        "repeat_visit_sd_db": {
            "n_site_periods": len(repeat),
            "pooled": round(float(np.sqrt((repeat**2).mean())), 2) if len(repeat) else None,
            "meaning": "visit-to-visit spread at the same site and period; a floor on how well "
            "any short-sample comparison can agree",
        },
        "warnings": warnings,
        "by_period": {},
        "by_stratum": {},
        "caveats": [
            "The Schedule to the Noise Pollution (Regulation and Control) Rules, 2000 gives "
            "day (06:00–22:00) and night (22:00–06:00) limits in dB(A) Leq. A 15–30 min LAeq is a "
            "sample within that period; comparing it with the limits is indicative only.",
            "Coverage uses the predictive SD (the app's uncertainty), which describes the "
            "modelled level, not a short sample; coverage below 90% is expected when "
            "visit-to-visit spread is large.",
            "Sites were chosen by stratified design with rare strata oversampled; unweighted "
            "city-wide averages over-represent rare strata (see design_weight in the plan).",
            "Exceedance agreement excludes sites whose zone was only assumed residential "
            "(no land-use data) unless the team recorded zone_observed.",
        ],
    }
    if not len(ok):
        warnings.append("no valid visits: nothing to compare yet")
    for name, pairs in sets.items():
        for period, g in pairs.groupby("period"):
            result["by_period"].setdefault(str(period), {})[name] = metrics(g, rng, n_boot)
        for (stratum, period), g in pairs.groupby(["stratum", "period"]):
            result["by_stratum"].setdefault(str(stratum), {}).setdefault(str(period), {})[name] = (
                metrics(g, rng, n_boot)
            )
    site_periods = sets["api"].rename(
        columns={"pred_db": "api_pred_db", "pred_sd_db": "api_pred_sd_db"}
    )
    if "offline_unmasked" in sets:
        off = sets["offline_unmasked"][["site_id", "period", "pred_db", "pred_sd_db", "masked"]]
        site_periods = site_periods.merge(
            off.rename(
                columns={
                    "pred_db": "offline_pred_db",
                    "pred_sd_db": "offline_pred_sd_db",
                    "masked": "offline_app_would_mask",
                }
            ),
            on=["site_id", "period"],
            how="left",
        )
    result["site_periods"] = [
        {k: _clean(v) for k, v in r.items()} for r in site_periods.to_dict(orient="records")
    ]
    return result


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(a))


# --------------------------------------------------------------------------- CLI


def _print_problems(exc: SchemaError) -> int:
    print("Input problems — nothing written:", file=sys.stderr)
    for line in exc.problems:
        print(f"  - {line}", file=sys.stderr)
    return 2


def _write_csv(df: pd.DataFrame, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False, lineterminator="\n")
    print(f"wrote {out}: {len(df)} rows; sha256 {sha256_of(out)}")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m decibreath.field.campaign",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan", help="stratified site selection")
    pl.add_argument("--data-dir", type=Path, default=Path("data"))
    pl.add_argument("--city", choices=sorted(CITIES), default="chennai")
    pl.add_argument("--n", type=int, default=36, help="sites including near-CPCB-monitor sites")
    pl.add_argument("--n-cpcb", type=int, default=5)
    pl.add_argument("--seed", type=int, default=1)
    pl.add_argument("--min-spacing", type=float, default=1000.0, help="metres between sites")
    pl.add_argument("--out", type=Path, default=Path("data/field/site_plan.csv"))
    pr = sub.add_parser("predict", help="freeze the app's (masked) predictions at the sites")
    pr.add_argument("--sites", type=Path, default=Path("data/field/site_plan.csv"))
    pr.add_argument("--field-sites", type=Path, default=None, help="recorded GPS positions")
    pr.add_argument("--base-url", default="https://deci-breath.onrender.com")
    pr.add_argument("--out", type=Path, default=Path("data/field/predictions.csv"))
    po = sub.add_parser(
        "predict-offline", help="unmasked GP predictions from the snapshots (needs scikit-learn)"
    )
    po.add_argument("--data-dir", type=Path, default=Path("data"))
    po.add_argument("--city", choices=sorted(CITIES), default="chennai")
    po.add_argument("--sites", type=Path, default=Path("data/field/site_plan.csv"))
    po.add_argument("--field-sites", type=Path, default=None, help="recorded GPS positions")
    po.add_argument("--out", type=Path, default=Path("data/field/predictions_offline.csv"))
    ev = sub.add_parser("evaluate", help="compare measured LAeq to predictions")
    ev.add_argument("--visits", type=Path, default=Path("data/field/field_visits.csv"))
    ev.add_argument("--predictions", type=Path, default=Path("data/field/predictions.csv"))
    ev.add_argument("--predictions-offline", type=Path, default=None)
    ev.add_argument("--plan", type=Path, default=None)
    ev.add_argument("--sites", type=Path, default=None)
    ev.add_argument("--seed", type=int, default=1)
    ev.add_argument("--out", type=Path, default=Path("data/field/field_results.json"))
    a = ap.parse_args(argv)

    if a.cmd == "plan":
        city = CITIES[a.city]
        cells = candidate_cells(a.data_dir, city)
        plan = plan_sites(
            cells, cpcb_sites(a.data_dir, city), city, a.n, a.seed, a.n_cpcb, a.min_spacing
        )
        a.out.parent.mkdir(parents=True, exist_ok=True)
        plan.to_csv(a.out, index=False, lineterminator="\n")
        print(f"candidate cells: {len(cells)}")
        print(cells.groupby(["data_status", "zone"]).size().to_string())
        basis = cells["zone_basis"].value_counts()
        print("\nzone basis of candidate cells:")
        for b, cnt in basis.items():
            print(f"  {b}: {cnt} ({cnt / len(cells):.1%})")
        main_sites = plan[plan["role"] != "reserve"]
        print(
            f"\nwrote {a.out}: {len(main_sites)} sites + {(plan['role'] == 'reserve').sum()} reserves"
        )
        print(main_sites.groupby("stratum").size().to_string())
        print(main_sites.groupby("road_band").size().to_string())
        return 0
    if a.cmd in ("predict", "predict-offline"):
        try:
            sites = load_sites(a.sites, a.field_sites)
        except SchemaError as exc:
            return _print_problems(exc)
        if a.cmd == "predict":
            _write_csv(fetch_predictions(sites, a.base_url), a.out)
            return 0
        preds, info = predict_offline(a.data_dir, CITIES[a.city], sites)
        _write_csv(preds, a.out)
        print(f"cells: {info['n_cells']}; periods fitted: {', '.join(info['periods'])}")
        print(f"snapshot {info['snapshot_file']} sha256 {info['snapshot_sha256']}")
        print(f"git {info['git_sha']} ({info['git_sha_source']})")
        for period, s in masked_summary(preds).items():
            print(f"{period}: the app would mask {s} sites (predictive SD > 4.5 dB)")
        return 0
    try:
        res = evaluate(
            a.visits,
            a.predictions,
            a.plan,
            a.sites,
            a.seed,
            predictions_offline_path=a.predictions_offline,
        )
    except SchemaError as exc:
        return _print_problems(exc)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {a.out}")
    for period, sets in res["by_period"].items():
        for name, m in sets.items():
            keys = ("n_sites", "n_with_prediction", "bias_db", "rmse_db")
            print(period, name, {k: m.get(k) for k in keys})
    for w in res["warnings"]:
        print(f"warning: {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
