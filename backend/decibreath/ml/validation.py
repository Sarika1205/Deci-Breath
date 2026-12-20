"""Validation suite. Every number in docs/case-study.md and the README comes from here.

1. Temporal hold-out — does each method's "this area exceeds the limit" claim, made from earlier
   measurements, hold for later measurements by *different* phones? A trivial "flag every
   cell" predictor is reported alongside, because the base rate of exceedance is very high.
2. Track-bootstrap stability — resample whole phone tracks; how much do the flags move?
3. Crowd vs official — crowd-only GP surface vs CPCB station Leq (different years: indicative).
4. Complaint cases — replay real NYC 311 noise complaints through the case-matching rule.
5. Headline counts — cells over the limit, clusters vs hotspots, the top hotspot, and CPCB
   stations over the limit, computed in the same run so the docs never quote a live database.

Only the committed snapshots are used: crowd data is restricted to the NoiseCapture source
(Deci-Breath user contributions are excluded) and every snapshot file is checked against the
sha256 in data/snapshots/manifest.json before anything runs. The output carries a
`provenance` block (code version, package versions, seeds, snapshot hashes) so a result can
be traced to exactly what produced it. Between identical runs only `generated_at` and the
environment fields in `provenance` (code_version, python, packages) change.
"""

import csv
import gzip
import hashlib
import inspect
import json
import logging
import os
import platform
import shutil
import subprocess
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from geoalchemy2.shape import to_shape
from scipy.stats import spearmanr
from shapely import STRtree, points
from shapely.geometry import Polygon
from shapely.ops import unary_union
from sklearn.metrics import adjusted_rand_score
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from decibreath.cities import CITIES, CityDef
from decibreath.config import get_settings
from decibreath.db import new_session
from decibreath.legal import LIMITS, ZoneClass
from decibreath.ml import baseline, hotspots, interpolate
from decibreath.ml.grid import MetricGrid
from decibreath.ml.metrics import internal_metrics, jaccard, precision_recall
from decibreath.ml.pipeline import TZ, build_cells, detect, fit_surfaces, resolve_levels
from decibreath.models import Poi, Station, StationReading
from decibreath.services.cases import CaseState, haversine_m, match_case

log = logging.getLogger(__name__)
BOOTSTRAPS = 12
BOOTSTRAP_SEED = 42
MARGIN = hotspots.HOTSPOT_MIN_EXCEEDANCE_DB
SNAPSHOT_SOURCE = "noisecapture-india"
CPCB_YEARS = (2019, 2020)
PACKAGES = ("numpy", "scipy", "scikit-learn", "pandas", "shapely", "pyproj", "decibreath")
ROUTES_SCOPE = (
    "along measured routes: only the 150 m cells that NoiseCapture phones passed through, "
    "not a city-wide estimate"
)


# --- snapshots and provenance -----------------------------------------------------------------


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def manifest_hashes(manifest: dict[str, Any]) -> dict[str, str]:
    """File name → sha256 as recorded in manifest.json (every section that records one)."""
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


def snapshot_files_used(snap: Path) -> list[str]:
    """Every snapshot file `decibreath load` and this suite read."""
    names = ["cpcb_stations.csv", "cpcb_readings.csv", "nyc311_noise_sample.csv.gz"]
    for city_id in CITIES:
        names.append(f"noisecapture_{city_id}.csv.gz")
        names += [
            f"osm_{city_id}_{layer}.geojson"
            for layer in ("pois", "roads", "landuse")
            if (snap / f"osm_{city_id}_{layer}.geojson").exists()
        ]
    return sorted(names)


def verify_snapshots(snap: Path, manifest: dict[str, Any]) -> dict[str, str]:
    """sha256 of every snapshot file used; raises if any is missing from or differs from the
    manifest, so a result can never be attributed to the wrong data."""
    expected = manifest_hashes(manifest)
    missing = [name for name in expected if not (snap / name).exists()]
    actual = {name: sha256_file(snap / name) for name in snapshot_files_used(snap)}
    problems = [f"{name}: listed in manifest but missing" for name in missing] + [
        f"{name}: manifest {expected.get(name, '<missing>')} vs file {digest}"
        for name, digest in actual.items()
        if expected.get(name) != digest
    ]
    if problems:
        raise RuntimeError(
            "snapshot files do not match data/snapshots/manifest.json:\n  " + "\n  ".join(problems)
        )
    return actual


def _git_sha() -> tuple[str, str]:
    # DECIBREATH_GIT_SHA is the commit actually checked out (on pull_request events GITHUB_SHA
    # is GitHub's temporary merge commit, which nobody can check out later).
    for var in ("DECIBREATH_GIT_SHA", "GITHUB_SHA"):
        env_sha = os.environ.get(var)
        if env_sha:
            return env_sha, var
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


def _package_version(dist: str) -> str:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return "not installed"


def provenance(snapshot_hashes: dict[str, str]) -> dict[str, Any]:
    sha, sha_source = _git_sha()
    return {
        "code_version": {"git_sha": sha, "source": sha_source},
        "python": platform.python_version(),
        "packages": {p: _package_version(p) for p in PACKAGES},
        "clustering_implementation": "sklearn.cluster.HDBSCAN",
        "seeds": {
            "bootstrap_track_resample": BOOTSTRAP_SEED,
            "gp_fit": int(inspect.signature(interpolate.fit).parameters["seed"].default),
        },
        "bootstraps": BOOTSTRAPS,
        "crowd_source": SNAPSHOT_SOURCE,
        "snapshots": dict(sorted(snapshot_hashes.items())),
        "snapshots_verified_against": "data/snapshots/manifest.json",
    }


def load_snapshot_points(db: Session, city_id: str) -> pd.DataFrame:
    """Like pipeline.load_points, but NoiseCapture snapshot rows only (no Deci-Breath user
    contributions) and in a fixed order, so the result is reproducible from the snapshots.
    `laeq_db` is the corrected level; the offset column is metadata (0 for NoiseCapture)."""
    rows = db.execute(
        text(
            "SELECT ST_X(geom) AS lon, ST_Y(geom) AS lat, measured_at AS t, "
            "laeq_db AS laeq, track_ref AS track "
            "FROM measurement WHERE city_id = :c AND source_id = :s "
            "ORDER BY track_ref, measured_at, id"
        ),
        {"c": city_id, "s": SNAPSHOT_SOURCE},
    ).all()
    df = pd.DataFrame(rows, columns=["lon", "lat", "t", "laeq", "track"])
    df["t"] = pd.to_datetime(df["t"], utc=True).dt.tz_convert(TZ)
    return df


def _check_loaded(city_id: str, pts: pd.DataFrame, manifest: dict[str, Any]) -> None:
    kept = manifest.get("noisecapture", {}).get(city_id, {}).get("kept")
    if kept is not None and len(pts) != int(kept):
        raise RuntimeError(
            f"{city_id}: database holds {len(pts)} NoiseCapture rows but the manifest says "
            f"{kept} were kept; run `decibreath load` against these snapshots first"
        )


# --- models -----------------------------------------------------------------------------------


def _model(db: Any, city: CityDef, pts: pd.DataFrame, grid: MetricGrid) -> dict[str, Any]:
    params = hotspots.HotspotParams()
    cells = build_cells(db, city, pts, grid)
    surfaces = fit_surfaces(cells, with_bands=False)
    cells = resolve_levels(cells, surfaces)
    usable, feats, labels, prob = detect(cells, params)
    summary = hotspots.summarise(usable, labels, prob)
    hot_clusters = (
        sorted(set(summary.loc[hotspots.is_hotspot(summary), "cluster"].tolist()))
        if len(summary)
        else []
    )
    footprints = [
        hotspots.footprint(usable.loc[labels == k, ["x", "y"]].to_numpy(), grid.cell_m)
        for k in hot_clusters
    ]
    in_hot = np.isin(labels, hot_clusters)
    return {
        "cells": cells,
        "usable": usable,
        "feats": feats,
        "labels": labels,
        "summary": summary,
        "surfaces": surfaces,
        "hot_area": unary_union(footprints) if footprints else Polygon(),
        "hot_cells": set(usable.loc[in_hot, "cell_key"]),
        "base_flag": set(cells.loc[baseline.flag_cells(cells), "cell_key"]),
    }


def _truth(cells: pd.DataFrame) -> np.ndarray:
    return baseline.flag_cells(cells, MARGIN)


def temporal_holdout(db: Any, city: CityDef, pts: pd.DataFrame, grid: MetricGrid) -> dict[str, Any]:
    # groupby sorts by track, and a stable sort keeps that order among equal first-seen times
    first_seen = pts.groupby("track")["t"].min().sort_values(kind="stable")
    cutoff = first_seen.iloc[len(first_seen) // 2]
    train_tracks = set(first_seen[first_seen < cutoff].index)
    train = pts[pts["track"].isin(train_tracks)]
    test = pts[~pts["track"].isin(train_tracks)]
    m = _model(db, city, train, grid)
    test_cells = build_cells(db, city, test, grid)
    truth = _truth(test_cells)

    centres = points(test_cells[["x", "y"]].to_numpy())
    pred_cluster = (
        np.array([m["hot_area"].contains(p) for p in centres])
        if not m["hot_area"].is_empty
        else np.zeros(len(test_cells), bool)
    )
    pred_threshold = test_cells["cell_key"].isin(m["base_flag"]).to_numpy()
    pred_all = np.ones(len(test_cells), dtype=bool)
    seen_in_train = test_cells["cell_key"].isin(set(m["cells"]["cell_key"])).to_numpy()
    unseen = ~seen_in_train

    return {
        "cutoff": str(cutoff.date()),
        "train_tracks": len(train_tracks),
        "test_tracks": int(test["track"].nunique()),
        "test_cells": len(test_cells),
        "test_cells_also_measured_in_train": int(seen_in_train.sum()),
        "base_rate_exceeding": round(float(truth.mean()), 3),
        "base_rate_exceeding_on_unseen_cells": (
            round(float(truth[unseen].mean()), 3) if unseen.any() else None
        ),
        "clustering": precision_recall(pred_cluster, truth),
        "threshold": precision_recall(pred_threshold, truth),
        # Trivial reference: flag every test cell. With a base rate near 0.9 this is hard to beat.
        "flag_all": precision_recall(pred_all, truth),
        "clustering_on_unseen_cells": precision_recall(pred_cluster[unseen], truth[unseen]),
        "threshold_on_unseen_cells": precision_recall(pred_threshold[unseen], truth[unseen]),
        "flag_all_on_unseen_cells": precision_recall(pred_all[unseen], truth[unseen]),
    }


def bootstrap_stability(
    db: Any, city: CityDef, pts: pd.DataFrame, grid: MetricGrid, full: dict[str, Any]
) -> dict[str, Any]:
    rng = np.random.default_rng(BOOTSTRAP_SEED)
    tracks = np.array(sorted(pts["track"].unique().tolist()), dtype=object)
    by_track = dict(list(pts.groupby("track")))
    j_cluster, j_threshold, aris = [], [], []
    full_labels = dict(zip(full["usable"]["cell_key"], full["labels"], strict=True))
    for b in range(BOOTSTRAPS):
        sample = rng.choice(tracks, size=len(tracks), replace=True)
        resampled = pd.concat(
            [by_track[t].assign(track=f"{t}#{n}") for n, t in enumerate(sample)], ignore_index=True
        )
        try:
            m = _model(db, city, resampled, grid)
        except ValueError as exc:  # too few cells in an unlucky resample
            log.info("bootstrap %d skipped: %s", b, exc)
            continue
        common = sorted(set(m["cells"]["cell_key"]) & set(full["cells"]["cell_key"]))
        if not common:
            continue
        a_c = np.array([k in full["hot_cells"] for k in common])
        b_c = np.array([k in m["hot_cells"] for k in common])
        a_t = np.array([k in full["base_flag"] for k in common])
        b_t = np.array([k in m["base_flag"] for k in common])
        j_cluster.append(jaccard(a_c, b_c))
        j_threshold.append(jaccard(a_t, b_t))
        boot_labels = dict(zip(m["usable"]["cell_key"], m["labels"], strict=True))
        shared = [k for k in common if k in full_labels and k in boot_labels]
        if shared:
            aris.append(
                adjusted_rand_score(
                    [full_labels[k] for k in shared], [boot_labels[k] for k in shared]
                )
            )

    def ms(v: list[float]) -> dict[str, float]:
        return {"mean": round(float(np.mean(v)), 3), "sd": round(float(np.std(v)), 3)} if v else {}

    return {
        "bootstraps": len(j_cluster),
        "jaccard_flagged_clustering": ms(j_cluster),
        "jaccard_flagged_threshold": ms(j_threshold),
        "ari_cluster_labels": ms(aris),
    }


def crowd_vs_official(
    db: Any, city: CityDef, grid: MetricGrid, surfaces: dict[str, interpolate.FittedSurface]
) -> dict[str, Any]:
    rows = db.execute(
        select(
            Station.name,
            Station.geom,
            StationReading.year,
            StationReading.period,
            StationReading.leq_db,
        )
        .join(StationReading)
        .where(
            Station.city_name == city.cpcb_name,
            Station.geom.is_not(None),
            StationReading.year == 2020,
        )
        .order_by(Station.id, StationReading.period)
    ).all()
    pairs = []
    for name, geom, _year, period, official in rows:
        p = to_shape(geom)
        x, y = grid.to_xy(np.array([p.x]), np.array([p.y]))
        mean, std = surfaces[period].predict(x, y)
        pairs.append(
            {
                "station": name,
                "period": period,
                "official": official,
                "crowd_gp": round(float(mean[0]), 1),
                "gp_std": round(float(std[0]), 1),
                "confident": bool(std[0] <= interpolate.MASK_STD_DB),
            }
        )
    conf = [p for p in pairs if p["confident"]]
    out: dict[str, Any] = {
        "pairs": pairs,
        "n_confident": len(conf),
        "min_confident_pairs": 3,
        "calibration_estimated": len(conf) >= 3,
    }
    if len(conf) >= 3:
        diff = np.array([p["crowd_gp"] - p["official"] for p in conf])
        rho = spearmanr([p["official"] for p in conf], [p["crowd_gp"] for p in conf]).statistic
        out.update(
            bias_db=round(float(diff.mean()), 1),
            mae_db=round(float(np.abs(diff).mean()), 1),
            spearman=round(float(rho), 2),
        )
    return out


# --- headline counts --------------------------------------------------------------------------


def _limit(zone: str, period: str) -> float:
    lim = LIMITS[ZoneClass(zone)]
    return lim.day if period == "day" else lim.night


def _top_hotspot(
    db: Session, city: CityDef, grid: MetricGrid, full: dict[str, Any], hot: pd.DataFrame
) -> dict[str, Any] | None:
    """The hotspot the pipeline would rank first (same score, same sensitive-site count).
    The street label comes from Nominatim in the live pipeline and is not computed here."""
    if not len(hot):
        return None
    sensitive = (
        db.execute(
            select(Poi.geom).where(Poi.city_id == city.id, Poi.is_sensitive).order_by(Poi.id)
        )
        .scalars()
        .all()
    )
    s_pts = [grid.wgs84_to_utm(to_shape(g)) for g in sensitive]
    s_tree = STRtree(s_pts) if s_pts else None
    usable, labels = full["usable"], full["labels"]
    ranked: list[tuple[float, int, dict[str, Any]]] = []
    for _, row in hot.iterrows():
        k = int(row["cluster"])
        members = usable[labels == k]
        fp = hotspots.footprint(members[["x", "y"]].to_numpy(), grid.cell_m)
        n_sensitive = len(s_tree.query(fp, predicate="intersects")) if s_tree else 0
        n_night = int(members["laeq_night"].notna().sum())
        centroid = grid.utm_to_wgs84(fp).centroid
        priority = hotspots.score(row, n_sensitive)
        ranked.append(
            (
                priority,
                k,
                {
                    "cluster": k,
                    "centroid_lat": round(float(centroid.y), 4),
                    "centroid_lon": round(float(centroid.x), 4),
                    "zone": str(row["zone"]),
                    "laeq_day": float(row["laeq_day"]),
                    "laeq_night": float(row["laeq_night"]),
                    "exceed_day": float(row["exceed_day"]),
                    "exceed_night": float(row["exceed_night"]),
                    "n_cells": int(row["n_cells"]),
                    "n_cells_measured_day": int(members["laeq_day"].notna().sum()),
                    "n_cells_measured_night": n_night,
                    "night_level_basis": (
                        "measured"
                        if n_night == len(members)
                        else ("imputed" if n_night == 0 else "partly imputed")
                    ),
                    "n_tracks": int(row["n_tracks"]),
                    "sensitive_sites": n_sensitive,
                    "score": priority,
                },
            )
        )
    ranked.sort(key=lambda t: (-t[0], t[1]))
    return ranked[0][2]


def headline(
    db: Session, city: CityDef, grid: MetricGrid, pts: pd.DataFrame, full: dict[str, Any]
) -> dict[str, Any]:
    """The counts the README and case study quote, from the same run as everything else.

    A cell is over the limit when its *measured* Leq, rounded to 0.1 dB as stored, is strictly
    greater than its zone's limit (the rule the /cities/{id}/summary endpoint uses). Cells whose
    level for a period was filled in by the GP or the day–night offset are counted separately
    and never mixed into the measured counts.
    """
    cells = full["cells"]
    out: dict[str, Any] = {
        "scope": ROUTES_SCOPE,
        "rule": "measured cell Leq (0.1 dB) > zone limit; imputed levels counted separately",
        "n_points": len(pts),
        "n_tracks": int(pts["track"].nunique()),
        "n_cells_measured": len(cells),
    }
    for period in ("day", "night"):
        lim = cells["zone"].map(lambda z, p=period: _limit(z, p))
        measured = cells[f"laeq_{period}"].round(1)
        has = measured.notna()
        over = has & (measured > lim)
        level = cells[f"level_{period}"].round(1)
        imputed = cells[f"imputed_{period}"].astype(bool) & level.notna()
        n = int(has.sum())
        out[period] = {
            "n_measured_cells": n,
            "n_over_limit": int(over.sum()),
            "share_over_limit": round(int(over.sum()) / n, 3) if n else None,
            "n_imputed_cells": int(imputed.sum()),
            "n_imputed_over_limit": int((imputed & (level > lim)).sum()),
        }
    summary = full["summary"]
    hot = summary[hotspots.is_hotspot(summary)] if len(summary) else summary
    out["n_clusters"] = len(summary)
    out["n_hotspots"] = len(hot)
    out["hotspot_rule"] = f"cluster energetic mean ≥ {MARGIN:g} dB over its zone limit"
    out["top_hotspot"] = _top_hotspot(db, city, grid, full, hot)
    return out


def cpcb_station_counts(snap: Path) -> dict[str, Any]:
    """Stations over their limit per city, year and period, straight from the snapshot CSVs.
    Both the strict rule (>, used everywhere in Deci-Breath) and >= are reported, because a reading
    can sit exactly on the limit (Hyderabad Jeedimetla, 2020 night, 70.0 dB)."""
    with (snap / "cpcb_stations.csv").open(encoding="utf-8") as fh:
        zone = {(r["city"], r["station"]): r["zone"] for r in csv.DictReader(fh)}
    counts: dict[str, dict[str, dict[str, dict[str, int]]]] = {}
    with (snap / "cpcb_readings.csv").open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            if int(r["year"]) not in CPCB_YEARS:
                continue
            limit = _limit(zone[(r["city"], r["station"])], r["period"])
            value = float(r["leq_db"])
            c = (
                counts.setdefault(r["city"], {})
                .setdefault(r["year"], {})
                .setdefault(r["period"], {"n_stations": 0, "n_over": 0, "n_at_or_over": 0})
            )
            c["n_stations"] += 1
            c["n_over"] += int(value > limit)
            c["n_at_or_over"] += int(value >= limit)
    return {
        "rule": "n_over: annual Leq > limit (headline); n_at_or_over: Leq >= limit",
        "limits": "Noise Rules 2000 limit for the station's published zone",
        "cities": {
            city: {year: dict(sorted(periods.items())) for year, periods in sorted(years.items())}
            for city, years in sorted(counts.items())
        },
    }


# --- complaints -------------------------------------------------------------------------------


def nyc_case_replay() -> dict[str, Any]:
    path = get_settings().snapshot_dir / "nyc311_noise_sample.csv.gz"
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        df = pd.read_csv(fh).dropna(subset=["latitude", "longitude"])
    df["created_date"] = pd.to_datetime(df["created_date"])
    df = df.sort_values(["created_date", "unique_key"], kind="stable").reset_index(drop=True)
    cases: list[CaseState] = []
    members: dict[int, list[int]] = {}
    for idx, r in enumerate(df.itertuples(index=False)):
        open_cases = [c for c in cases if r.created_date - c.last_at <= pd.Timedelta(days=7)]
        hit = match_case(r.longitude, r.latitude, r.complaint_type, r.created_date, open_cases)
        if hit:
            hit.absorb(r.longitude, r.latitude, r.created_date, None)
        else:
            hit = CaseState(len(cases), r.complaint_type, r.longitude, r.latitude, r.created_date)
            cases.append(hit)
        members.setdefault(hit.id, []).append(idx)
    addr = df["incident_address"].fillna("").to_numpy()
    lon, lat = df["longitude"].to_numpy(), df["latitude"].to_numpy()
    multi = [m for m in members.values() if len(m) > 1]
    distinct_addr = [len(set(addr[m])) for m in multi]
    spread = [
        max(haversine_m(lon[a], lat[a], lon[b], lat[b]) for a in m for b in m)
        for m in multi
        if len(m) <= 60
    ]
    naive = df.groupby(["incident_address", "complaint_type"]).ngroups
    return {
        "complaints": len(df),
        "cases": len(cases),
        "complaints_per_case": round(len(df) / len(cases), 2),
        "naive_exact_address_cases": int(naive),
        "multi_complaint_cases": len(multi),
        "share_multi_cases_single_address": round(
            float(np.mean([d == 1 for d in distinct_addr])), 3
        )
        if multi
        else None,
        "median_case_spread_m": round(float(np.median(spread)), 1) if spread else None,
        "window": "2025-06-01 to 2025-06-14, Manhattan",
    }


def run_validation() -> dict[str, Any]:
    settings = get_settings()
    snap = settings.snapshot_dir
    manifest: dict[str, Any] = json.loads((snap / "manifest.json").read_text("utf-8"))
    snapshot_hashes = verify_snapshots(snap, manifest)
    results: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "provenance": provenance(snapshot_hashes),
        "cities": {},
    }
    with new_session() as db:
        for city in CITIES.values():
            log.info("validating %s", city.id)
            grid = MetricGrid(city.utm_epsg)
            pts = load_snapshot_points(db, city.id)
            _check_loaded(city.id, pts, manifest)
            full = _model(db, city, pts, grid)
            results["cities"][city.id] = {
                "internal": internal_metrics(full["feats"], full["labels"]),
                "threshold_baseline_regions": len(
                    set(
                        baseline.regions(full["cells"], baseline.flag_cells(full["cells"])).tolist()
                    )
                    - {-1}
                ),
                "temporal_holdout": temporal_holdout(db, city, pts, grid),
                "stability": bootstrap_stability(db, city, pts, grid, full),
                "crowd_vs_official": crowd_vs_official(db, city, grid, full["surfaces"]),
                "headline": headline(db, city, grid, pts, full),
            }
    results["cpcb_stations"] = cpcb_station_counts(snap)
    results["nyc311_case_replay"] = nyc_case_replay()
    out = settings.data_dir / "validation" / "results.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2, default=str) + "\n", encoding="utf-8")
    return results
