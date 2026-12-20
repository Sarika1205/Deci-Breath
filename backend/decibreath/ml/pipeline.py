"""End-to-end modelling for one city: measurements → cells → surfaces → hotspots → DB."""

import gc
import logging
from dataclasses import asdict
from typing import Any

import numpy as np
import pandas as pd
from geoalchemy2.shape import to_shape
from shapely import STRtree
from sqlalchemy import delete, select, text, update
from sqlalchemy.orm import Session

from decibreath.cities import CITIES, CityDef
from decibreath.db import new_session
from decibreath.legal import ZoneClass
from decibreath.ml import aggregate, hotspots, interpolate
from decibreath.ml.grid import MetricGrid
from decibreath.ml.metrics import internal_metrics
from decibreath.ml.zoning import assign_zones
from decibreath.models import GridCell, Hotspot, LandUse, PipelineRun, Poi, Surface
from decibreath.services.geocode import reverse_label

log = logging.getLogger(__name__)
TZ = "Asia/Kolkata"
MIN_CELLS_FOR_BAND = 15
MIN_PRIVATE_CONTRIBUTORS = 3  # k-anonymity for cells built only from Deci-Breath contributors


def load_points(db: Session, city_id: str) -> pd.DataFrame:
    """All crowd measurements for a city, in local time.

    `measurement.laeq_db` is already the corrected level (the app adds the user's calibration
    offset to every frame before it submits); `calibration_offset_db` only records which offset
    was applied. It must not be added again here. Readings placed by a typed address
    (`location_source = 'typed'`) have no device fix and are left out of training."""
    rows = db.execute(
        text(
            "SELECT ST_X(geom) AS lon, ST_Y(geom) AS lat, measured_at AS t, "
            "laeq_db AS laeq, "
            "COALESCE(track_ref, 'c:' || contributor_id::text) AS track "
            "FROM measurement WHERE city_id = :c AND provenance = 'crowd' "
            "AND location_source IS DISTINCT FROM 'typed'"
        ),
        {"c": city_id},
    ).all()
    df = pd.DataFrame(rows, columns=["lon", "lat", "t", "laeq", "track"])
    df["t"] = pd.to_datetime(df["t"], utc=True).dt.tz_convert(TZ)
    return df


def build_cells(
    db: Session, city: CityDef, points_df: pd.DataFrame, grid: MetricGrid
) -> pd.DataFrame:
    cells = aggregate.aggregate_cells(aggregate.prepare_points(points_df, grid), grid)
    sensitive = (
        db.execute(select(Poi.geom).where(Poi.city_id == city.id, Poi.is_sensitive)).scalars().all()
    )
    lonlat = np.array([(to_shape(g).x, to_shape(g).y) for g in sensitive]).reshape(-1, 2)
    s_xy = (
        np.column_stack(grid.to_xy(lonlat[:, 0], lonlat[:, 1])) if len(lonlat) else np.empty((0, 2))
    )
    landuse = [
        (grid.wgs84_to_utm(to_shape(g)), ZoneClass(z))
        for g, z in db.execute(
            select(LandUse.geom, LandUse.zone_class).where(LandUse.city_id == city.id)
        ).all()
    ]
    zones = assign_zones(cells["x"].to_numpy(), cells["y"].to_numpy(), s_xy, landuse)
    cells["zone"] = [z.value for z in zones.zone]
    cells["zone_basis"] = zones.basis
    return cells


def fit_surfaces(
    cells: pd.DataFrame, with_bands: bool = True
) -> dict[str, interpolate.FittedSurface]:
    fitted: dict[str, interpolate.FittedSurface] = {}
    targets = [("day", "laeq_day", "tracks_day"), ("night", "laeq_night", "tracks_night")]
    if with_bands:
        targets += [(b, f"band_{b}", f"btracks_{b}") for b in aggregate.BANDS]
    for band, col, tcol in targets:
        sub = cells[cells[col].notna()]
        if len(sub) < MIN_CELLS_FOR_BAND:
            log.info("band %s: only %d cells, skipped", band, len(sub))
            continue
        obs = interpolate.Observations.crowd(
            sub["x"].to_numpy(),
            sub["y"].to_numpy(),
            sub[col].to_numpy(),
            sub[tcol].to_numpy().astype(float),
        )
        fitted[band] = interpolate.fit(obs)
    return fitted


def resolve_levels(
    cells: pd.DataFrame, surfaces: dict[str, interpolate.FittedSurface]
) -> pd.DataFrame:
    """Measured level where we have it; else the GP posterior if it is confident; else the
    cell's other period shifted by the city's median night-minus-day offset. Imputed values
    are flagged so the UI never presents them as measurements."""
    out = cells.copy()
    for period in ("day", "night"):
        measured = out[f"laeq_{period}"]
        if period in surfaces:
            mean, std = surfaces[period].predict(out["x"].to_numpy(), out["y"].to_numpy())
            out[f"level_{period}"] = measured.where(
                measured.notna(), np.where(std <= interpolate.MASK_STD_DB, mean, np.nan)
            )
        else:
            out[f"level_{period}"] = measured
        out[f"imputed_{period}"] = measured.isna()
    both = out["laeq_day"].notna() & out["laeq_night"].notna()
    offset = (
        float((out.loc[both, "laeq_night"] - out.loc[both, "laeq_day"]).median())
        if both.sum() >= 3
        else (
            surfaces["night"].prior_mean - surfaces["day"].prior_mean
            if {"day", "night"} <= surfaces.keys()
            else 0.0
        )
    )
    out["level_night"] = out["level_night"].fillna(out["level_day"] + offset)
    out["level_day"] = out["level_day"].fillna(out["level_night"] - offset)
    return out


def detect(
    cells: pd.DataFrame, params: hotspots.HotspotParams
) -> tuple[pd.DataFrame, np.ndarray, np.ndarray, np.ndarray]:
    usable = cells.dropna(subset=["level_day", "level_night"]).reset_index(drop=True)
    feats = hotspots.feature_matrix(usable, params)
    labels, prob = hotspots.cluster(feats, params)
    return usable, feats, labels, prob


def run_city(city_id: str, params: hotspots.HotspotParams | None = None) -> dict[str, Any]:
    params = params or hotspots.HotspotParams()
    city = CITIES[city_id]
    grid = MetricGrid(city.utm_epsg)
    with new_session() as db:
        pts = load_points(db, city_id)
        if len(pts) < 100:
            raise RuntimeError(f"{city_id}: only {len(pts)} measurements — not enough to model")
        cells = build_cells(db, city, pts, grid)
        surfaces = fit_surfaces(cells)
        cells = resolve_levels(cells, surfaces)
        usable, feats, labels, prob = detect(cells, params)
        metrics = internal_metrics(feats, labels)
        summary = hotspots.summarise(usable, labels, prob)
        summary = summary[hotspots.is_hotspot(summary)] if len(summary) else summary

        run = PipelineRun(
            city_id=city_id,
            params={**asdict(params), "cell_m": grid.cell_m},
            metrics={
                **metrics,
                "n_points": len(pts),
                "n_tracks": int(pts["track"].nunique()),
                "n_cells": len(cells),
                "n_cells_clustered": len(usable),
                "bands": sorted(surfaces),
                "kernels": {b: s.kernel_repr for b, s in surfaces.items()},
                "date_range": [str(pts["t"].min().date()), str(pts["t"].max().date())],
            },
        )
        db.add(run)
        db.flush()

        for band, surf in surfaces.items():
            db.add(
                Surface(
                    run_id=run.id,
                    city_id=city_id,
                    band=band,
                    payload=dict(interpolate.raster(surf, grid, city.bbox)),
                )
            )

        sensitive = db.execute(
            select(Poi.geom, Poi.name, Poi.kind).where(Poi.city_id == city_id, Poi.is_sensitive)
        ).all()
        s_pts = [grid.wgs84_to_utm(to_shape(g)) for g, _, _ in sensitive]
        s_tree = STRtree(s_pts) if s_pts else None

        cluster_to_hotspot: dict[int, int] = {}
        ranked: list[tuple[float, Hotspot, int]] = []
        for _, row in summary.iterrows():
            members = usable[labels == row["cluster"]]
            fp_utm = hotspots.footprint(members[["x", "y"]].to_numpy(), grid.cell_m)
            n_sensitive = len(s_tree.query(fp_utm, predicate="intersects")) if s_tree else 0
            fp = grid.utm_to_wgs84(fp_utm)
            c = fp.centroid
            label = reverse_label(c.y, c.x, max_parts=2) or f"Area near {c.y:.3f}°N, {c.x:.3f}°E"
            hs = Hotspot(
                run_id=run.id,
                city_id=city_id,
                rank=0,
                label=label,
                geom=f"SRID=4326;{fp.wkt}",
                zone_class=row["zone"],
                laeq_day=row["laeq_day"],
                laeq_night=row["laeq_night"],
                exceed_day=row["exceed_day"],
                exceed_night=row["exceed_night"],
                n_cells=int(row["n_cells"]),
                n_tracks=int(row["n_tracks"]),
                sensitive_sites=n_sensitive,
                persistence=round(row["persistence"], 3),
                score=hotspots.score(row, n_sensitive),
            )
            ranked.append((hs.score, hs, int(row["cluster"])))
        for rank, (_, hs, k) in enumerate(sorted(ranked, key=lambda t: -t[0]), start=1):
            hs.rank = rank
            db.add(hs)
            db.flush()
            cluster_to_hotspot[k] = hs.id

        label_by_key = dict(zip(usable["cell_key"], labels, strict=True))
        for r in cells.itertuples(index=False):
            k = int(label_by_key.get(r.cell_key, -1))
            poly = grid.cell_polygon_wgs84(r.i, r.j)
            db.add(
                GridCell(
                    run_id=run.id,
                    city_id=city_id,
                    cell_key=r.cell_key,
                    geom=f"SRID=4326;{poly.wkt}",
                    zone_class=ZoneClass(r.zone),
                    zone_basis=r.zone_basis,
                    laeq_day=None if np.isnan(r.laeq_day) else round(float(r.laeq_day), 1),
                    laeq_night=None if np.isnan(r.laeq_night) else round(float(r.laeq_night), 1),
                    variability_db=None
                    if np.isnan(r.variability)
                    else round(float(r.variability), 1),
                    n_samples=int(r.n_samples),
                    n_tracks=int(r.n_tracks),
                    cluster=k,
                    n_contributors=int(r.n_contributors),
                    publishable=not (
                        r.only_contributors and r.n_contributors < MIN_PRIVATE_CONTRIBUTORS
                    ),
                    hotspot_id=cluster_to_hotspot.get(k),
                )
            )

        db.execute(
            update(PipelineRun)
            .where(PipelineRun.city_id == city_id, PipelineRun.id != run.id)
            .values(is_current=False)
        )
        run.is_current = True
        run.metrics = {**run.metrics, "n_hotspots": len(ranked)}
        # keep only the last 3 runs per city
        old = db.scalars(
            select(PipelineRun.id)
            .where(PipelineRun.city_id == city_id)
            .order_by(PipelineRun.id.desc())
            .offset(3)
        ).all()
        if old:
            db.execute(delete(PipelineRun).where(PipelineRun.id.in_(old)))
        db.commit()
        return {"city": city_id, "run_id": run.id, **run.metrics}


def run_all(city: str | None) -> list[dict[str, Any]]:
    out = []
    for c in [city] if city else list(CITIES):
        out.append(run_city(c))
        gc.collect()  # free one city's arrays before the next (small hosts)
    return out
