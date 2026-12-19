"""Ground-truth field campaign: site selection, frozen model predictions, evaluation.

    # 1. choose sites (deterministic for a given seed and snapshot)
    python -m maunam.field.campaign plan --data-dir data --city chennai --n 36 --seed 1 \
        --out data/field/site_plan.csv
    # 2. freeze the model's predictions at those sites BEFORE measuring
    python -m maunam.field.campaign predict --sites data/field/site_plan.csv \
        --base-url https://maunam.onrender.com --out data/field/predictions.csv
    # 3. after the campaign
    python -m maunam.field.campaign evaluate --visits data/field/field_visits.csv \
        --predictions data/field/predictions.csv --plan data/field/site_plan.csv \
        --sites data/field/field_sites.csv --out data/field/field_results.json

The plan uses only snapshot data (NoiseCapture cells, OSM roads / land use / sensitive POIs,
CPCB stations). It does not need the database or the Gaussian-process model: strata are data
status (measured / near measured / no data), legal zone class and distance to a major road, plus
the measured-level band where a cell has measurements. Model predictions enter at step 2.
"""

import argparse
import gzip
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from scipy.spatial import cKDTree
from shapely import STRtree, points
from shapely.geometry import shape

from maunam.cities import CITIES, CityDef
from maunam.field._schema import Col, SchemaError, load, sha256_of
from maunam.legal import LIMITS, ZoneClass, period_of
from maunam.ml import aggregate
from maunam.ml.acoustics import exposure_leq
from maunam.ml.grid import MetricGrid
from maunam.ml.zoning import assign_zones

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


def measured_cells(path: Path, grid: MetricGrid) -> pd.DataFrame:
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        df = pd.read_csv(fh, dtype={"track": str})
    df["t"] = pd.to_datetime(df["time"], utc=True).dt.tz_convert(TZ)
    return aggregate.aggregate_cells(
        aggregate.prepare_points(df[["lon", "lat", "t", "laeq", "track"]], grid), grid
    )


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

    # 1. CPCB co-location sites, cycling through zone classes so each class appears once first.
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
                "notes": "Coordinates geocoded from the station's locality name, not surveyed: "
                "find the actual CPCB monitor on site and record its GPS position.",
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


# --------------------------------------------------------------------------- predictions


def predictions_from_report(
    site_id: str, lat: float, lon: float, rep: dict[str, Any]
) -> list[dict[str, Any]]:
    """Rows for one site from the app's /api/v1/report response. The 90% interval assumes a
    Gaussian posterior: level ± 1.645·uncertainty. Masked (low-confidence) levels stay empty."""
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
            rows.append({**row, "retrieved_at": now, "source": base_url})
        time.sleep(pause_s)
    return pd.DataFrame(rows)


# --------------------------------------------------------------------------- evaluation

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
        doc="Your judgement on site; the analysis uses the plan's zone",
    ),
    Col("permission", "enum", allowed=("not_needed", "obtained", "refused")),
    Col("photo_refs", "str", required=False, doc="File names; no identifiable faces"),
    Col("notes", "str", required=False),
)

VISIT_COLUMNS = (
    Col("visit_id", "str", doc="e.g. CHN-04-D1 (site, D/N, visit number)"),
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
    Col("wind_ms", "float", required=False, lo=0, hi=40, unit="m/s"),
    Col("rain", "enum", allowed=("none", "drizzle", "rain")),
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
    Col("pred_db", "float", required=False, lo=0, hi=150, unit="dB(A)"),
    Col("pred_sd_db", "float", required=False, lo=0, hi=50, unit="dB"),
    Col("pred_lo90_db", "float", required=False, lo=0, hi=150, unit="dB(A)"),
    Col("pred_hi90_db", "float", required=False, lo=0, hi=150, unit="dB(A)"),
    Col("lat", "float", required=False, lo=-90, hi=90),
    Col("lon", "float", required=False, lo=-180, hi=180),
)


def screen_visits(v: pd.DataFrame, drift_tol: float = 0.5, max_wind: float = 5.0) -> pd.DataFrame:
    problems: list[str] = []
    reasons: list[str | None] = []
    durations: list[float] = []
    for r in v.itertuples(index=False):
        dur = (r.end_local - r.start_local).total_seconds() / 60
        durations.append(round(dur, 1))
        if dur <= 0:
            problems.append(f"visit {r.visit_id}: end is not after start")
        p0 = period_of(r.start_local)
        p1 = period_of(r.end_local - timedelta(seconds=1))
        if p0 != p1:
            problems.append(f"visit {r.visit_id}: straddles the 06:00/22:00 boundary — split it")
        elif p0 != r.period:
            problems.append(
                f"visit {r.visit_id}: period {r.period!r} but starts at "
                f"{r.start_local:%H:%M} ({p0})"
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
    rows = []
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
    return pd.DataFrame(rows)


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


def metrics(pairs: pd.DataFrame, rng: np.random.Generator, n_boot: int) -> dict[str, Any]:
    have = pairs[pairs["pred_db"].notna()]
    err = (have["pred_db"] - have["measured_db"]).to_numpy(dtype=float)
    out: dict[str, Any] = {
        "n_sites": len(pairs),
        "n_with_prediction": len(have),
        "share_masked": round(1 - len(have) / len(pairs), 3) if len(pairs) else None,
    }
    if len(err) == 0:
        return out
    out.update(
        bias_db=round(float(err.mean()), 2),
        mae_db=round(float(np.abs(err).mean()), 2),
        rmse_db=round(float(np.sqrt((err**2).mean())), 2),
        ci95=_boot(err, rng, n_boot),
    )
    iv = have[have["pred_lo90_db"].notna() & have["pred_hi90_db"].notna()]
    if len(iv):
        k = int(
            (
                (iv["measured_db"] >= iv["pred_lo90_db"])
                & (iv["measured_db"] <= iv["pred_hi90_db"])
            ).sum()
        )
        out["coverage90"] = {
            "n": len(iv),
            "covered": k,
            "rate": round(k / len(iv), 3),
            "ci95_wilson": _wilson(k, len(iv)),
        }
    if "limit_db" in have and have["limit_db"].notna().any():
        lim = have["limit_db"].to_numpy(dtype=float)
        pm, mm = (
            have["pred_db"].to_numpy(dtype=float) > lim,
            have["measured_db"].to_numpy(dtype=float) > lim,
        )
        out["exceedance_agreement"] = {
            "both_exceed": int((pm & mm).sum()),
            "model_only": int((pm & ~mm).sum()),
            "measured_only": int((~pm & mm).sum()),
            "neither": int((~pm & ~mm).sum()),
            "caveat": "short samples vs a 16 h / 8 h period limit: indicative only",
        }
    return out


def evaluate(
    visits_path: Path,
    predictions_path: Path,
    plan_path: Path | None,
    sites_path: Path | None,
    seed: int = 1,
    n_boot: int = 2000,
    max_move_m: float = 100.0,
) -> dict[str, Any]:
    rng = np.random.default_rng(seed)
    problems: list[str] = []
    try:
        visits = load(visits_path, VISIT_COLUMNS, key="visit_id")
    except SchemaError as exc:
        problems += exc.problems
    try:
        preds = load(predictions_path, PREDICTION_COLUMNS)
    except SchemaError as exc:
        problems += exc.problems
    field_sites = None
    if sites_path is not None:
        try:
            field_sites = load(sites_path, FIELD_SITE_COLUMNS, key="site_id")
        except SchemaError as exc:
            problems += exc.problems
    if problems:
        raise SchemaError(problems)
    visits = screen_visits(visits)
    excluded = visits["excluded_reason"].value_counts().to_dict()
    ok = visits[visits["excluded_reason"].isna()]
    meas = site_period_levels(ok)

    plan = pd.read_csv(plan_path, dtype={"site_id": str}) if plan_path else None
    if plan is not None:
        meas = meas.merge(plan[["site_id", "stratum", "zone"]], on="site_id", how="left")
        meas["stratum"] = meas["stratum"].fillna("unplanned")
    else:
        meas["stratum"], meas["zone"] = "all", None
    pred_cols = ["site_id", "period", "pred_db", "pred_sd_db", "pred_lo90_db", "pred_hi90_db"]
    pairs = meas.merge(preds[pred_cols], on=["site_id", "period"], how="left")
    pairs["limit_db"] = [
        LIMITS[ZoneClass(z)].for_period(p) if isinstance(z, str) and z in ZONES else np.nan
        for z, p in zip(pairs["zone"], pairs["period"], strict=True)
    ]
    missing = sorted(set(meas["site_id"]) - set(preds["site_id"]))

    warnings: list[str] = []
    if missing:
        warnings.append(f"no prediction rows for sites: {', '.join(missing)}")
    if field_sites is not None and preds["lat"].notna().any():
        pp = preds.dropna(subset=["lat", "lon"]).drop_duplicates("site_id")
        j = field_sites.merge(pp[["site_id", "lat", "lon"]], on="site_id", suffixes=("", "_p"))
        for r in j.itertuples(index=False):
            d = _haversine_m(r.lat, r.lon, r.lat_p, r.lon_p)
            if d > max_move_m:
                warnings.append(
                    f"{r.site_id}: measured {d:.0f} m from the prediction point — "
                    "re-export the prediction for the actual position"
                )
    repeat = meas["visit_sd_db"].dropna()
    result: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "inputs": {
            p.name: sha256_of(p)
            for p in (visits_path, predictions_path, plan_path, sites_path)
            if p
        },
        "definition": "error = model prediction − measured LAeq (site-period energetic mean of "
        "valid visits); positive = model too loud",
        "n_visits": len(visits),
        "n_visits_used": len(ok),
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
            "A 15–30 min LAeq is a sample of the 16 h day / 8 h night period; it is not the "
            "period Leq the Noise Rules limits refer to.",
            "The model's interval describes uncertainty of the modelled mean, not of a short "
            "sample; coverage below 90% is expected when visit-to-visit spread is large.",
            "Sites were chosen by stratified design with rare strata oversampled; unweighted "
            "city-wide averages over-represent rare strata (see design_weight in the plan).",
        ],
    }
    for period, g in pairs.groupby("period"):
        result["by_period"][period] = metrics(g, rng, n_boot)
    for (stratum, period), g in pairs.groupby(["stratum", "period"]):
        result["by_stratum"].setdefault(stratum, {})[period] = metrics(g, rng, n_boot)
    result["site_periods"] = [
        {
            k: (
                None
                if isinstance(v, float) and math.isnan(v)
                else (round(v, 2) if isinstance(v, float) else v)
            )
            for k, v in r.items()
        }
        for r in pairs.to_dict(orient="records")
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


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="python -m maunam.field.campaign",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = ap.add_subparsers(dest="cmd", required=True)
    pl = sub.add_parser("plan", help="stratified site selection")
    pl.add_argument("--data-dir", type=Path, default=Path("data"))
    pl.add_argument("--city", choices=sorted(CITIES), default="chennai")
    pl.add_argument("--n", type=int, default=36, help="sites including CPCB co-location sites")
    pl.add_argument("--n-cpcb", type=int, default=5)
    pl.add_argument("--seed", type=int, default=1)
    pl.add_argument("--min-spacing", type=float, default=1000.0, help="metres between sites")
    pl.add_argument("--out", type=Path, default=Path("data/field/site_plan.csv"))
    pr = sub.add_parser("predict", help="freeze model predictions at the sites")
    pr.add_argument("--sites", type=Path, default=Path("data/field/site_plan.csv"))
    pr.add_argument("--base-url", default="https://maunam.onrender.com")
    pr.add_argument("--out", type=Path, default=Path("data/field/predictions.csv"))
    ev = sub.add_parser("evaluate", help="compare measured LAeq to predictions")
    ev.add_argument("--visits", type=Path, default=Path("data/field/field_visits.csv"))
    ev.add_argument("--predictions", type=Path, default=Path("data/field/predictions.csv"))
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
        main_sites = plan[plan["role"] != "reserve"]
        print(
            f"\nwrote {a.out}: {len(main_sites)} sites + {(plan['role'] == 'reserve').sum()} reserves"
        )
        print(main_sites.groupby("stratum").size().to_string())
        print(main_sites.groupby("road_band").size().to_string())
        return 0
    if a.cmd == "predict":
        sites = pd.read_csv(a.sites, dtype={"site_id": str})
        preds = fetch_predictions(sites, a.base_url)
        a.out.parent.mkdir(parents=True, exist_ok=True)
        preds.to_csv(a.out, index=False, lineterminator="\n")
        print(f"wrote {a.out}: {len(preds)} rows; sha256 {sha256_of(a.out)}")
        return 0
    try:
        res = evaluate(a.visits, a.predictions, a.plan, a.sites, a.seed)
    except SchemaError as exc:
        return _print_problems(exc)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {a.out}")
    for period, m in res["by_period"].items():
        print(period, {k: m.get(k) for k in ("n_sites", "n_with_prediction", "bias_db", "rmse_db")})
    for w in res["warnings"]:
        print(f"warning: {w}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
