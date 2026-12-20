"""Hotspot detection: HDBSCAN on location + day Leq + night Leq + variability.

Why density clustering rather than "flag every cell over the limit"?
  * A single uncalibrated phone pass over one cell is weak evidence. A *contiguous region*
    of similarly loud cells, seen by several tracks, is strong evidence.
  * HDBSCAN finds such regions without being told how many there are, and labels isolated
    cells as noise instead of forcing them into a group.
The baseline in `baseline.py` and the comparison in `validation.py` test whether this actually
helps on held-out data.
"""

from dataclasses import dataclass

import numpy as np
import pandas as pd
from numpy.typing import NDArray
from shapely import MultiPoint
from shapely.geometry import Polygon
from sklearn.cluster import HDBSCAN
from sklearn.preprocessing import StandardScaler

from decibreath.legal import LIMITS, ZoneClass
from decibreath.ml.acoustics import leq

SPATIAL_SCALE_M = 1000.0  # 1 km of separation ≈ 1 standard deviation of loudness
VARIABILITY_WEIGHT = 0.5
MIN_CLUSTER_SIZE = 6
MIN_SAMPLES = 4
HOTSPOT_MIN_EXCEEDANCE_DB = 3.0


@dataclass(frozen=True)
class HotspotParams:
    spatial_scale_m: float = SPATIAL_SCALE_M
    variability_weight: float = VARIABILITY_WEIGHT
    min_cluster_size: int = MIN_CLUSTER_SIZE
    min_samples: int = MIN_SAMPLES


def feature_matrix(cells: pd.DataFrame, params: HotspotParams) -> NDArray[np.float64]:
    """cells needs x, y (metres), level_day, level_night, variability (NaN allowed)."""
    acoustic = cells[["level_day", "level_night", "variability"]].copy()
    acoustic["variability"] = acoustic["variability"].fillna(acoustic["variability"].median())
    z = StandardScaler().fit_transform(acoustic.to_numpy())
    z[:, 2] *= params.variability_weight
    xy = cells[["x", "y"]].to_numpy() / params.spatial_scale_m
    xy = xy - xy.mean(axis=0)
    return np.column_stack([xy, z])


def cluster(
    features: NDArray[np.float64], params: HotspotParams
) -> tuple[NDArray[np.int64], NDArray[np.float64]]:
    model = HDBSCAN(min_cluster_size=params.min_cluster_size, min_samples=params.min_samples)
    labels = model.fit_predict(features)
    return labels.astype(np.int64), model.probabilities_


def _limit(zone: ZoneClass, period: str) -> float:
    return LIMITS[zone].for_period("day" if period == "day" else "night")


def summarise(
    cells: pd.DataFrame, labels: NDArray[np.int64], probabilities: NDArray[np.float64]
) -> pd.DataFrame:
    """One row per cluster with energetic levels, dominant zone, exceedance and evidence."""
    rows = []
    cells = cells.assign(cluster=labels, prob=probabilities)
    for k, g in cells[cells["cluster"] >= 0].groupby("cluster"):
        zone = ZoneClass(g["zone"].mode().iloc[0])
        day = leq(g["level_day"])
        night = leq(g["level_night"])
        rows.append(
            {
                "cluster": int(k),
                "n_cells": len(g),
                "n_tracks": int(g["n_tracks"].sum()),
                "zone": zone,
                "laeq_day": round(day, 1),
                "laeq_night": round(night, 1),
                "exceed_day": round(day - _limit(zone, "day"), 1),
                "exceed_night": round(night - _limit(zone, "night"), 1),
                "persistence": float(g["prob"].mean()),
                "n_days": int(g["n_days"].sum()),
            }
        )
    return pd.DataFrame(rows)


def is_hotspot(summary: pd.DataFrame) -> "pd.Series[bool]":
    return (summary["exceed_night"] >= HOTSPOT_MIN_EXCEEDANCE_DB) | (
        summary["exceed_day"] >= HOTSPOT_MIN_EXCEEDANCE_DB
    )


def score(row: pd.Series, sensitive_sites: int) -> float:
    """Priority = worst exceedance × evidence × who is affected. Documented in methodology."""
    worst = max(row["exceed_night"], row["exceed_day"], 0.0)
    evidence = np.log1p(row["n_tracks"]) * row["persistence"]
    return round(float(worst * evidence * (1 + 0.25 * min(sensitive_sites, 8))), 2)


def footprint(cells_xy: NDArray[np.float64], cell_m: float) -> Polygon:
    """Cluster outline: hull of member cell centres, padded by half a cell."""
    hull = MultiPoint([tuple(p) for p in cells_xy]).convex_hull
    return hull.buffer(cell_m * 0.75, quad_segs=4)
