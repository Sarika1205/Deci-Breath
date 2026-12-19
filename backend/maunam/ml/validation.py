"""Validation suite. Every number in docs/case-study.md and the README comes from here.

1. Temporal hold-out — does each method's "this area exceeds the limit" claim, made from earlier
   measurements, hold for later measurements by *different* phones?
2. Track-bootstrap stability — resample whole phone tracks; how much do the flags move?
3. Crowd vs official — crowd-only GP surface vs CPCB station Leq (different years: indicative).
4. Complaint cases — replay real NYC 311 noise complaints through the case-matching rule.
"""

import gzip
import json
import logging
from datetime import UTC, datetime
from typing import Any

import numpy as np
import pandas as pd
from geoalchemy2.shape import to_shape
from scipy.stats import spearmanr
from shapely import points
from shapely.geometry import Polygon
from shapely.ops import unary_union
from sklearn.metrics import adjusted_rand_score
from sqlalchemy import select

from maunam.cities import CITIES, CityDef
from maunam.config import get_settings
from maunam.db import new_session
from maunam.ml import baseline, hotspots, interpolate
from maunam.ml.grid import MetricGrid
from maunam.ml.metrics import internal_metrics, jaccard, precision_recall
from maunam.ml.pipeline import build_cells, detect, fit_surfaces, load_points, resolve_levels
from maunam.models import Station, StationReading
from maunam.services.cases import CaseState, haversine_m, match_case

log = logging.getLogger(__name__)
BOOTSTRAPS = 12
MARGIN = hotspots.HOTSPOT_MIN_EXCEEDANCE_DB


def _model(db: Any, city: CityDef, pts: pd.DataFrame, grid: MetricGrid) -> dict[str, Any]:
    params = hotspots.HotspotParams()
    cells = build_cells(db, city, pts, grid)
    surfaces = fit_surfaces(cells, with_bands=False)
    cells = resolve_levels(cells, surfaces)
    usable, feats, labels, prob = detect(cells, params)
    summary = hotspots.summarise(usable, labels, prob)
    hot_clusters = (
        set(summary.loc[hotspots.is_hotspot(summary), "cluster"].tolist())
        if len(summary)
        else set()
    )
    footprints = [
        hotspots.footprint(usable.loc[labels == k, ["x", "y"]].to_numpy(), grid.cell_m)
        for k in hot_clusters
    ]
    in_hot = np.isin(labels, list(hot_clusters))
    return {
        "cells": cells,
        "usable": usable,
        "feats": feats,
        "labels": labels,
        "surfaces": surfaces,
        "hot_area": unary_union(footprints) if footprints else Polygon(),
        "hot_cells": set(usable.loc[in_hot, "cell_key"]),
        "base_flag": set(cells.loc[baseline.flag_cells(cells), "cell_key"]),
    }


def _truth(cells: pd.DataFrame) -> np.ndarray:
    return baseline.flag_cells(cells, MARGIN)


def temporal_holdout(db: Any, city: CityDef, pts: pd.DataFrame, grid: MetricGrid) -> dict[str, Any]:
    first_seen = pts.groupby("track")["t"].min().sort_values()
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
    seen_in_train = test_cells["cell_key"].isin(set(m["cells"]["cell_key"])).to_numpy()

    return {
        "cutoff": str(cutoff.date()),
        "train_tracks": len(train_tracks),
        "test_tracks": int(test["track"].nunique()),
        "test_cells": len(test_cells),
        "test_cells_also_measured_in_train": int(seen_in_train.sum()),
        "base_rate_exceeding": round(float(truth.mean()), 3),
        "clustering": precision_recall(pred_cluster, truth),
        "threshold": precision_recall(pred_threshold, truth),
        "clustering_on_unseen_cells": precision_recall(
            pred_cluster[~seen_in_train], truth[~seen_in_train]
        ),
        "threshold_on_unseen_cells": precision_recall(
            pred_threshold[~seen_in_train], truth[~seen_in_train]
        ),
    }


def bootstrap_stability(
    db: Any, city: CityDef, pts: pd.DataFrame, grid: MetricGrid, full: dict[str, Any]
) -> dict[str, Any]:
    rng = np.random.default_rng(42)
    tracks = pts["track"].unique()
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
    out: dict[str, Any] = {"pairs": pairs, "n_confident": len(conf)}
    if len(conf) >= 3:
        diff = np.array([p["crowd_gp"] - p["official"] for p in conf])
        rho = spearmanr([p["official"] for p in conf], [p["crowd_gp"] for p in conf]).statistic
        out.update(
            bias_db=round(float(diff.mean()), 1),
            mae_db=round(float(np.abs(diff).mean()), 1),
            spearman=round(float(rho), 2),
        )
    return out


def nyc_case_replay() -> dict[str, Any]:
    path = get_settings().snapshot_dir / "nyc311_noise_sample.csv.gz"
    with gzip.open(path, "rt", encoding="utf-8") as fh:
        df = pd.read_csv(fh).dropna(subset=["latitude", "longitude"])
    df["created_date"] = pd.to_datetime(df["created_date"])
    df = df.sort_values("created_date")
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
    results: dict[str, Any] = {
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "cities": {},
    }
    with new_session() as db:
        for city in CITIES.values():
            log.info("validating %s", city.id)
            grid = MetricGrid(city.utm_epsg)
            pts = load_points(db, city.id)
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
            }
    results["nyc311_case_replay"] = nyc_case_replay()
    out = get_settings().data_dir / "validation" / "results.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(results, indent=2, default=str), encoding="utf-8")
    return results
